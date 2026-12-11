#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# NovaCart AlloyDB Express — Negative Security Posture, Zero-Drift &
# Public-Only / Zero-Hardcoding Compliance Audit
# ==============================================================================
# 100% Parameterized (ZERO hardcoded project IDs, project numbers, emails,
# corporate domains, URLs, or secrets).
#
# Checks:
#   Point 1: Unauthenticated curl to BACKEND_URL returns HTTP 403
#   Point 2: Unauthenticated curl to FRONTEND_URL returns HTTP 302 (IAP mode)
#   Point 3: Zero allUsers / allAuthenticatedUsers on backend, frontend (iap), GCS
#   Point 4: GCS bucket enforces UBLA=true and public_access_prevention=enforced
#   Point 5: AlloyDB Express enforces sslMode=ENCRYPTED_ONLY, IAM auth=on,
#            and zero raw IPv4 public IP (enablePublicIp != true)
#   Point 6: Protected pre-existing VPCs intact + Terraform plan exit code == 0
#   Point 7: Public-Only & Zero-Hardcoding Repo Audit across all tracked /
#            non-ignored files (zero real project IDs, 12-digit project numbers,
#            personal/corporate emails, internal shortlinks, CJK/legacy locale
#            leftovers, escaped \$ in Markdown, secrets/keys, or hardcoded
#            domain vocabularies in backend Python)
#
# Environment Variables:
#   GCP_PROJECT_ID                (required; falls back to gcloud config project)
#   GCP_REGION                    (default: us-west1)
#   CLUSTER_ID                    (default: novacart-express-cluster)
#   INSTANCE_ID                   (default: novacart-express-primary)
#   BACKEND_SERVICE_NAME          (default: novacart-backend)
#   FRONTEND_SERVICE_NAME         (default: novacart-frontend)
#   GCS_BUCKET_NAME               (default: <GCP_PROJECT_ID>-novacart-express-assets)
#   BACKEND_URL                   (optional; auto-resolved via gcloud run)
#   FRONTEND_URL                  (optional; auto-resolved via gcloud run)
#   FRONTEND_AUTH_MODE            (optional; auto-detected from Cloud Run IAP flag)
#   PROTECTED_VPCS                (comma- or space-separated VPC names; default: default)
#   AUDIT_EXTRA_DENY_PATTERNS     (optional pipe/newline-separated extra regexes for Point 7)
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TF_DIR="${REPO_ROOT}/infra/terraform"

export CLOUDSDK_CORE_DISABLE_PROMPTS=1

PASS_COUNT=0
FAIL_COUNT=0
TOTAL_CHECKS=0
FAILED_LABELS=()

record_pass() {
  local cid="$1"
  local msg="$2"
  TOTAL_CHECKS=$((TOTAL_CHECKS + 1))
  PASS_COUNT=$((PASS_COUNT + 1))
  printf '[PASS] %s | %s\n' "${cid}" "${msg}"
}

record_fail() {
  local cid="$1"
  local msg="$2"
  TOTAL_CHECKS=$((TOTAL_CHECKS + 1))
  FAIL_COUNT=$((FAIL_COUNT + 1))
  FAILED_LABELS+=("${cid}: ${msg}")
  printf '[FAIL] %s | %s\n' "${cid}" "${msg}"
}

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    printf '[FATAL] Required command "%s" not found on PATH.\n' "$1" >&2
    exit 2
  fi
}

require_cmd gcloud
require_cmd curl
require_cmd jq
require_cmd python3
require_cmd terraform
require_cmd git

GCP_PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [[ -z "${GCP_PROJECT_ID}" || "${GCP_PROJECT_ID}" == "(unset)" ]]; then
  printf '[FATAL] GCP_PROJECT_ID is not set. Export GCP_PROJECT_ID=<your-project-id>.\n' >&2
  exit 2
fi

