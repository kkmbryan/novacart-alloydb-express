# ==============================================================================
# NovaCart AlloyDB Express Operations Makefile
# ==============================================================================
# 100% parameterized — zero hardcoded GCP project IDs, emails, domains, or IPs.
# ==============================================================================

SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

GCP_PROJECT_ID ?= $(strip $(shell gcloud config get-value project 2>/dev/null))
GCP_REGION     ?= us-west1
CLUSTER_ID     ?= novacart-express-cluster
INSTANCE_ID    ?= novacart-express-primary
DB_NAME        ?= novacart_search
AR_REPO        ?= $(GCP_REGION)-docker.pkg.dev/$(GCP_PROJECT_ID)/novacart-alloydb-express

PIPELINE_TAG   ?=
BACKEND_TAG    ?=
FRONTEND_TAG   ?=

BACKEND_URL                   ?=
FRONTEND_URL                  ?=
FRONTEND_AUTH_MODE            ?=
APP_AUTH_USERS_SECRET_VERSION ?=
ADMIN_IAM_USER                ?=
SCALE_TO_2_VCPU               ?= false

TF_EXTRA_VARS = $(strip \
  $(if $(strip $(PIPELINE_TAG)),-var="pipeline_image=$(AR_REPO)/pipeline:$(PIPELINE_TAG)",) \
  $(if $(strip $(BACKEND_TAG)),-var="backend_image=$(AR_REPO)/backend:$(BACKEND_TAG)",) \
  $(if $(strip $(FRONTEND_TAG)),-var="frontend_image=$(AR_REPO)/frontend:$(FRONTEND_TAG)",) \
  $(if $(strip $(FRONTEND_AUTH_MODE)),-var="frontend_auth_mode=$(FRONTEND_AUTH_MODE)",) \
  $(if $(strip $(APP_AUTH_USERS_SECRET_VERSION)),-var="app_auth_users_secret_version=$(APP_AUTH_USERS_SECRET_VERSION)",))

BACKEND_PYTEST := $(if $(wildcard src/backend/.venv/bin/pytest),src/backend/.venv/bin/pytest,pytest)

CHECK_GCP_PROJECT = if [[ -z "$(GCP_PROJECT_ID)" || "$(GCP_PROJECT_ID)" == "(unset)" ]]; then \
	echo "ERROR: GCP project ID is not set. Set GCP_PROJECT_ID=<your-project-id>" >&2; \
	exit 1; \
fi

.PHONY: help provision-express destroy-express tf-plan tf-apply tf-destroy \
        test test-backend test-frontend smoke-live security-audit

help: ## Show available operational targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

provision-express: ## Provision AlloyDB Express (PG18, 1-vCPU ZONAL, PSC + Public DNS, flags, IAM users)
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" \
	GCP_REGION="$(GCP_REGION)" \
	CLUSTER_ID="$(CLUSTER_ID)" \
	INSTANCE_ID="$(INSTANCE_ID)" \
	DB_NAME="$(DB_NAME)" \
	BACKEND_SA_EMAIL="sa-novacart-backend@$(GCP_PROJECT_ID).iam.gserviceaccount.com" \
	PIPELINE_SA_EMAIL="sa-novacart-pipeline@$(GCP_PROJECT_ID).iam.gserviceaccount.com" \
	ADMIN_IAM_USER="$(ADMIN_IAM_USER)" \
	SCALE_TO_2_VCPU="$(SCALE_TO_2_VCPU)" \
		bash scripts/provision_express.sh

destroy-express: ## Delete AlloyDB Express cluster via v1beta REST (force=true)
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" \
	GCP_REGION="$(GCP_REGION)" \
	CLUSTER_ID="$(CLUSTER_ID)" \
		bash scripts/destroy_express.sh

