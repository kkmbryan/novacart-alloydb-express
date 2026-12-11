# ==============================================================================
# Isolated VPC & Subnets (Pure PSC — Isolated From Existing Project VPCs)
# ==============================================================================
# Existing VPCs in the target GCP project remain strictly untouched. All subnets
# below reside in a dedicated, non-overlapping 10.224.0.0/23 space inside the
# configured region (default: us-west1).

resource "google_compute_network" "vpc" {
  name                    = var.vpc_name
  project                 = var.project_id
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
  description             = "Dedicated isolated VPC for novacart-alloydb-express (Pure PSC + Cloud Run Direct VPC Egress)."

  depends_on = [google_project_service.apis["compute.googleapis.com"]]
}

# 1. Cloud Run Direct VPC Egress subnet (Backend service + Pipeline job)
resource "google_compute_subnetwork" "egress" {
  name                     = "novacart-express-egress-subnet"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = var.egress_subnet_cidr
  private_ip_google_access = true
  description              = "Direct VPC Egress subnet for novacart-backend and novacart-pipeline-job."
}

# 2. AlloyDB Express Pure PSC consumer endpoint subnet
resource "google_compute_subnetwork" "psc_alloydb" {
  name                     = "novacart-express-psc-subnet"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = var.psc_subnet_cidr
  private_ip_google_access = true
  description              = "Consumer PSC forwarding rule subnet for AlloyDB Express (PostgreSQL 18)."
}