GCP_REGION="${GCP_REGION:-us-west1}"
CLUSTER_ID="${CLUSTER_ID:-novacart-express-cluster}"
INSTANCE_ID="${INSTANCE_ID:-novacart-express-primary}"
BACKEND_SERVICE_NAME="${BACKEND_SERVICE_NAME:-novacart-backend}"
FRONTEND_SERVICE_NAME="${FRONTEND_SERVICE_NAME:-novacart-frontend}"
GCS_BUCKET_NAME="${GCS_BUCKET_NAME:-${GCP_PROJECT_ID}-novacart-express-assets}"
PROTECTED_VPCS="${PROTECTED_VPCS:-default}"

BACKEND_URL="${BACKEND_URL:-}"
FRONTEND_URL="${FRONTEND_URL:-}"
FRONTEND_AUTH_MODE="${FRONTEND_AUTH_MODE:-}"

if [[ -z "${BACKEND_URL}" ]]; then
  BACKEND_URL="$(gcloud run services describe "${BACKEND_SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" \
    --format='value(status.url)' 2>/dev/null || true)"
fi

if [[ -z "${FRONTEND_URL}" ]]; then
  FRONTEND_URL="$(gcloud run services describe "${FRONTEND_SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" \
    --format='value(status.url)' 2>/dev/null || true)"
fi

if [[ -z "${FRONTEND_AUTH_MODE}" ]]; then
  IAP_FLAG="$(gcloud run services describe "${FRONTEND_SERVICE_NAME}" \
    --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" \
    --format='value(metadata.annotations."run.googleapis.com/iap-enabled")' 2>/dev/null || true)"
  if [[ -z "${IAP_FLAG}" ]]; then
    IAP_FLAG="$(gcloud beta run services describe "${FRONTEND_SERVICE_NAME}" \
      --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" \
      --format='value(spec.template.metadata.annotations."run.googleapis.com/iap-enabled")' 2>/dev/null || true)"
  fi
  # Check IAM bindings for IAP service agent if annotation is omitted in v1 output
  if [[ "${IAP_FLAG}" == "true" ]]; then
    FRONTEND_AUTH_MODE="iap"
  else
    FRONTEND_IAM_CHECK="$(gcloud run services get-iam-policy "${FRONTEND_SERVICE_NAME}" \
      --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" --format=json 2>/dev/null || echo '{}')"
    if printf '%s' "${FRONTEND_IAM_CHECK}" | jq -e '.. | strings | contains("@gcp-sa-iap.iam.gserviceaccount.com")' >/dev/null 2>&1; then
      FRONTEND_AUTH_MODE="iap"
    else
      FRONTEND_AUTH_MODE="app_login"
    fi
  fi
fi

printf '====================================================================================\n'
printf 'NovaCart Security Posture & Compliance Audit\n'
printf '  Project:       %s (%s)\n' "${GCP_PROJECT_ID}" "${GCP_REGION}"
printf '  Backend URL:   %s\n' "${BACKEND_URL:-<unresolved>}"
printf '  Frontend URL:  %s (auth_mode=%s)\n' "${FRONTEND_URL:-<unresolved>}" "${FRONTEND_AUTH_MODE}"
printf '  GCS Bucket:    gs://%s\n' "${GCS_BUCKET_NAME}"
printf '  Express Inst:  %s / %s\n' "${CLUSTER_ID}" "${INSTANCE_ID}"
printf '====================================================================================\n'

# ------------------------------------------------------------------------------
# Point 1: Unauthenticated curl to BACKEND_URL returns HTTP 403
# ------------------------------------------------------------------------------
if [[ -z "${BACKEND_URL}" ]]; then
  record_fail "Point-1" "BACKEND_URL could not be resolved"
else
  HTTP_CODE_BACKEND="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 20 "${BACKEND_URL}/api/v1/health" || echo "000")"
  if [[ "${HTTP_CODE_BACKEND}" == "403" ]]; then
    record_pass "Point-1" "Unauthenticated GET ${BACKEND_URL}/api/v1/health returned HTTP 403"
  else
    record_fail "Point-1" "Expected HTTP 403 on unauthenticated backend, got HTTP ${HTTP_CODE_BACKEND}"
  fi
fi

# ------------------------------------------------------------------------------
# Point 2: Unauthenticated curl to FRONTEND_URL returns HTTP 302 (Built-in IAP)
# ------------------------------------------------------------------------------
if [[ -z "${FRONTEND_URL}" ]]; then
  record_fail "Point-2" "FRONTEND_URL could not be resolved"