tf-plan: ## Run zero-drift Terraform plan
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	TOKEN="$$(gcloud auth application-default print-access-token)"; \
	TF_PROJECT_ARGS=(); \
	if [[ ! -f infra/terraform/terraform.tfvars ]] || ! grep -Eq '^[[:space:]]*project_id[[:space:]]*=' infra/terraform/terraform.tfvars; then \
	  TF_PROJECT_ARGS=("-var=project_id=$(GCP_PROJECT_ID)"); \
	fi; \
	cd infra/terraform && \
	GOOGLE_OAUTH_ACCESS_TOKEN="$$TOKEN" CLOUDSDK_AUTH_ACCESS_TOKEN="$$TOKEN" \
		terraform plan -detailed-exitcode -input=false $${TF_PROJECT_ARGS[@]+"$${TF_PROJECT_ARGS[@]}"} $(TF_EXTRA_VARS)

tf-apply: ## Apply Terraform stack with VPC isolation safety wrapper
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" GCP_REGION="$(GCP_REGION)" \
		bash scripts/tf_apply.sh $(TF_EXTRA_VARS)

tf-destroy: ## Safely destroy ONLY novacart-alloydb-express Terraform resources (shared-project safe)
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" GCP_REGION="$(GCP_REGION)" \
		bash scripts/tf_destroy.sh $(TF_EXTRA_VARS)

test: test-backend test-frontend ## Run all offline backend (pytest) and frontend (vitest) unit tests

test-backend: ## Run FastAPI backend unit tests (pytest)
	@if [[ -d tests/backend ]]; then \
	  $(BACKEND_PYTEST) -v tests/backend/; \
	else \
	  echo "INFO: tests/backend not yet present (created in Phase 3)."; \
	fi

test-frontend: ## Run Next.js frontend unit tests (vitest via NVM/system Node)
	@if [[ -f src/frontend/package.json ]]; then \
	  NODE_BIN="$$(command -v npm >/dev/null 2>&1 && dirname "$$(command -v npm)" || ls -d "$(HOME)"/.nvm/versions/node/v*/bin 2>/dev/null | sort -V | tail -n 1)"; \
	  if [[ -z "$$NODE_BIN" ]]; then echo "ERROR: npm not found on PATH or under ~/.nvm" >&2; exit 1; fi; \
	  PATH="$$NODE_BIN:$$PATH" npm --prefix src/frontend test; \
	else \
	  echo "INFO: src/frontend/package.json not yet present (created in Phase 4)."; \
	fi

smoke-live: ## Run live E2E API verification via ADC OIDC
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	if [[ ! -f tests/e2e/run_live_smoke.py ]]; then \
	  echo "ERROR: tests/e2e/run_live_smoke.py not yet present (created in Phase 5)." >&2; \
	  exit 1; \
	fi; \
	RESOLVED_BACKEND_URL="$(BACKEND_URL)"; \
	if [[ -z "$$RESOLVED_BACKEND_URL" ]]; then \
	  TOKEN="$$(gcloud auth application-default print-access-token)"; \
	  RESOLVED_BACKEND_URL="$$(CLOUDSDK_AUTH_ACCESS_TOKEN="$$TOKEN" gcloud run services describe novacart-backend --project="$(GCP_PROJECT_ID)" --region="$(GCP_REGION)" --format="value(status.url)")"; \
	fi; \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" BACKEND_URL="$$RESOLVED_BACKEND_URL" \
		python3 tests/e2e/run_live_smoke.py

security-audit: ## Run negative security posture & Terraform zero-drift audit
	@set -euo pipefail; \
	$(CHECK_GCP_PROJECT); \
	if [[ ! -f tests/security/verify_posture.sh ]]; then \
	  echo "ERROR: tests/security/verify_posture.sh not yet present (created in Phase 5)." >&2; \
	  exit 1; \
	fi; \
	GCP_PROJECT_ID="$(GCP_PROJECT_ID)" GCP_REGION="$(GCP_REGION)" \
		BACKEND_URL="$(BACKEND_URL)" FRONTEND_URL="$(FRONTEND_URL)" \
		FRONTEND_AUTH_MODE="$(FRONTEND_AUTH_MODE)" \
		APP_AUTH_USERS_SECRET_VERSION="$(APP_AUTH_USERS_SECRET_VERSION)" \
		bash tests/security/verify_posture.sh
