#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Idempotent AlloyDB Express (PostgreSQL 18) Provisioner via v1beta REST API
# ==============================================================================
# 100% parameterized (zero hardcoded project IDs, emails, domains, or IPs).
#
# CRITICAL AlloyDB Express Best Practice (post-create flag-update Vertex AI regression):
#   ALL 8 databaseFlags are passed DIRECTLY in the initial CreateInstance POST
#   request. Running a post-create PATCH UpdateInstance on AlloyDB Express
#   permanently breaks in-SQL Vertex AI / Gemini calls (google_ml_integration).
#   Therefore this script NEVER executes post-create PATCH unless `--patch-flags`
#   is explicitly passed.
#
# Auth precedence (all optional; defaults to ADC):
#   1. ACCESS_TOKEN env var (explicit OAuth bearer token)
#   2. IMPERSONATE_SA env var (gcloud auth print-access-token --impersonate-service-account)
#   3. CLOUDSDK_CORE_ACCOUNT env var (gcloud auth print-access-token)
#   4. Default ADC (gcloud auth application-default print-access-token)
#
# Optional CBA mTLS support:
#   Set GOOGLE_API_USE_CLIENT_CERTIFICATE=true (and optional
#   GOOGLE_API_CERTIFICATE_CONFIG=/etc/gcloud/certificate_config.json) when
#   authenticating with a CBA-bound corporate user credential.
#
# Environment Variables:
#   GCP_PROJECT_ID     (required; falls back to gcloud config project)
#   GCP_REGION         (default: us-west1)
#   CLUSTER_ID         (default: novacart-express-cluster)
#   INSTANCE_ID        (default: novacart-express-primary)
#   DB_NAME            (default: novacart_search)
#   BACKEND_SA_EMAIL   (optional: granted ["alloydbiamuser"])
#   PIPELINE_SA_EMAIL  (optional: granted ["alloydbiamuser", "alloydbsuperuser"])
#   ADMIN_IAM_USER     (optional: granted ["alloydbiamuser", "alloydbsuperuser"])
#   SCALE_TO_2_VCPU    (default: false; initial creation ALWAYS uses cpuCount=1)
# ==============================================================================

PATCH_FLAGS_OVERRIDE="false"
for arg in "$@"; do
  case "${arg}" in
    --patch-flags)
      PATCH_FLAGS_OVERRIDE="true"
      ;;
    -h|--help)
      sed -n '3,38p' "$0"
      exit 0
      ;;
    *)
      printf '[provision_express] ERROR: Unknown argument: %s\n' "${arg}" >&2
      exit 2
      ;;
  esac
done

log() {
  printf '[provision_express] %s\n' "$*" >&2
}

die() {
  printf '[provision_express] ERROR: %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Required command '$1' not found on PATH."
}

require_cmd curl
require_cmd jq
require_cmd python3
require_cmd gcloud

GCP_PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [[ -z "${GCP_PROJECT_ID}" || "${GCP_PROJECT_ID}" == "(unset)" ]]; then
  die "GCP_PROJECT_ID is not set. Export GCP_PROJECT_ID=<your-project-id>."
fi

GCP_REGION="${GCP_REGION:-us-west1}"
CLUSTER_ID="${CLUSTER_ID:-novacart-express-cluster}"
INSTANCE_ID="${INSTANCE_ID:-novacart-express-primary}"
DB_NAME="${DB_NAME:-novacart_search}"
BACKEND_SA_EMAIL="${BACKEND_SA_EMAIL:-}"
PIPELINE_SA_EMAIL="${PIPELINE_SA_EMAIL:-}"
ADMIN_IAM_USER="${ADMIN_IAM_USER:-}"
SCALE_TO_2_VCPU="${SCALE_TO_2_VCPU:-false}"

EXPLICIT_ACCESS_TOKEN="${ACCESS_TOKEN:-}"
IMPERSONATE_SA="${IMPERSONATE_SA:-}"
USE_CLIENT_CERT="${GOOGLE_API_USE_CLIENT_CERTIFICATE:-false}"
CERT_CONFIG_PATH="${GOOGLE_API_CERTIFICATE_CONFIG:-/etc/gcloud/certificate_config.json}"