else
  HDR_TMP="$(mktemp)"
  HTTP_CODE_FRONTEND="$(curl -sS -D "${HDR_TMP}" -o /dev/null -w '%{http_code}' --max-time 20 "${FRONTEND_URL}/" || echo "000")"
  LOCATION_HDR="$(grep -i '^location:' "${HDR_TMP}" | head -n 1 | tr -d '\r' || true)"
  rm -f "${HDR_TMP}"
  if [[ "${FRONTEND_AUTH_MODE}" == "iap" ]]; then
    if [[ "${HTTP_CODE_FRONTEND}" == "302" ]]; then
      record_pass "Point-2" "Unauthenticated GET ${FRONTEND_URL}/ returned HTTP 302 (IAP redirect: ${LOCATION_HDR:0:80})"
    else
      record_fail "Point-2" "Expected HTTP 302 on IAP frontend, got HTTP ${HTTP_CODE_FRONTEND}"
    fi
  else
    if [[ "${HTTP_CODE_FRONTEND}" == "302" || "${HTTP_CODE_FRONTEND}" == "307" ]]; then
      record_pass "Point-2" "Unauthenticated GET ${FRONTEND_URL}/ returned HTTP ${HTTP_CODE_FRONTEND} (app_login redirect: ${LOCATION_HDR:0:80})"
    else
      record_fail "Point-2" "Expected HTTP 302/307 redirect on app_login frontend, got HTTP ${HTTP_CODE_FRONTEND}"
    fi
  fi
fi

# ------------------------------------------------------------------------------
# Point 3: Zero allUsers / allAuthenticatedUsers on backend, frontend (iap), GCS
# ------------------------------------------------------------------------------
check_no_public_iam() {
  local label="$1"
  local policy_json="$2"
  local offenders
  offenders="$(printf '%s' "${policy_json}" | jq -r '
    [(.bindings // [])[] | .role as $r | (.members // [])[] |
      select(. == "allUsers" or . == "allAuthenticatedUsers") |
      "\($r)=\(.)"
    ] | join(", ")')"
  if [[ -z "${offenders}" ]]; then
    record_pass "${label}" "Zero allUsers / allAuthenticatedUsers bindings detected"
  else
    record_fail "${label}" "Public IAM binding(s) found: ${offenders}"
  fi
}

BACKEND_IAM="$(gcloud run services get-iam-policy "${BACKEND_SERVICE_NAME}" \
  --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" --format=json 2>/dev/null || echo '{"bindings":[{"role":"ERROR","members":["allUsers"]}]}')"
check_no_public_iam "Point-3a (Backend IAM)" "${BACKEND_IAM}"

FRONTEND_IAM="$(gcloud run services get-iam-policy "${FRONTEND_SERVICE_NAME}" \
  --project="${GCP_PROJECT_ID}" --region="${GCP_REGION}" --format=json 2>/dev/null || echo '{"bindings":[{"role":"ERROR","members":["allUsers"]}]}')"
if [[ "${FRONTEND_AUTH_MODE}" == "iap" ]]; then
  check_no_public_iam "Point-3b (Frontend IAM / IAP)" "${FRONTEND_IAM}"
else
  record_pass "Point-3b (Frontend IAM / app_login)" "app_login mode intentionally permits browser access to /login; backend remains strictly private"
fi

GCS_IAM="$(gcloud storage buckets get-iam-policy "gs://${GCS_BUCKET_NAME}" \
  --format=json 2>/dev/null || echo '{"bindings":[{"role":"ERROR","members":["allUsers"]}]}')"
check_no_public_iam "Point-3c (GCS Bucket IAM)" "${GCS_IAM}"

# ------------------------------------------------------------------------------
# Point 4: GCS bucket enforces UBLA=true and public_access_prevention=enforced
# ------------------------------------------------------------------------------
GCS_META="$(gcloud storage buckets describe "gs://${GCS_BUCKET_NAME}" --format=json 2>/dev/null || echo '{}')"
UBLA_VAL="$(printf '%s' "${GCS_META}" | jq -r '.uniform_bucket_level_access // false')"
PAP_VAL="$(printf '%s' "${GCS_META}" | jq -r '.public_access_prevention // "unknown"')"

