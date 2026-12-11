# ==============================================================================
# Least-Privilege Service Accounts
# ==============================================================================

resource "google_service_account" "frontend" {
  account_id   = "sa-novacart-frontend"
  display_name = "NovaCart Frontend (Cloud Run Storefront & OIDC Proxy)"
  description  = "Runtime identity for NovaCart Next.js storefront; invokes private backend via OIDC and proxies private GCS assets."
  project      = var.project_id

  depends_on = [google_project_service.apis["iam.googleapis.com"]]
}

resource "google_service_account" "backend" {
  account_id   = "sa-novacart-backend"
  display_name = "NovaCart Backend (Private FastAPI Search & AI Service)"
  description  = "Runtime identity for private FastAPI service; connects to AlloyDB Express (PG18 IAM/mTLS) over Pure PSC and invokes Vertex AI, Vision, and Discovery Engine."
  project      = var.project_id

  depends_on = [google_project_service.apis["iam.googleapis.com"]]
}

resource "google_service_account" "pipeline" {
  account_id   = "sa-novacart-pipeline"
  display_name = "NovaCart Offline Data, Iceberg & DDL Pipeline"
  description  = "Execution identity for DDL/grants, catalog ingestion, embedding generation, and GCS Iceberg warehouse publishing."
  project      = var.project_id

  depends_on = [google_project_service.apis["iam.googleapis.com"]]
}

# ==============================================================================
# Project-Level Least-Privilege IAM Bindings
# ==============================================================================

locals {
  gcs_bucket_name = var.gcs_bucket_name != "" ? var.gcs_bucket_name : "${var.project_id}-novacart-express-assets"

  backend_project_roles = toset([
    "roles/alloydb.client",
    "roles/alloydb.databaseUser",
    "roles/aiplatform.user",
    "roles/discoveryengine.viewer",
    "roles/serviceusage.serviceUsageConsumer",
    "roles/logging.logWriter",
  ])

  pipeline_project_roles = toset([
    "roles/alloydb.client",
    "roles/alloydb.databaseUser",
    "roles/aiplatform.user",
    "roles/serviceusage.serviceUsageConsumer",
    "roles/logging.logWriter",
  ])

  frontend_project_roles = toset([
    "roles/logging.logWriter",
  ])

  # AlloyDB Service Agent roles:
  # - roles/aiplatform.user: in-SQL Gemini AI Functions via google_ml_integration
  # - roles/discoveryengine.viewer: includes discoveryengine.rankingConfigs.rank for ai.rank()
  alloydb_service_agent_roles = toset([
    "roles/aiplatform.user",
    "roles/discoveryengine.viewer",
  ])
}

resource "google_project_iam_member" "backend_roles" {
  for_each = local.backend_project_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.backend.email}"
}

resource "google_project_iam_member" "pipeline_roles" {
  for_each = local.pipeline_project_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.pipeline.email}"
}

resource "google_project_iam_member" "frontend_roles" {
  for_each = local.frontend_project_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.frontend.email}"
}

resource "google_project_iam_member" "alloydb_sa_roles" {
  for_each = local.alloydb_service_agent_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_project_service_identity.alloydb_sa.email}"
}

# Also grant the same least-privilege roles to the per-cluster serviceAccountEmail
# (when populated in Stage 2 after scripts/provision_express.sh).
resource "google_project_iam_member" "alloydb_cluster_sa_roles" {
  for_each = var.alloydb_cluster_service_account_email != "" ? local.alloydb_service_agent_roles : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${var.alloydb_cluster_service_account_email}"
}

# ==============================================================================
# Private UBLA GCS Bucket for Product Assets & Iceberg Warehouse (Zero allUsers)
# ==============================================================================

resource "google_storage_bucket" "assets" {
  name                        = local.gcs_bucket_name
  project                     = var.project_id
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = var.labels

  depends_on = [google_project_service.apis["storage.googleapis.com"]]
}

resource "google_storage_bucket_iam_member" "assets_frontend_viewer" {
  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.frontend.email}"
}

resource "google_storage_bucket_iam_member" "assets_backend_viewer" {
  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.backend.email}"
}

resource "google_storage_bucket_iam_member" "assets_pipeline_admin" {
  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.pipeline.email}"
}

# CRITICAL for AlloyDB PostgreSQL 18 Direct Iceberg Access (USING iceberg):
# Grants the AlloyDB Service Agent (and per-cluster serviceAccountEmail in Stage 2)
# read-only access to Iceberg Parquet/metadata files in GCS.
resource "google_storage_bucket_iam_member" "assets_alloydb_sa_viewer" {
  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_project_service_identity.alloydb_sa.email}"
}

resource "google_storage_bucket_iam_member" "assets_alloydb_cluster_sa_viewer" {
  count = var.alloydb_cluster_service_account_email != "" ? 1 : 0

  bucket = google_storage_bucket.assets.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${var.alloydb_cluster_service_account_email}"
}

# ==============================================================================
# Artifact Registry Docker Repository
# ==============================================================================

resource "google_artifact_registry_repository" "docker" {
  project       = var.project_id
  location      = var.region
  repository_id = var.artifact_registry_repo_id
  format        = "DOCKER"
  description   = "Container images for novacart-alloydb-express (backend, frontend, pipeline)."
  labels        = var.labels

  depends_on = [google_project_service.apis["artifactregistry.googleapis.com"]]
}

# ==============================================================================
# Application Login Secrets (Provisioned ONLY when frontend_auth_mode == "app_login")
# ==============================================================================

resource "google_secret_manager_secret" "app_auth_users" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  project   = var.project_id
  secret_id = "novacart-express-app-auth-users"
  labels    = var.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis["secretmanager.googleapis.com"]]
}

# Fail-closed empty bootstrap user list so Cloud Run starts cleanly on initial
# `terraform apply` (denying all logins until an operator adds scrypt-hashed
# users via `gcloud secrets versions add`).
resource "google_secret_manager_secret_version" "app_auth_users_bootstrap" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  secret      = google_secret_manager_secret.app_auth_users[0].id
  secret_data = "[]"

  lifecycle {
    ignore_changes = [secret_data]
  }
}

resource "random_password" "app_auth_session_secret" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  length  = 64
  special = false
}

resource "google_secret_manager_secret" "app_auth_session_secret" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  project   = var.project_id
  secret_id = "novacart-express-app-auth-session-secret"
  labels    = var.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis["secretmanager.googleapis.com"]]
}

resource "google_secret_manager_secret_version" "app_auth_session_secret" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  secret      = google_secret_manager_secret.app_auth_session_secret[0].id
  secret_data = random_password.app_auth_session_secret[0].result
}

resource "google_secret_manager_secret_iam_member" "frontend_app_auth_users_accessor" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.app_auth_users[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.frontend.email}"
}

resource "google_secret_manager_secret_iam_member" "frontend_app_auth_session_accessor" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.app_auth_session_secret[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.frontend.email}"
}