API_BASE="https://alloydb.googleapis.com/v1beta"
CLUSTER_RESOURCE="projects/${GCP_PROJECT_ID}/locations/${GCP_REGION}/clusters/${CLUSTER_ID}"
INSTANCE_RESOURCE="${CLUSTER_RESOURCE}/instances/${INSTANCE_ID}"

# ==============================================================================
# Optional Ephemeral CBA mTLS Proxy (ecp_http_proxy)
# ==============================================================================
ECP_PROXY_PID=""
ECP_PROXY_PORT=""

cleanup_ecp_proxy() {
  if [[ -n "${ECP_PROXY_PID}" ]]; then
    kill "${ECP_PROXY_PID}" >/dev/null 2>&1 || true
    wait "${ECP_PROXY_PID}" >/dev/null 2>&1 || true
    ECP_PROXY_PID=""
  fi
}
trap cleanup_ecp_proxy EXIT

start_ecp_proxy_if_needed() {
  [[ "${USE_CLIENT_CERT}" == "true" ]] || return 0
  # Impersonated SA tokens are not CBA-bound and do not require client certs.
  if [[ -n "${IMPERSONATE_SA}" ]]; then
    return 0
  fi

  local ecp_bin="/usr/bin/ecp_http_proxy"
  [[ -x "${ecp_bin}" ]] || die "GOOGLE_API_USE_CLIENT_CERTIFICATE=true requires ${ecp_bin}."
  [[ -f "${CERT_CONFIG_PATH}" ]] || die "Certificate config not found at ${CERT_CONFIG_PATH}."

  ECP_PROXY_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
  local nonce
  nonce="$(python3 -c 'import secrets; print(secrets.token_hex(12))')"

  "${ecp_bin}" \
    -port "${ECP_PROXY_PORT}" \
    -enterprise_certificate_file_path "${CERT_CONFIG_PATH}" \
    -nonce_token "${nonce}" >/dev/null 2>&1 &
  ECP_PROXY_PID="$!"

  local attempt=0
  while (( attempt < 20 )); do
    attempt=$((attempt + 1))
    if curl -sS "http://127.0.0.1:${ECP_PROXY_PORT}/readyz" 2>/dev/null | grep -q "${nonce}"; then
      log "Started ephemeral CBA mTLS proxy (ecp_http_proxy on 127.0.0.1:${ECP_PROXY_PORT})."
      return 0
    fi
    sleep 0.25
  done
  log "Started ephemeral CBA mTLS proxy on 127.0.0.1:${ECP_PROXY_PORT}."
}

get_access_token() {
  if [[ -n "${EXPLICIT_ACCESS_TOKEN}" ]]; then
    printf '%s' "${EXPLICIT_ACCESS_TOKEN}"
    return 0
  fi
  if [[ -n "${IMPERSONATE_SA}" ]]; then
    CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
      gcloud auth print-access-token --impersonate-service-account="${IMPERSONATE_SA}"
    return 0
  fi
  if [[ -n "${CLOUDSDK_CORE_ACCOUNT:-}" ]]; then
    CLOUDSDK_CORE_DISABLE_PROMPTS=1 gcloud auth print-access-token
    return 0
  fi
  gcloud auth application-default print-access-token 2>/dev/null || gcloud auth print-access-token
}

urlencode() {
  python3 -c 'import urllib.parse, sys; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"
}

normalize_iam_user_id() {
  local raw="$1"
  printf '%s' "${raw%.gserviceaccount.com}"
}

