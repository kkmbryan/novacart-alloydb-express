# ==============================================================================
# AlloyDB Express Pure PSC Consumer Endpoint & Private Cloud DNS Zone
# ==============================================================================
# Conditional on var.alloydb_psc_service_attachment so Terraform Stage 1 can
# bootstrap VPC, GCS, AR, and IAM before `scripts/provision_express.sh` creates
# the AlloyDB Express cluster/primary via `alloydb.googleapis.com/v1beta`, and
# Stage 2 wires the Pure PSC forwarding rule and Private DNS cleanly.

locals {
  psc_enabled          = var.alloydb_psc_service_attachment != ""
  psc_dns_enabled      = local.psc_enabled && var.alloydb_psc_dns_name != ""
  alloydb_psc_dns_fqdn = local.psc_dns_enabled ? "${trimsuffix(var.alloydb_psc_dns_name, ".")}." : ""
}

resource "google_compute_address" "alloydb_psc_ip" {
  count = local.psc_enabled ? 1 : 0

  name         = "novacart-express-alloydb-psc-ip"
  project      = var.project_id
  region       = var.region
  address_type = "INTERNAL"
  subnetwork   = google_compute_subnetwork.psc_alloydb.id
  address      = var.psc_endpoint_ip
  description  = "Internal consumer PSC endpoint IP for AlloyDB Express PG18 primary."
}

resource "google_compute_forwarding_rule" "alloydb_psc_endpoint" {
  count = local.psc_enabled ? 1 : 0

  name                    = "novacart-express-alloydb-psc-ep"
  project                 = var.project_id
  region                  = var.region
  network                 = google_compute_network.vpc.id
  ip_address              = google_compute_address.alloydb_psc_ip[0].self_link
  target                  = var.alloydb_psc_service_attachment
  load_balancing_scheme   = ""
  allow_psc_global_access = false
  description             = "PSC consumer forwarding rule targeting AlloyDB Express PG18 primary service attachment."
}

# Private Cloud DNS zone attached strictly to novacart-express-vpc so
# alloydb-python-connector (IPTypes.PSC) resolves psc_dns_name -> consumer PSC IP.
resource "google_dns_managed_zone" "alloydb_psc" {
  count = local.psc_dns_enabled ? 1 : 0

  name        = "novacart-express-alloydb-psc-zone"
  project     = var.project_id
  dns_name    = local.alloydb_psc_dns_fqdn
  description = "Private Cloud DNS zone mapping AlloyDB Express PG18 PSC DNS name to internal PSC endpoint IP."
  visibility  = "private"
  labels      = var.labels

  private_visibility_config {
    networks {
      # Use canonical www.googleapis.com network URL so Cloud DNS accepts it under
      # both standard HTTPS and CBA mTLS (GOOGLE_API_USE_CLIENT_CERTIFICATE=true).
      network_url = "https://www.googleapis.com/compute/v1/projects/${var.project_id}/global/networks/${google_compute_network.vpc.name}"
    }
  }

  depends_on = [google_project_service.apis["dns.googleapis.com"]]
}

resource "google_dns_record_set" "alloydb_psc_a" {
  count = local.psc_dns_enabled ? 1 : 0

  project      = var.project_id
  managed_zone = google_dns_managed_zone.alloydb_psc[0].name
  name         = google_dns_managed_zone.alloydb_psc[0].dns_name
  type         = "A"
  ttl          = 300
  rrdatas      = [google_compute_address.alloydb_psc_ip[0].address]
}