if [[ "${UBLA_VAL}" == "true" && "${PAP_VAL}" == "enforced" ]]; then
  record_pass "Point-4 (GCS Hardening)" "gs://${GCS_BUCKET_NAME}: uniform_bucket_level_access=true, public_access_prevention=enforced"
else
  record_fail "Point-4 (GCS Hardening)" "gs://${GCS_BUCKET_NAME}: UBLA=${UBLA_VAL} (expected true), PAP=${PAP_VAL} (expected enforced)"
fi

# ------------------------------------------------------------------------------
# Point 5: AlloyDB Express enforces SSL=ENCRYPTED_ONLY, IAM auth=on, no Public IP
# ------------------------------------------------------------------------------
EXPRESS_JSON="$(gcloud alloydb instances describe "${INSTANCE_ID}" \
  --cluster="${CLUSTER_ID}" --region="${GCP_REGION}" --project="${GCP_PROJECT_ID}" \
  --format=json 2>/dev/null || echo '{}')"

SSL_MODE="$(printf '%s' "${EXPRESS_JSON}" | jq -r '.clientConnectionConfig.sslConfig.sslMode // "MISSING"')"
IAM_FLAG="$(printf '%s' "${EXPRESS_JSON}" | jq -r '.databaseFlags["alloydb.iam_authentication"] // "MISSING"')"
PUB_IP_ENABLED="$(printf '%s' "${EXPRESS_JSON}" | jq -r '.networkConfig.enablePublicIp // false')"
PUB_IP_ADDR="$(printf '%s' "${EXPRESS_JSON}" | jq -r '.publicIpAddress // ""')"

if [[ "${SSL_MODE}" == "ENCRYPTED_ONLY" && "${IAM_FLAG}" == "on" && "${PUB_IP_ENABLED}" != "true" && -z "${PUB_IP_ADDR}" ]]; then
  record_pass "Point-5 (AlloyDB Express)" "sslMode=ENCRYPTED_ONLY, alloydb.iam_authentication=on, enablePublicIp=${PUB_IP_ENABLED} (zero raw IPv4 public IP)"
else
  record_fail "Point-5 (AlloyDB Express)" "sslMode=${SSL_MODE}, iam_auth=${IAM_FLAG}, enablePublicIp=${PUB_IP_ENABLED}, publicIpAddress=${PUB_IP_ADDR:-<none>}"
fi

# ------------------------------------------------------------------------------
# Point 6: Protected VPCs intact + Terraform plan zero drift (exit code == 0)
# ------------------------------------------------------------------------------
VPC_LIST_NORM="${PROTECTED_VPCS//,/ }"
MISSING_VPCS=()
VERIFIED_VPCS=()
for vpc in ${VPC_LIST_NORM}; do
  [[ -z "${vpc}" ]] && continue
  if gcloud compute networks describe "${vpc}" --project="${GCP_PROJECT_ID}" >/dev/null 2>&1; then
    VERIFIED_VPCS+=("${vpc}")
  else
    MISSING_VPCS+=("${vpc}")
  fi
done

