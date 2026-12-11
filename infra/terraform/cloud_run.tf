locals {
  effective_alloydb_instance_uri = (
    var.alloydb_instance_uri != ""
    ? var.alloydb_instance_uri
    : "projects/${var.project_id}/locations/${var.region}/clusters/${var.alloydb_cluster_id}/instances/${var.alloydb_instance_id}"
  )
  effective_psc_ip          = length(google_compute_address.alloydb_psc_ip) > 0 ? google_compute_address.alloydb_psc_ip[0].address : ""
  effective_psc_dns         = trimsuffix(var.alloydb_psc_dns_name, ".")
  effective_public_dns      = trimsuffix(var.alloydb_public_dns_name, ".")
  backend_alloydb_iam_user  = trimsuffix(google_service_account.backend.email, ".gserviceaccount.com")
  pipeline_alloydb_iam_user = trimsuffix(google_service_account.pipeline.email, ".gserviceaccount.com")
  iceberg_warehouse_uri     = "gs://${google_storage_bucket.assets.name}/iceberg-warehouse"
}

# ==============================================================================
# Private Cloud Run Backend Service (FastAPI — Zero Unauthenticated Access)
# ==============================================================================

resource "google_cloud_run_v2_service" "backend" {
  name                = "novacart-backend"
  project             = var.project_id
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  description         = "Private FastAPI hybrid search, AI Functions & Iceberg diagnostics service for NovaCart AlloyDB Express (IAM invoker strictly limited to sa-novacart-frontend)."
  labels              = var.labels

  template {
    service_account = google_service_account.backend.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.vpc.name
        subnetwork = google_compute_subnetwork.egress.name
      }
    }

    containers {
      image = var.backend_image

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }
      env {
        name  = "CACHE_BACKEND"
        value = "memory"
      }
      env {
        name  = "ALLOYDB_INSTANCE_URI"
        value = local.effective_alloydb_instance_uri
      }
      env {
        name  = "ALLOYDB_PSC_DNS"
        value = local.effective_psc_dns
      }
      env {
        name  = "ALLOYDB_PSC_IP"
        value = local.effective_psc_ip
      }
      env {
        name  = "ALLOYDB_PUBLIC_DNS"
        value = local.effective_public_dns
      }
      env {
        name  = "ALLOYDB_DB_USER"
        value = local.backend_alloydb_iam_user
      }
      env {
        name  = "ALLOYDB_DB_NAME"
        value = var.alloydb_db_name
      }
      env {
        name  = "GCS_BUCKET_NAME"
        value = google_storage_bucket.assets.name
      }
      env {
        name  = "ICEBERG_WAREHOUSE_URI"
        value = local.iceberg_warehouse_uri
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.apis["run.googleapis.com"],
    google_project_iam_member.backend_roles,
    google_compute_forwarding_rule.alloydb_psc_endpoint,
    google_dns_record_set.alloydb_psc_a,
  ]
}

# Strictly allow ONLY sa-novacart-frontend to invoke the private backend (ZERO allUsers).
resource "google_cloud_run_v2_service_iam_member" "backend_invoker_frontend" {
  project  = var.project_id
  location = google_cloud_run_v2_service.backend.location
  name     = google_cloud_run_v2_service.backend.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.frontend.email}"
}

# ==============================================================================
# Cloud Run Frontend Service (Next.js — Dual Mode: "iap" | "app_login")
# ==============================================================================

resource "google_cloud_run_v2_service" "frontend" {
  name                = "novacart-frontend"
  project             = var.project_id
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  iap_enabled         = var.frontend_auth_mode == "iap"
  deletion_protection = false
  description = (
    var.frontend_auth_mode == "iap"
    ? "IAP-protected Next.js storefront & OIDC API/image proxy for NovaCart AlloyDB Express (zero VPC egress, zero allUsers)."
    : "App-login protected Next.js storefront & OIDC API/image proxy for NovaCart AlloyDB Express (zero VPC egress; fail-closed session auth)."
  )
  labels = var.labels

  template {
    service_account = google_service_account.frontend.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = var.frontend_image

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      env {
        name  = "BACKEND_URL"
        value = google_cloud_run_v2_service.backend.uri
      }
      env {
        name  = "GCS_BUCKET_NAME"
        value = google_storage_bucket.assets.name
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GCP_REGION"
        value = var.region
      }

      dynamic "env" {
        for_each = var.frontend_auth_mode == "app_login" ? [1] : []
        content {
          name  = "APP_AUTH_MODE"
          value = "app_login"
        }
      }
      dynamic "env" {
        for_each = var.frontend_auth_mode == "app_login" ? [1] : []
        content {
          name  = "APP_AUTH_SESSION_TTL_HOURS"
          value = tostring(var.app_auth_session_ttl_hours)
        }
      }
      dynamic "env" {
        for_each = var.frontend_auth_mode == "app_login" ? [1] : []
        content {
          name = "APP_AUTH_USERS_JSON"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app_auth_users[0].secret_id
              version = var.app_auth_users_secret_version
            }
          }
        }
      }
      dynamic "env" {
        for_each = var.frontend_auth_mode == "app_login" ? [1] : []
        content {
          name = "APP_AUTH_SESSION_SECRET"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app_auth_session_secret[0].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.apis["run.googleapis.com"],
    google_project_service.apis["iap.googleapis.com"],
    google_project_service_identity.iap_sa,
    google_cloud_run_v2_service_iam_member.backend_invoker_frontend,
    google_secret_manager_secret_version.app_auth_users_bootstrap,
    google_secret_manager_secret_version.app_auth_session_secret,
    google_secret_manager_secret_iam_member.frontend_app_auth_users_accessor,
    google_secret_manager_secret_iam_member.frontend_app_auth_session_accessor,
  ]
}

