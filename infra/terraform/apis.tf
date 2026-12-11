locals {
  required_apis = toset([
    "aiplatform.googleapis.com",
    "alloydb.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "compute.googleapis.com",
    "discoveryengine.googleapis.com",
    "dns.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "iap.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
    "vision.googleapis.com",
  ])
}

data "google_project" "current" {
  project_id = var.project_id
}

# CRITICAL SHARED-PROJECT GUARDRAIL:
# disable_on_destroy and disable_dependent_services MUST remain false so
# `terraform destroy` never disables APIs relied upon by other workloads in the same GCP project.
resource "google_project_service" "apis" {
  for_each = local.required_apis

  project                    = var.project_id
  service                    = each.value
  disable_on_destroy         = false
  disable_dependent_services = false
}

# Ensure Google-managed service agents exist before binding least-privilege IAM roles.
resource "google_project_service_identity" "alloydb_sa" {
  provider = google-beta
  project  = var.project_id
  service  = "alloydb.googleapis.com"

  depends_on = [google_project_service.apis["alloydb.googleapis.com"]]
}

resource "google_project_service_identity" "iap_sa" {
  provider = google-beta
  project  = var.project_id
  service  = "iap.googleapis.com"

  depends_on = [google_project_service.apis["iap.googleapis.com"]]
}
