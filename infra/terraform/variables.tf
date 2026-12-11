variable "project_id" {
  description = "Target GCP project ID."
  type        = string
}

variable "region" {
  description = "Primary GCP region for NovaCart AlloyDB Express resources (must be an AlloyDB Express supported region)."
  type        = string
  default     = "us-west1"
}

variable "vpc_name" {
  description = "Dedicated isolated VPC name for novacart-alloydb-express."
  type        = string
  default     = "novacart-express-vpc"
}

variable "egress_subnet_cidr" {
  description = "Non-overlapping CIDR for Cloud Run Direct VPC Egress subnet."
  type        = string
  default     = "10.224.0.0/24"
}

variable "psc_subnet_cidr" {
  description = "Non-overlapping CIDR for AlloyDB Express Pure PSC consumer endpoint subnet."
  type        = string
  default     = "10.224.1.0/24"
}

variable "psc_endpoint_ip" {
  description = "Static internal IPv4 address reserved within psc_subnet_cidr for the AlloyDB Express PSC endpoint."
  type        = string
  default     = "10.224.1.2"
}

variable "alloydb_cluster_id" {
  description = "AlloyDB Express cluster ID (provisioned via scripts/provision_express.sh)."
  type        = string
  default     = "novacart-express-cluster"
}

variable "alloydb_instance_id" {
  description = "AlloyDB Express primary instance ID (provisioned via scripts/provision_express.sh)."
  type        = string
  default     = "novacart-express-primary"
}

variable "alloydb_db_name" {
  description = "PostgreSQL 18 database name inside AlloyDB Express."
  type        = string
  default     = "novacart_search"
}

variable "alloydb_instance_uri" {
  description = "Full AlloyDB Express primary instance resource URI (optional; defaults to projects/<project_id>/locations/<region>/clusters/<cluster_id>/instances/<instance_id>)."
  type        = string
  default     = ""
}

variable "alloydb_psc_service_attachment" {
  description = "AlloyDB Express primary PSC service attachment link returned by scripts/provision_express.sh. Leave empty during Stage 1 bootstrap; populate before Stage 2 apply."
  type        = string
  default     = ""
}

variable "alloydb_psc_dns_name" {
  description = "AlloyDB Express primary PSC DNS name returned by scripts/provision_express.sh. Leave empty during Stage 1 bootstrap; populate before Stage 2 apply."
  type        = string
  default     = ""
}

variable "alloydb_public_dns_name" {
  description = "AlloyDB Express primary Public DNS name returned by scripts/provision_express.sh (optional informational metadata)."
  type        = string
  default     = ""
}

variable "alloydb_cluster_service_account_email" {
  description = "Cluster-specific AlloyDB serviceAccountEmail returned by scripts/provision_express.sh (used for Direct Iceberg GCS reads and in-SQL AI calls alongside the project-level AlloyDB service agent)."
  type        = string
  default     = ""
}

variable "gcs_bucket_name" {
  description = "Private UBLA GCS bucket name for product assets and Direct Iceberg warehouse. Optional override; defaults to <project_id>-novacart-express-assets."
  type        = string
  default     = ""
}

variable "artifact_registry_repo_id" {
  description = "Artifact Registry Docker repository ID for NovaCart container images."
  type        = string
  default     = "novacart-alloydb-express"
}

variable "backend_image" {
  description = "Container image URI for the Private FastAPI Backend Cloud Run service."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "frontend_image" {
  description = "Container image URI for the Frontend Cloud Run service."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "pipeline_image" {
  description = "Container image URI for the Private Offline Ingestion / DDL Cloud Run Job."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "frontend_auth_mode" {
  description = "Frontend authentication mode: \"iap\" (Cloud Run built-in IAP, zero allUsers) or \"app_login\" (Secret Manager-backed username/password login)."
  type        = string
  default     = "iap"

  validation {
    condition     = contains(["iap", "app_login"], var.frontend_auth_mode)
    error_message = "frontend_auth_mode must be either \"iap\" or \"app_login\"."
  }
}

variable "app_auth_session_ttl_hours" {
  description = "Signed session cookie lifetime in hours when frontend_auth_mode is \"app_login\" (1 to 168)."
  type        = number
  default     = 12

  validation {
    condition     = var.app_auth_session_ttl_hours >= 1 && var.app_auth_session_ttl_hours <= 168 && floor(var.app_auth_session_ttl_hours) == var.app_auth_session_ttl_hours
    error_message = "app_auth_session_ttl_hours must be an integer between 1 and 168."
  }
}

variable "app_auth_users_secret_version" {
  description = "Secret Manager version of novacart-express-app-auth-users mounted by the frontend in app_login mode."
  type        = string
  default     = "latest"

  validation {
    condition     = can(regex("^(latest|[1-9][0-9]*)$", var.app_auth_users_secret_version))
    error_message = "app_auth_users_secret_version must be \"latest\" or a positive integer version string (e.g., \"2\")."
  }
}

variable "iap_authorized_members" {
  description = "IAM principals (e.g., domain:example.com, user:admin@example.com) granted roles/iap.httpsResourceAccessor on the Frontend Cloud Run service when frontend_auth_mode is \"iap\"."
  type        = list(string)
  default     = []
}

variable "labels" {
  description = "Common resource labels applied across novacart-alloydb-express infrastructure."
  type        = map(string)
  default = {
    project     = "novacart-alloydb-express"
    managed_by  = "terraform"
    environment = "demo"
  }
}
