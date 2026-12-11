#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Safe Terraform Apply Wrapper for novacart-alloydb-express
# - Supports ADC (default) and CBA mTLS / CLOUDSDK_CORE_ACCOUNT environments
# - Verifies configured protected VPCs remain untouched before and after apply
#   (customize via space-separated PROTECTED_VPCS env var; defaults to "default")
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${REPO_ROOT}/infra/terraform"

PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [[ -z "${PROJECT_ID}" || "${PROJECT_ID}" == "(unset)" ]]; then
  echo "ERROR: GCP project ID is not set. Export GCP_PROJECT_ID=<your-project-id> or run 'gcloud config set project <your-project-id>'." >&2
  exit 1
fi

PROTECTED_VPCS_EXPLICIT="${PROTECTED_VPCS+set}"
PROTECTED_VPCS="${PROTECTED_VPCS-default}"

if [[ ! -d "${TF_DIR}" ]]; then
  echo "ERROR: Terraform directory not found at ${TF_DIR}" >&2
  exit 1
fi

echo "[1/5] Resolving OAuth access token..."
if [[ -n "${GOOGLE_OAUTH_ACCESS_TOKEN:-}" ]]; then
  echo "Using pre-set GOOGLE_OAUTH_ACCESS_TOKEN from environment."
elif [[ -n "${CLOUDSDK_CORE_ACCOUNT:-}" ]]; then
  export CLOUDSDK_CORE_DISABLE_PROMPTS=1
  export GOOGLE_OAUTH_ACCESS_TOKEN="$(gcloud auth print-access-token)"
  echo "Fetched OAuth access token for CLOUDSDK_CORE_ACCOUNT=${CLOUDSDK_CORE_ACCOUNT}."
else
  ACCESS_TOKEN="$(gcloud auth application-default print-access-token)"
  export GOOGLE_OAUTH_ACCESS_TOKEN="${ACCESS_TOKEN}"
  export CLOUDSDK_AUTH_ACCESS_TOKEN="${ACCESS_TOKEN}"
  echo "Fetched ADC OAuth access token."
fi

echo "[2/5] Pre-flight VPC isolation snapshot (${PROJECT_ID})..."
PRE_VPCS="$(gcloud compute networks list --project="${PROJECT_ID}" --format="value(name)" | sort || true)"
echo "Existing VPCs:"
if [[ -n "${PRE_VPCS}" ]]; then
  echo "${PRE_VPCS}" | sed 's/^/  - /'
else
  echo "  (none)"
fi

VERIFIED_PROTECTED_VPCS=()
for vpc in ${PROTECTED_VPCS}; do
  if gcloud compute networks describe "${vpc}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    VERIFIED_PROTECTED_VPCS+=("${vpc}")
  elif [[ -n "${PROTECTED_VPCS_EXPLICIT}" ]]; then
    echo "ERROR: Pre-flight check failed — protected VPC '${vpc}' not found in project '${PROJECT_ID}'." >&2
    exit 1
  else
    echo "INFO: Default VPC '${vpc}' is not present in project '${PROJECT_ID}' (set PROTECTED_VPCS=\"<vpc1> <vpc2>\" to verify specific VPCs)."
  fi
done

echo "[3/5] Running terraform init, fmt check & validate..."
cd "${TF_DIR}"
terraform init -input=false
terraform fmt -check -recursive
terraform validate

TF_PROJECT_ARGS=()
HAS_PROJECT_VAR="false"
for arg in "$@"; do
  if [[ "${arg}" == -var=project_id=* || "${arg}" == -var=\"project_id=* || "${arg}" == project_id=* ]]; then
    HAS_PROJECT_VAR="true"
  fi
done
if [[ "${HAS_PROJECT_VAR}" == "false" ]] && { [[ ! -f "${TF_DIR}/terraform.tfvars" ]] || ! grep -Eq '^[[:space:]]*project_id[[:space:]]*=' "${TF_DIR}/terraform.tfvars"; }; then
  TF_PROJECT_ARGS+=("-var=project_id=${PROJECT_ID}")
fi

echo "[4/5] Running terraform apply..."
terraform apply ${TF_PROJECT_ARGS[@]+"${TF_PROJECT_ARGS[@]}"} "$@"

echo "[5/5] Post-apply VPC isolation safety check..."
if [[ ${#VERIFIED_PROTECTED_VPCS[@]} -gt 0 ]]; then
  for vpc in "${VERIFIED_PROTECTED_VPCS[@]}"; do
    if ! gcloud compute networks describe "${vpc}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
      echo "CRITICAL: Protected VPC '${vpc}' check failed!" >&2
      exit 1
    fi
  done
  echo "Verified protected VPCs (${VERIFIED_PROTECTED_VPCS[*]}) remain intact."
else
  echo "No pre-existing protected VPCs configured to verify."
fi
echo "Terraform apply completed cleanly."
