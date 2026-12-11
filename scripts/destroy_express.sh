#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Idempotent AlloyDB Express Cluster Teardown via v1beta REST API
# ==============================================================================
# Cleanly deletes the AlloyDB Express cluster and its primary instance using
# `force=true`. 100% parameterized (zero hardcoded project IDs or emails).
# Supports ADC (default), ACCESS_TOKEN, IMPERSONATE_SA, and CBA mTLS
# (GOOGLE_API_USE_CLIENT_CERTIFICATE=true).
# ==============================================================================

log() {
  printf '[destroy_express] %s\n' "$*" >&2
}

die() {
  printf '[destroy_express] ERROR: %s\n' "$*" >&2
  exit 1
}

for cmd in curl jq python3 gcloud; do
  command -v "${cmd}" >/dev/null 2>&1 || die "Required command '${cmd}' not found."
done

GCP_PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [[ -z "${GCP_PROJECT_ID}" || "${GCP_PROJECT_ID}" == "(unset)" ]]; then
  die "GCP_PROJECT_ID is not set. Export GCP_PROJECT_ID=<your-project-id>."
fi

GCP_REGION="${GCP_REGION:-us-west1}"
CLUSTER_ID="${CLUSTER_ID:-novacart-express-cluster}"
EXPLICIT_ACCESS_TOKEN="${ACCESS_TOKEN:-}"
IMPERSONATE_SA="${IMPERSONATE_SA:-}"
USE_CLIENT_CERT="${GOOGLE_API_USE_CLIENT_CERTIFICATE:-false}"
CERT_CONFIG_PATH="${GOOGLE_API_CERTIFICATE_CONFIG:-/etc/gcloud/certificate_config.json}"

API_BASE="https://alloydb.googleapis.com/v1beta"
CLUSTER_RESOURCE="projects/${GCP_PROJECT_ID}/locations/${GCP_REGION}/clusters/${CLUSTER_ID}"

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

if [[ "${USE_CLIENT_CERT}" == "true" && -z "${IMPERSONATE_SA}" ]]; then
  [[ -x /usr/bin/ecp_http_proxy ]] || die "GOOGLE_API_USE_CLIENT_CERTIFICATE=true requires /usr/bin/ecp_http_proxy."
  [[ -f "${CERT_CONFIG_PATH}" ]] || die "Certificate config not found at ${CERT_CONFIG_PATH}."
  ECP_PROXY_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
  nonce="$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
  /usr/bin/ecp_http_proxy -port "${ECP_PROXY_PORT}" -enterprise_certificate_file_path "${CERT_CONFIG_PATH}" -nonce_token "${nonce}" >/dev/null 2>&1 &
  ECP_PROXY_PID="$!"
  sleep 1
fi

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

api_request() {
  local method="$1"
  local url="$2"
  local token target_url="${url}"
  local extra_headers=()
  local curl_proto_args=(--proto-default https)
  token="$(get_access_token)"

  if [[ -n "${ECP_PROXY_PORT}" ]]; then
    local host_and_path="${url#https://}"
    local host="${host_and_path%%/*}"
    local path="/${host_and_path#*/}"
    local mtls_host="${host%.googleapis.com}.mtls.googleapis.com"
    target_url="http://127.0.0.1:${ECP_PROXY_PORT}${path}"
    extra_headers+=(-H "x-goog-ecpproxy-target-host: ${mtls_host}")
    curl_proto_args=()
  fi

  curl -sS ${curl_proto_args[@]+"${curl_proto_args[@]}"} \
    -w '\n%{http_code}' \
    -X "${method}" \
    ${extra_headers[@]+"${extra_headers[@]}"} \
    -H "Authorization: Bearer ${token}" \
    -H "X-Goog-User-Project: ${GCP_PROJECT_ID}" \
    "${target_url}"
}

parse_http_code() { printf '%s\n' "$1" | tail -n 1; }
parse_http_body() { printf '%s\n' "$1" | sed '$d'; }

log "Checking cluster '${CLUSTER_ID}' in ${GCP_PROJECT_ID}/${GCP_REGION}..."
check_resp="$(api_request GET "${API_BASE}/${CLUSTER_RESOURCE}")"
check_code="$(parse_http_code "${check_resp}")"
if [[ "${check_code}" == "404" ]]; then
  log "Cluster '${CLUSTER_ID}' does not exist (already deleted)."
  exit 0
elif [[ "${check_code}" -lt 200 || "${check_code}" -ge 300 ]]; then
  die "Failed to describe cluster (HTTP ${check_code}): $(parse_http_body "${check_resp}")"
fi

log "Deleting AlloyDB Express cluster '${CLUSTER_ID}' with force=true..."
del_resp="$(api_request DELETE "${API_BASE}/${CLUSTER_RESOURCE}?force=true")"
del_code="$(parse_http_code "${del_resp}")"
del_body="$(parse_http_body "${del_resp}")"

if [[ "${del_code}" -lt 200 || "${del_code}" -ge 300 ]]; then
  die "Delete request failed (HTTP ${del_code}): ${del_body}"
fi

op_name="$(printf '%s' "${del_body}" | jq -r '.name // empty')"
[[ -n "${op_name}" ]] || die "Expected LRO name from delete, got: ${del_body}"

attempt=0
while (( attempt < 180 )); do
  attempt=$((attempt + 1))
  poll_resp="$(api_request GET "${API_BASE}/${op_name}")"
  poll_code="$(parse_http_code "${poll_resp}")"
  poll_body="$(parse_http_body "${poll_resp}")"
  if [[ "${poll_code}" -lt 200 || "${poll_code}" -ge 300 ]]; then
    die "Error polling delete operation (HTTP ${poll_code}): ${poll_body}"
  fi
  done_flag="$(printf '%s' "${poll_body}" | jq -r '.done // false')"
  if [[ "${done_flag}" == "true" ]]; then
    if printf '%s' "${poll_body}" | jq -e '.error != null' >/dev/null 2>&1; then
      die "Delete operation failed: $(printf '%s' "${poll_body}" | jq -c '.error')"
    fi
    log "AlloyDB Express cluster '${CLUSTER_ID}' deleted cleanly."
    exit 0
  fi
  if (( attempt == 1 || attempt % 6 == 0 )); then
    log "Waiting for cluster deletion (${op_name}, elapsed ~$((attempt * 5))s)..."
  fi
  sleep 5
done

die "Timed out waiting for cluster deletion operation ${op_name}."
