output "project_id" {
  description = "Target GCP project ID."
  value       = var.project_id
}

output "project_number" {
  description = "Target GCP project number."
  value       = data.google_project.current.number
}

output "region" {
  description = "Target GCP region."
  value       = var.region
}

output "vpc_network" {
  description = "Dedicated isolated VPC details for novacart-alloydb-express."
  value = {
    name                    = google_compute_network.vpc.name
    id                      = google_compute_network.vpc.id
    egress_subnet_cidr      = google_compute_subnetwork.egress.ip_cidr_range
    psc_alloydb_subnet_cidr = google_compute_subnetwork.psc_alloydb.ip_cidr_range
  }
}

output "alloydb_express" {
  description = "AlloyDB Express Pure PSC consumer endpoint, Private DNS, and IAM metadata."
  value = {
    cluster_id                    = var.alloydb_cluster_id
    instance_id                   = var.alloydb_instance_id
    db_name                       = var.alloydb_db_name
    instance_uri                  = local.effective_alloydb_instance_uri
    psc_configured                = local.psc_enabled
    psc_service_attachment        = var.alloydb_psc_service_attachment
    psc_dns_name                  = local.effective_psc_dns
    psc_endpoint_ip               = local.effective_psc_ip
    psc_forwarding_rule           = length(google_compute_forwarding_rule.alloydb_psc_endpoint) > 0 ? google_compute_forwarding_rule.alloydb_psc_endpoint[0].name : ""
    private_dns_zone              = length(google_dns_managed_zone.alloydb_psc) > 0 ? google_dns_managed_zone.alloydb_psc[0].name : ""
    public_dns_name               = local.effective_public_dns
    iam_db_user_backend           = local.backend_alloydb_iam_user
    iam_db_user_pipeline          = local.pipeline_alloydb_iam_user
    alloydb_service_agent         = google_project_service_identity.alloydb_sa.email
    cluster_service_account_email = var.alloydb_cluster_service_account_email
  }
}

output "storage_and_registry" {
  description = "Private UBLA GCS bucket (assets + Direct Iceberg warehouse) and Artifact Registry Docker repository."
  value = {
    gcs_bucket_name           = google_storage_bucket.assets.name
    gcs_bucket_url            = google_storage_bucket.assets.url
    iceberg_warehouse_uri     = local.iceberg_warehouse_uri
    public_access_prevention  = google_storage_bucket.assets.public_access_prevention
    artifact_registry_repo    = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.docker.repository_id}"
    artifact_registry_repo_id = google_artifact_registry_repository.docker.repository_id
  }
}

output "service_accounts" {
  description = "Least-privilege runtime, pipeline, and Google-managed service accounts."
  value = {
    frontend   = google_service_account.frontend.email
    backend    = google_service_account.backend.email
    pipeline   = google_service_account.pipeline.email
    alloydb_sa = google_project_service_identity.alloydb_sa.email
    iap_sa     = google_project_service_identity.iap_sa.email
  }
}

output "cloud_run" {
  description = "Cloud Run services (Frontend + Private IAM Backend) and Private Pipeline Job."
  value = {
    frontend_name            = google_cloud_run_v2_service.frontend.name
    frontend_url             = google_cloud_run_v2_service.frontend.uri
    frontend_auth_mode       = var.frontend_auth_mode
    frontend_iap_enabled     = google_cloud_run_v2_service.frontend.iap_enabled
    backend_name             = google_cloud_run_v2_service.backend.name
    backend_url              = google_cloud_run_v2_service.backend.uri
    pipeline_job_name        = google_cloud_run_v2_job.pipeline.name
    iap_authorized_members   = var.frontend_auth_mode == "iap" ? var.iap_authorized_members : []
    app_auth_users_secret_id = var.frontend_auth_mode == "app_login" ? google_secret_manager_secret.app_auth_users[0].secret_id : null
  }
}

output "frontend_auth_mode" {
  description = "Active authentication mode for the Frontend Cloud Run service (\"iap\" or \"app_login\")."
  value       = var.frontend_auth_mode
}

output "app_auth_users_secret_id" {
  description = "Secret Manager secret ID storing scrypt-hashed app_login users (null when frontend_auth_mode is \"iap\")."
  value       = var.frontend_auth_mode == "app_login" ? google_secret_manager_secret.app_auth_users[0].secret_id : null
}