if [[ ${#MISSING_VPCS[@]} -eq 0 && ${#VERIFIED_VPCS[@]} -gt 0 ]]; then
  record_pass "Point-6a (Protected VPCs)" "All protected VPCs intact: ${VERIFIED_VPCS[*]}"
else
  record_fail "Point-6a (Protected VPCs)" "Missing protected VPC(s): ${MISSING_VPCS[*]:-<none configured>}"
fi

TF_TOKEN="${GOOGLE_OAUTH_ACCESS_TOKEN:-}"
if [[ -z "${TF_TOKEN}" ]]; then
  if [[ -n "${CLOUDSDK_CORE_ACCOUNT:-}" ]]; then
    TF_TOKEN="$(gcloud auth print-access-token)"
  else
    TF_TOKEN="$(gcloud auth application-default print-access-token 2>/dev/null || gcloud auth print-access-token)"
  fi
fi

TF_PLAN_LOG="$(mktemp)"
set +e
GOOGLE_OAUTH_ACCESS_TOKEN="${TF_TOKEN}" \
  terraform -chdir="${TF_DIR}" plan -detailed-exitcode -input=false -no-color >"${TF_PLAN_LOG}" 2>&1
TF_RC=$?
set -e

if [[ "${TF_RC}" -eq 0 ]]; then
  record_pass "Point-6b (Terraform Drift)" "terraform plan -detailed-exitcode returned 0 (zero infrastructure drift)"
else
  TF_TAIL="$(tail -n 12 "${TF_PLAN_LOG}" | tr '\n' ' ' | sed 's/  */ /g')"
  record_fail "Point-6b (Terraform Drift)" "terraform plan returned exit code ${TF_RC}: ${TF_TAIL:0:280}"
fi
rm -f "${TF_PLAN_LOG}"

# ------------------------------------------------------------------------------
# Point 7: Public-Only & Zero-Hardcoding Repository Audit (All Non-Ignored Files)
# ------------------------------------------------------------------------------
AUDIT_OUT="$(mktemp)"
set +e
REPO_ROOT="${REPO_ROOT}" AUDIT_EXTRA_DENY_PATTERNS="${AUDIT_EXTRA_DENY_PATTERNS:-}" python3 - <<'PY' >"${AUDIT_OUT}" 2>&1
import os
import re
import subprocess
import sys
from pathlib import Path

repo = Path(os.environ["REPO_ROOT"])
raw_files = subprocess.check_output(
    ["git", "-C", str(repo), "ls-files", "--cached", "--others", "--exclude-standard"],
    text=True,
)
files = [repo / line for line in raw_files.splitlines() if line.strip()]

# 100% public-safe generic compliance rules (zero sensitive literals embedded in script)
# Note: regexes use character classes where needed so the audit script never self-matches.
RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "hardcoded_cloud_run_url",
        re.compile(r"[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app", re.I),
    ),
    (
        "hardcoded_demo_project_id",
        re.compile(r"\b[a-z][a-z0-9-]*-(?:databases|apigee-x)-demo[0-9a-z-]*\b", re.I),
    ),
    (
        "hardcoded_gcp_project_number",
        re.compile(r"(?<![A-Za-z0-9_.-])[0-9]{12}(?![A-Za-z0-9_.-])"),
    ),
    (
        "internal_shortlink",
        re.compile(
            r"(?<![A-Za-z0-9_./:-])(?:g[o]|c[l]|xi[d])/[A-Za-z0-9._-]{2,}|"
            r"(?<![A-Za-z0-9_./:-])\b[b]/[0-9]{6,}"
        ),
    ),
    (
        "cjk_character",
        re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]"),
    ),
    (
        "legacy_locale_or_currency",
        re.compile(
            r"z[h][-_]T[W]|N[T]\$|price[_]tw[d]|title[_]z[h]|description[_]z[h]|jieb[a]",
            re.I,
        ),
    ),
    (
        "secret_or_private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
            r"AIza[0-9A-Za-z_-]{35}|"
            r"ghp_[0-9A-Za-z]{36}|"
            r'"type"\s*:\s*"service_account"'
        ),
    ),
]

# Non-placeholder email detector (allows example.com, novacart.example, and placeholder SA templates)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ALLOWED_EMAIL_SUFFIXES = (
    "@example.com",
    "@novacart.example",
    ".iam.gserviceaccount.com",
    ".iam",
)
# Hardcoded non-placeholder projects/<id>/ paths
PROJECT_PATH_RE = re.compile(r"projects/([a-z][a-z0-9-]{5,})/", re.I)
SAFE_PROJECT_TOKENS = (
    "your-",
    "example",
    "test-",
    "my-",
    "project-id",
    "project_id",
    "novacart-demo",
    "sample-",
    "placeholder",
)
MD_ESCAPED_DOLLAR_RE = re.compile(r"\\\$")

# Optional runtime extra denylist patterns (pipe- or newline-delimited)
extra_raw = os.environ.get("AUDIT_EXTRA_DENY_PATTERNS", "").strip()
if extra_raw:
    extra_parts = [p.strip() for p in re.split(r"[\n|]+", extra_raw) if p.strip()]
    for idx, pat in enumerate(extra_parts, 1):
        RULES.append((f"extra_deny_{idx}", re.compile(pat, re.I)))