# Mode "iap": Grant IAP service agent permission to invoke the Frontend Cloud Run service.
resource "google_cloud_run_v2_service_iam_member" "frontend_invoker_iap" {
  count = var.frontend_auth_mode == "iap" ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_service.frontend.location
  name     = google_cloud_run_v2_service.frontend.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_project_service_identity.iap_sa.email}"
}

# Mode "iap": Grant authorized users/domains access through Cloud Run built-in IAP.
resource "google_iap_web_cloud_run_service_iam_member" "frontend_iap_access" {
  for_each = var.frontend_auth_mode == "iap" ? toset(var.iap_authorized_members) : toset([])

  project                = var.project_id
  location               = google_cloud_run_v2_service.frontend.location
  cloud_run_service_name = google_cloud_run_v2_service.frontend.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value

  depends_on = [google_cloud_run_v2_service_iam_member.frontend_invoker_iap]
}

# Mode "app_login": Permit browser access to /login on the Frontend Cloud Run service
# while Next.js middleware enforces fail-closed authentication. Backend stays 100% private IAM.
resource "google_cloud_run_v2_service_iam_member" "frontend_public_invoker" {
  count = var.frontend_auth_mode == "app_login" ? 1 : 0

  project  = var.project_id
  location = google_cloud_run_v2_service.frontend.location
  name     = google_cloud_run_v2_service.frontend.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ==============================================================================
# Private Cloud Run Job for DDL, Grants, Catalog Ingestion & Iceberg Publishing
# ==============================================================================

resource "google_cloud_run_v2_job" "pipeline" {
  name                = "novacart-pipeline-job"
  project             = var.project_id
  location            = var.region
  deletion_protection = false
  labels              = var.labels

  template {
    task_count = 1

    template {
      service_account = google_service_account.pipeline.email
      timeout         = "3600s"
      max_retries     = 1

      vpc_access {
        egress = "PRIVATE_RANGES_ONLY"
        network_interfaces {
          network    = google_compute_network.vpc.name
          subnetwork = google_compute_subnetwork.egress.name
        }
      }

      containers {
        image = var.pipeline_image

        resources {
          limits = {
            cpu    = "2"
            memory = "4Gi"
          }
        }

        env {
          name  = "GCP_PROJECT_ID"
          value = var.project_id
        }
        env {
          name  = "GCP_REGION"
          value = var.region
        }
        env {
          name  = "ALLOYDB_INSTANCE_URI"
          value = local.effective_alloydb_instance_uri
        }
        env {
          name  = "ALLOYDB_PSC_DNS"
          value = local.effective_psc_dns
        }
        env {
          name  = "ALLOYDB_PSC_IP"
          value = local.effective_psc_ip
        }
        env {
          name  = "ALLOYDB_PUBLIC_DNS"
          value = local.effective_public_dns
        }
        env {
          name  = "ALLOYDB_DB_USER"
          value = local.pipeline_alloydb_iam_user
        }
        env {
          name  = "ALLOYDB_DB_NAME"
          value = var.alloydb_db_name
        }
        env {
          name  = "GCS_BUCKET_NAME"
          value = google_storage_bucket.assets.name
        }
        env {
          name  = "ICEBERG_WAREHOUSE_URI"
          value = local.iceberg_warehouse_uri
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
    ]
  }

  depends_on = [
    google_project_service.apis["run.googleapis.com"],
    google_project_iam_member.pipeline_roles,
    google_compute_forwarding_rule.alloydb_psc_endpoint,
    google_dns_record_set.alloydb_psc_a,
  ]
}