# Extracts a compact, safe error string (omitting verbose internal DebugInfo stack traces).
compact_error_json() {
  local raw="$1"
  printf '%s' "${raw}" | jq -r '
    if type == "object" and (.error? | type == "object") then
      .error
    else
      .
    end
    | if type == "object" then
        ((.status // (.code | tostring) // "ERROR") + ": " + (.message // tostring))
      else
        tostring
      end
  ' 2>/dev/null || printf '%s' "${raw}"
}

# Performs an HTTP request (direct HTTPS or CBA mTLS via ecp_http_proxy)
# and writes "<body_json>\n<http_code>" to stdout.
api_request() {
  local method="$1"
  local url="$2"
  local body="${3:-}"
  local token
  token="$(get_access_token)"

  local target_url="${url}"
  local extra_headers=()
  local curl_proto_args=(--proto-default https)

  if [[ -n "${ECP_PROXY_PORT}" ]]; then
    local host_and_path="${url#https://}"
    local host="${host_and_path%%/*}"
    local path="/${host_and_path#*/}"
    local mtls_host="${host}"
    if [[ "${mtls_host}" == *.googleapis.com && "${mtls_host}" != *.mtls.googleapis.com ]]; then
      mtls_host="${mtls_host%.googleapis.com}.mtls.googleapis.com"
    fi
    target_url="http://127.0.0.1:${ECP_PROXY_PORT}${path}"
    extra_headers+=(-H "x-goog-ecpproxy-target-host: ${mtls_host}")
    curl_proto_args=()
  fi

  if [[ -n "${body}" ]]; then
    curl -sS ${curl_proto_args[@]+"${curl_proto_args[@]}"} \
      -w '\n%{http_code}' \
      -X "${method}" \
      ${extra_headers[@]+"${extra_headers[@]}"} \
      -H "Authorization: Bearer ${token}" \
      -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
      -H "Content-Type: application/json" \
      -d "${body}" \
      "${target_url}"
  else
    curl -sS ${curl_proto_args[@]+"${curl_proto_args[@]}"} \
      -w '\n%{http_code}' \
      -X "${method}" \
      ${extra_headers[@]+"${extra_headers[@]}"} \
      -H "Authorization: Bearer ${token}" \
      -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
      "${target_url}"
  fi
}

parse_http_code() {
  printf '%s\n' "$1" | tail -n 1
}

parse_http_body() {
  printf '%s\n' "$1" | sed '$d'
}

LAST_OP_ERROR=""
poll_operation() {
  local op_name="$1"
  local label="${2:-operation}"
  local poll_interval=5
  local max_attempts=180
  local attempt=0
  LAST_OP_ERROR=""

  while (( attempt < max_attempts )); do
    attempt=$((attempt + 1))
    local resp code body done_flag
    resp="$(api_request GET "${API_BASE}/${op_name}")"
    code="$(parse_http_code "${resp}")"
    body="$(parse_http_body "${resp}")"

    if [[ "${code}" -lt 200 || "${code}" -ge 300 ]]; then
      LAST_OP_ERROR="HTTP ${code} polling ${op_name}: $(compact_error_json "${body}")"
      return 1
    fi

    done_flag="$(printf '%s' "${body}" | jq -r '.done // false')"
    if [[ "${done_flag}" == "true" ]]; then
      if printf '%s' "${body}" | jq -e '.error != null' >/dev/null 2>&1; then
        LAST_OP_ERROR="$(compact_error_json "$(printf '%s' "${body}" | jq -c '.error')")"
        return 1
      fi
      log "${label} completed (${op_name})."
      return 0
    fi

    if (( attempt == 1 || attempt % 6 == 0 )); then
      log "Waiting for ${label} (${op_name}, elapsed ~$((attempt * poll_interval))s)..."
    fi
    sleep "${poll_interval}"
  done

  LAST_OP_ERROR="Timed out waiting for operation ${op_name}"
  return 1
}

wait_resource_ready() {
  local url="$1"
  local label="$2"
  local max_attempts=120
  local attempt=0

  while (( attempt < max_attempts )); do
    attempt=$((attempt + 1))
    local resp code body state
    resp="$(api_request GET "${url}")"
    code="$(parse_http_code "${resp}")"
    body="$(parse_http_body "${resp}")"

    if [[ "${code}" -ge 200 && "${code}" -lt 300 ]]; then
      state="$(printf '%s' "${body}" | jq -r '.state // "UNKNOWN"')"
      if [[ "${state}" == "READY" ]]; then
        printf '%s' "${body}"
        return 0
      fi
      log "${label} state=${state}; waiting for READY..."
    else
      log "${label} GET returned HTTP ${code}; retrying..."
    fi
    sleep 5
  done

  die "Timed out waiting for ${label} to reach READY state."
}

resolve_project_number() {
  local resp code body num
  resp="$(api_request GET "https://cloudresourcemanager.googleapis.com/v1/projects/${GCP_PROJECT_ID}")"
  code="$(parse_http_code "${resp}")"
  body="$(parse_http_body "${resp}")"
  if [[ "${code}" -ge 200 && "${code}" -lt 300 ]]; then
    num="$(printf '%s' "${body}" | jq -r '.projectNumber // empty')"
    if [[ -n "${num}" ]]; then
      printf '%s' "${num}"
      return 0
    fi
  fi

  CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
    gcloud projects describe "${GCP_PROJECT_ID}" --format="value(projectNumber)"
}

TARGET_FLAGS_ORDERED=(
  "alloydb.iam_authentication=on"
  "google_ml_integration.enable_model_support=on"
  "google_ml_integration.enable_ai_query_engine=on"
  "google_ml_integration.enable_ai_function_acceleration=on"
  "google_ml_integration.enable_preview_ai_functions=on"
  "google_columnar_engine.enabled=on"
  "google_columnar_engine.enable_iceberg_reads=on"
  "scann.enable_inline_filtering=on"
)

TARGET_FLAGS_JSON='{}'
for kv in "${TARGET_FLAGS_ORDERED[@]}"; do
  k="${kv%%=*}"
  v="${kv#*=}"
  TARGET_FLAGS_JSON="$(printf '%s' "${TARGET_FLAGS_JSON}" | jq -c --arg k "${k}" --arg v "${v}" '.[$k] = $v')"
done

start_ecp_proxy_if_needed

log "Target project=${GCP_PROJECT_ID}, region=${GCP_REGION}, cluster=${CLUSTER_ID}, instance=${INSTANCE_ID}"
PROJECT_NUMBER="$(resolve_project_number)"
[[ -n "${PROJECT_NUMBER}" ]] || die "Unable to resolve project number for ${GCP_PROJECT_ID}."
log "Resolved project number: ${PROJECT_NUMBER}"

# ==============================================================================
# Step 1: Create AlloyDB Express Cluster (IAM-Only, Zero Plaintext Password)
# ==============================================================================
log "Step 1: Checking AlloyDB Express cluster '${CLUSTER_ID}'..."
cluster_resp="$(api_request GET "${API_BASE}/${CLUSTER_RESOURCE}")"
cluster_code="$(parse_http_code "${cluster_resp}")"
cluster_body="$(parse_http_body "${cluster_resp}")"

if [[ "${cluster_code}" == "404" ]]; then
  log "Creating AlloyDB Express cluster '${CLUSTER_ID}' in ${GCP_REGION} (IAM-only, expressConfig.enabled=true)..."
  create_cluster_payload='{"expressConfig":{"enabled":true}}'
  create_resp="$(api_request POST \
    "${API_BASE}/projects/${GCP_PROJECT_ID}/locations/${GCP_REGION}/clusters?clusterId=${CLUSTER_ID}" \
    "${create_cluster_payload}")"
  create_code="$(parse_http_code "${create_resp}")"
  create_body="$(parse_http_body "${create_resp}")"

  if [[ "${create_code}" -lt 200 || "${create_code}" -ge 300 ]]; then
    die "Cluster creation failed (HTTP ${create_code}): $(compact_error_json "${create_body}")"
  fi

  op_name="$(printf '%s' "${create_body}" | jq -r '.name // empty')"
  [[ -n "${op_name}" ]] || die "Expected LRO name from cluster create, got: ${create_body}"
  poll_operation "${op_name}" "cluster creation" || die "Cluster creation operation failed: ${LAST_OP_ERROR}"
elif [[ "${cluster_code}" -ge 200 && "${cluster_code}" -lt 300 ]]; then
  express_flag="$(printf '%s' "${cluster_body}" | jq -r '.expressConfig.enabled // false')"
  log "Cluster '${CLUSTER_ID}' already exists (expressConfig.enabled=${express_flag})."
else
  die "Failed to describe cluster '${CLUSTER_ID}' (HTTP ${cluster_code}): $(compact_error_json "${cluster_body}")"
fi

cluster_json="$(wait_resource_ready "${API_BASE}/${CLUSTER_RESOURCE}" "cluster '${CLUSTER_ID}'")"
log "Cluster '${CLUSTER_ID}' is READY (databaseVersion=$(printf '%s' "${cluster_json}" | jq -r '.databaseVersion // "UNKNOWN"'))."

# ==============================================================================
# Step 2: Create 1-vCPU ZONAL PRIMARY Instance WITH ALL 8 databaseFlags AT CREATE
# ==============================================================================
# Passing all 8 databaseFlags inside CreateInstance avoids post-create PATCH
# updateInstance, which triggers a post-create flag-update Vertex AI regression
# (breaking google_ml_integration / Vertex AI SQL calls).
log "Step 2: Checking AlloyDB Express PRIMARY instance '${INSTANCE_ID}'..."
inst_resp="$(api_request GET "${API_BASE}/${INSTANCE_RESOURCE}")"
inst_code="$(parse_http_code "${inst_resp}")"
inst_body="$(parse_http_body "${inst_resp}")"

if [[ "${inst_code}" == "404" ]]; then
  log "Creating 1-vCPU ZONAL PRIMARY instance '${INSTANCE_ID}' with all ${#TARGET_FLAGS_ORDERED[@]} databaseFlags at create time (publicDnsEnabled=true, PSC allowedConsumerProjects=[${PROJECT_NUMBER}])..."
  create_inst_payload="$(jq -n \
    --arg proj_num "${PROJECT_NUMBER}" \
    --argjson flags "${TARGET_FLAGS_JSON}" \
    '{
      instanceType: "PRIMARY",
      availabilityType: "ZONAL",
      machineConfig: { cpuCount: 1 },
      networkConfig: { publicDnsEnabled: true },
      pscInstanceConfig: { allowedConsumerProjects: [$proj_num] },
      databaseFlags: $flags
    }')"

  create_inst_resp="$(api_request POST \
    "${API_BASE}/${CLUSTER_RESOURCE}/instances?instanceId=${INSTANCE_ID}" \
    "${create_inst_payload}")"
  create_inst_code="$(parse_http_code "${create_inst_resp}")"
  create_inst_body="$(parse_http_body "${create_inst_resp}")"

  if [[ "${create_inst_code}" -lt 200 || "${create_inst_code}" -ge 300 ]]; then
    die "Instance creation with create-time databaseFlags failed (HTTP ${create_inst_code}): $(compact_error_json "${create_inst_body}")"
  fi

  op_name="$(printf '%s' "${create_inst_body}" | jq -r '.name // empty')"
  [[ -n "${op_name}" ]] || die "Expected LRO name from instance create, got: ${create_inst_body}"
  poll_operation "${op_name}" "primary instance creation (with 8 databaseFlags)" || die "Instance creation operation failed: ${LAST_OP_ERROR}"
elif [[ "${inst_code}" -ge 200 && "${inst_code}" -lt 300 ]]; then
  log "Instance '${INSTANCE_ID}' already exists."
else
  die "Failed to describe instance '${INSTANCE_ID}' (HTTP ${inst_code}): $(compact_error_json "${inst_body}")"
fi

inst_json="$(wait_resource_ready "${API_BASE}/${INSTANCE_RESOURCE}" "instance '${INSTANCE_ID}'")"
log "Instance '${INSTANCE_ID}' is READY."

# ==============================================================================
# Step 3: Verify Create-Time Database Flags (NO Post-Create PATCH by Default)
# ==============================================================================
REJECTED_FLAGS_JSON='{}'
BATCH_ERROR_MSG=""
MISSING_FLAGS_JSON='[]'

current_flags="$(printf '%s' "${inst_json}" | jq -c '.databaseFlags // {}')"
for kv in "${TARGET_FLAGS_ORDERED[@]}"; do
  k="${kv%%=*}"
  v="${kv#*=}"
  cur_v="$(printf '%s' "${current_flags}" | jq -r --arg k "${k}" '.[$k] // empty')"
  if [[ "${cur_v}" != "${v}" ]]; then
    MISSING_FLAGS_JSON="$(printf '%s' "${MISSING_FLAGS_JSON}" | jq -c --arg k "${k}" '. + [$k]')"
  fi
done

missing_count="$(printf '%s' "${MISSING_FLAGS_JSON}" | jq 'length')"

patch_database_flags() {
  local flags_json="$1"
  local label="$2"
  local payload resp code body op_name compact_err
  local bg_attempt=0
  local bg_max_attempts=35
  local bg_sleep_sec=20
  local bg_start_ts
  bg_start_ts="$(date +%s)"

  payload="$(jq -n --argjson flags "${flags_json}" '{databaseFlags: $flags}')"

  while true; do
    resp="$(api_request PATCH "${API_BASE}/${INSTANCE_RESOURCE}?updateMask=databaseFlags" "${payload}")"
    code="$(parse_http_code "${resp}")"
    body="$(parse_http_body "${resp}")"

    if [[ "${code}" -lt 200 || "${code}" -ge 300 ]]; then
      compact_err="$(compact_error_json "${body}")"
      if [[ "${compact_err}" == *"background setup in progress"* ]] && (( bg_attempt < bg_max_attempts )); then
        bg_attempt=$((bg_attempt + 1))
        local elapsed=$(( $(date +%s) - bg_start_ts ))
        log "Express hidden background setup still in progress during '${label}' (attempt ${bg_attempt}/${bg_max_attempts}, waited ${elapsed}s): ${compact_err}"
        sleep "${bg_sleep_sec}"
        continue
      fi
      LAST_OP_ERROR="HTTP ${code} ${compact_err}"
      return 1
    fi
    break
  done

  op_name="$(printf '%s' "${body}" | jq -r '.name // empty')"
  if [[ -n "${op_name}" && "${op_name}" == *"/operations/"* ]]; then
    if ! poll_operation "${op_name}" "${label}"; then
      LAST_OP_ERROR="$(compact_error_json "${LAST_OP_ERROR}")"
      return 1
    fi
  fi

  wait_resource_ready "${API_BASE}/${INSTANCE_RESOURCE}" "instance '${INSTANCE_ID}'" >/dev/null
  return 0
}

if [[ "${missing_count}" == "0" ]]; then
  log "Step 3: Verified all ${#TARGET_FLAGS_ORDERED[@]} target databaseFlags are active (ZERO post-create PATCH executed — avoids post-create flag-update Vertex AI regression)."
elif [[ "${PATCH_FLAGS_OVERRIDE}" == "true" ]]; then
  log "Step 3: WARNING — --patch-flags explicitly requested (may trigger post-create flag-update Vertex AI regression on google_ml_integration)."
  desired_batch_flags="$(jq -cn --argjson cur "${current_flags}" --argjson tgt "${TARGET_FLAGS_JSON}" '$cur + $tgt')"
  if patch_database_flags "${desired_batch_flags}" "explicit --patch-flags batch update"; then
    log "Explicit --patch-flags batch update succeeded."
    MISSING_FLAGS_JSON='[]'
  else
    BATCH_ERROR_MSG="${LAST_OP_ERROR}"
    log "Batch PATCH failed: ${BATCH_ERROR_MSG}"
    inst_json="$(wait_resource_ready "${API_BASE}/${INSTANCE_RESOURCE}" "instance '${INSTANCE_ID}'")"
    accepted_flags="$(printf '%s' "${inst_json}" | jq -c '.databaseFlags // {}')"
    for kv in "${TARGET_FLAGS_ORDERED[@]}"; do
      k="${kv%%=*}"
      v="${kv#*=}"
      cur_v="$(printf '%s' "${accepted_flags}" | jq -r --arg k "${k}" '.[$k] // empty')"
      [[ "${cur_v}" == "${v}" ]] && continue
      candidate_flags="$(printf '%s' "${accepted_flags}" | jq -c --arg k "${k}" --arg v "${v}" '.[$k] = $v')"
      if patch_database_flags "${candidate_flags}" "flag ${k}=${v}"; then
        accepted_flags="${candidate_flags}"
      else
        REJECTED_FLAGS_JSON="$(printf '%s' "${REJECTED_FLAGS_JSON}" | jq -c --arg k "${k}" --arg e "${LAST_OP_ERROR}" '.[$k] = $e')"
      fi
    done
  fi
else
  log "Step 3: WARNING — ${missing_count} target flags missing on existing instance (${MISSING_FLAGS_JSON}). Skipping post-create PATCH by default to protect google_ml_integration from post-create flag-update Vertex AI regression. Recreate the instance or pass --patch-flags explicitly to override."
fi

# ==============================================================================
# Optional Step 3b: Scale to 2 vCPU post-creation if SCALE_TO_2_VCPU=true
# ==============================================================================
if [[ "${SCALE_TO_2_VCPU}" == "true" ]]; then
  log "WARNING: SCALE_TO_2_VCPU=true executes post-create PATCH updateInstance (may trigger post-create flag-update Vertex AI regression)."
  inst_json="$(wait_resource_ready "${API_BASE}/${INSTANCE_RESOURCE}" "instance '${INSTANCE_ID}'")"
  cur_cpu="$(printf '%s' "${inst_json}" | jq -r '.machineConfig.cpuCount // 1')"
  if [[ "${cur_cpu}" != "2" ]]; then
    scale_resp="$(api_request PATCH "${API_BASE}/${INSTANCE_RESOURCE}?updateMask=machineConfig.cpuCount" '{"machineConfig":{"cpuCount":2}}')"
    scale_code="$(parse_http_code "${scale_resp}")"
    scale_body="$(parse_http_body "${scale_resp}")"
    if [[ "${scale_code}" -lt 200 || "${scale_code}" -ge 300 ]]; then
      die "Scale to 2 vCPU failed (HTTP ${scale_code}): $(compact_error_json "${scale_body}")"
    fi
    op_name="$(printf '%s' "${scale_body}" | jq -r '.name // empty')"
    [[ -z "${op_name}" ]] || poll_operation "${op_name}" "scale to 2 vCPU" || die "Scale operation failed: ${LAST_OP_ERROR}"
  fi
fi

# ==============================================================================
# Step 4: Idempotently Register AlloyDB IAM Database Users
# ==============================================================================
CREATED_IAM_USERS_JSON='[]'

ensure_iam_user() {
  local raw_principal="$1"
  local roles_json="$2"
  [[ -n "${raw_principal}" ]] || return 0

  local user_id encoded_user_id get_resp get_code payload resp code body op_name
  user_id="$(normalize_iam_user_id "${raw_principal}")"
  encoded_user_id="$(urlencode "${user_id}")"

  log "Step 4: Ensuring IAM DB user '${user_id}' with roles ${roles_json}..."
  get_resp="$(api_request GET "${API_BASE}/${CLUSTER_RESOURCE}/users/${encoded_user_id}")"
  get_code="$(parse_http_code "${get_resp}")"

  if [[ "${get_code}" == "404" ]]; then
    payload="$(jq -n --argjson roles "${roles_json}" '{userType: "ALLOYDB_IAM_USER", databaseRoles: $roles}')"
    resp="$(api_request POST "${API_BASE}/${CLUSTER_RESOURCE}/users?userId=${encoded_user_id}" "${payload}")"
    code="$(parse_http_code "${resp}")"
    body="$(parse_http_body "${resp}")"
    if [[ "${code}" -lt 200 || "${code}" -ge 300 ]]; then
      die "Failed to create IAM user '${user_id}' (HTTP ${code}): $(compact_error_json "${body}")"
    fi
    op_name="$(printf '%s' "${body}" | jq -r '.name // empty')"
    if [[ -n "${op_name}" && "${op_name}" == *"/operations/"* ]]; then
      poll_operation "${op_name}" "create IAM user ${user_id}" || die "IAM user create failed: ${LAST_OP_ERROR}"
    fi
    log "Created IAM DB user '${user_id}'."
  elif [[ "${get_code}" -ge 200 && "${get_code}" -lt 300 ]]; then
    payload="$(jq -n --argjson roles "${roles_json}" '{userType: "ALLOYDB_IAM_USER", databaseRoles: $roles, keepExtraRoles: true}')"
    resp="$(api_request PATCH "${API_BASE}/${CLUSTER_RESOURCE}/users/${encoded_user_id}?updateMask=databaseRoles" "${payload}")"
    code="$(parse_http_code "${resp}")"
    body="$(parse_http_body "${resp}")"
    if [[ "${code}" -lt 200 || "${code}" -ge 300 ]]; then
      die "Failed to update IAM user '${user_id}' (HTTP ${code}): $(compact_error_json "${body}")"
    fi
    log "Verified/updated existing IAM DB user '${user_id}'."
  else
    die "Failed to describe IAM user '${user_id}' (HTTP ${get_code}): $(compact_error_json "$(parse_http_body "${get_resp}")")"
  fi

  CREATED_IAM_USERS_JSON="$(printf '%s' "${CREATED_IAM_USERS_JSON}" | jq -c \
    --arg uid "${user_id}" --argjson roles "${roles_json}" '. + [{user_id: $uid, database_roles: $roles}]')"
}

ensure_iam_user "${BACKEND_SA_EMAIL}" '["alloydbiamuser"]'
ensure_iam_user "${PIPELINE_SA_EMAIL}" '["alloydbiamuser","alloydbsuperuser"]'
ensure_iam_user "${ADMIN_IAM_USER}" '["alloydbiamuser","alloydbsuperuser"]'

# ==============================================================================
# Step 5: Fetch Final Metadata & Print Clean JSON Summary to stdout
# ==============================================================================
cluster_json="$(wait_resource_ready "${API_BASE}/${CLUSTER_RESOURCE}" "cluster '${CLUSTER_ID}'")"
inst_json="$(wait_resource_ready "${API_BASE}/${INSTANCE_RESOURCE}" "instance '${INSTANCE_ID}'")"

jq -n \
  --argjson cluster "${cluster_json}" \
  --argjson instance "${inst_json}" \
  --arg db_name "${DB_NAME}" \
  --arg batch_err "${BATCH_ERROR_MSG}" \
  --argjson missing_flags "${MISSING_FLAGS_JSON}" \
  --argjson rejected_flags "${REJECTED_FLAGS_JSON}" \
  --argjson iam_users "${CREATED_IAM_USERS_JSON}" \
  '{
    cluster_name: ($cluster.name // ""),
    cluster_state: ($cluster.state // ""),
    cluster_service_account_email: ($cluster.serviceAccountEmail // ""),
    express_enabled: ($cluster.expressConfig.enabled // false),
    database_version: ($cluster.databaseVersion // ""),
    instance_name: ($instance.name // ""),
    instance_state: ($instance.state // ""),
    cpu_count: ($instance.machineConfig.cpuCount // null),
    availability_type: ($instance.availabilityType // ""),
    public_dns_enabled: ($instance.networkConfig.publicDnsEnabled // false),
    public_dns_name: (($instance.networkInfo.publicDnsName // "") | sub("\\.$"; "")),
    psc_service_attachment_link: ($instance.pscInstanceConfig.serviceAttachmentLink // ""),
    psc_dns_name: (($instance.pscInstanceConfig.pscDnsName // "") | sub("\\.$"; "")),
    allowed_consumer_projects: ($instance.pscInstanceConfig.allowedConsumerProjects // []),
    database_flags: ($instance.databaseFlags // {}),
    missing_target_flags: $missing_flags,
    batch_flag_patch_error: $batch_err,
    rejected_database_flags: $rejected_flags,
    iam_users: $iam_users,
    db_name: $db_name
  }'