violations: list[str] = []
scanned_files = 0

for p in sorted(files):
    if not p.is_file():
        continue
    rel = p.relative_to(repo).as_posix()
    # Skip npm lockfile hashes/URLs for numeric noise; still scan all source/docs/infra/tests
    if p.name == "package-lock.json":
        continue
    try:
        content = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue
    scanned_files += 1

    for lineno, line in enumerate(content.splitlines(), 1):
        for rule_name, rx in RULES:
            for m in rx.finditer(line):
                violations.append(f"{rel}:{lineno} [{rule_name}] {m.group(0)!r}")

        for m in EMAIL_RE.finditer(line):
            addr = m.group(0)
            lower_addr = addr.lower()
            if any(lower_addr.endswith(sfx) for sfx in ALLOWED_EMAIL_SUFFIXES):
                # Reject real project IDs inside SA / AlloyDB IAM emails if not parameterized
                if (
                    lower_addr.endswith(".iam.gserviceaccount.com")
                    or lower_addr.endswith(".iam")
                ) and not any(
                    tok in lower_addr for tok in ("your-", "example", "test-", "project", "<", "$", "{")
                ):
                    violations.append(f"{rel}:{lineno} [hardcoded_sa_email] {addr!r}")
                continue
            violations.append(f"{rel}:{lineno} [personal_or_corp_email] {addr!r}")

        for m in PROJECT_PATH_RE.finditer(line):
            proj_slug = m.group(1)
            if not any(tok in proj_slug.lower() for tok in SAFE_PROJECT_TOKENS):
                violations.append(f"{rel}:{lineno} [hardcoded_project_path] {m.group(0)!r}")

        if p.suffix == ".md":
            for m in MD_ESCAPED_DOLLAR_RE.finditer(line):
                violations.append(f"{rel}:{lineno} [md_escaped_dollar] {m.group(0)!r}")

# Structural check: backend intent_router.py must remain DB-driven with zero hardcoded brand tuples
router_file = repo / "src/backend/app/services/intent_router.py"
if router_file.is_file():
    rt = router_file.read_text(encoding="utf-8")
    for forbidden_symbol in ("HARDCODED_BRANDS", "STATIC_BRAND_LIST", "DEFAULT_RRF_WEIGHTS"):
        if forbidden_symbol in rt:
            violations.append(f"src/backend/app/services/intent_router.py [hardcoded_vocab] {forbidden_symbol}")

print(f"SCANNED_FILES={scanned_files}")
print(f"VIOLATION_COUNT={len(violations)}")
for v in violations:
    print(f"VIOLATION: {v}")
sys.exit(0 if not violations else 1)
PY
AUDIT_RC=$?
set -e

SCANNED_FILES="$(grep '^SCANNED_FILES=' "${AUDIT_OUT}" | head -n 1 | cut -d= -f2 || echo "0")"
VIOLATION_COUNT="$(grep '^VIOLATION_COUNT=' "${AUDIT_OUT}" | head -n 1 | cut -d= -f2 || echo "0")"

if [[ "${AUDIT_RC}" -eq 0 ]]; then
  record_pass "Point-7 (Public-Only Audit)" "Scanned ${SCANNED_FILES} non-ignored repo files: 0 compliance/hardcoding violations"
else
  record_fail "Point-7 (Public-Only Audit)" "Scanned ${SCANNED_FILES} non-ignored repo files: ${VIOLATION_COUNT} violation(s) found"
  grep '^VIOLATION:' "${AUDIT_OUT}" | sed 's/^/       /'
fi
rm -f "${AUDIT_OUT}"

printf '====================================================================================\n'
printf 'SECURITY & COMPLIANCE SUMMARY: %d/%d PASSED, %d FAILED\n' "${PASS_COUNT}" "${TOTAL_CHECKS}" "${FAIL_COUNT}"
printf '====================================================================================\n'

if [[ "${FAIL_COUNT}" -gt 0 ]]; then
  exit 1
fi
exit 0
