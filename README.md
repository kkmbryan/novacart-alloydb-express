# NovaCart — AlloyDB Express AI-Native Commerce

**NovaCart** is a production-patterned, scale-to-zero e-commerce reference application built for the **AlloyDB Express Hackathon**, targeting **Best Combo** (*AI Search + In-SQL AI Functions with Smart Batching + Direct Iceberg Access*) and **Best Friction Log**.

Powered by **AlloyDB Express (PostgreSQL 18)**, **Private Service Connect (PSC)**, **Cloud Run**, **Vertex AI Unified Multimodal Embeddings (`gemini-embedding-2`, 768-d)**, and a **Google Cloud Storage (GCS) Apache Iceberg v2** lakehouse, NovaCart executes hybrid multimodal product search, transactional flash-sale inventory checks, zero-ETL historical order/review analytics, and smart-batched generative AI reasoning inside **a single PostgreSQL 18 query** — while scaling to **`$0/hr` at idle**.

![NovaCart AlloyDB Express Architecture](docs/assets/novacart_alloydb_express_architecture_diagram.png)

---

## Verified Benchmarks & Highlights

| Capability | Verified Measurement on AlloyDB Express PG18 (`1 vCPU / 4 GB`, `us-west1`) |
| --- | --- |
| **Operational DB Footprint (10,000 SKUs)** | **`194.4 MB`** post-`VACUUM FULL` (**`9.5%`** of 2 GB/month Free Tier; **`0.95%`** of 20 GB cap) |
| **Hybrid Vector + Lexical Search** | ScaNN `SQ8` (Multimodal + Visual): **`Recall@50 = 100.0%`** (**`5.14 ms`** ANN vs **`58.31 ms`** exact = **`11.3x`** speedup) · **`NDCG@10 = 0.9733`** · English BM25 **`31.9 ms`** · GA `pg_trgm` **`15.96 ms`** |
| **Direct Iceberg Access (`USING iceberg`)** | **`0 B`** AlloyDB local disk for **250,000 orders** (`1.64 s` streaming scan) + **50,000 reviews** (`83 ms` scan) in GCS |
| **7 In-SQL AI Functions (Warm)** | **`319 ms`** `ai.rank()` · **`681–997 ms`** `ai.classify()` / `ai.extract()` / `ai.generate()` · Smart-Batched `ai.if()` · `ai.analyze_sentiment()` · `ai.agg_summarize()` · `ai.forecast()` probe |
| **True Scale-to-Zero Economics** | **`$0.00/hr`** idle compute (15-min Express auto-pause + `< 2 s` resume, Cloud Run `min=0`, zero always-on Valkey) |
| **Verification & Quality Gates** | **`18/18`** live E2E PASS · **`10/10`** security & public-only audit PASS · **`86/86`** offline unit tests PASS (`63` pytest + `23` Vitest) |
| **Category 5 Friction Log** | **12 empirically verified Preview findings** (2 Critical, 6 High, 2 Medium, 2 Low) with workarounds & Top 3 Pre-GA fixes |

---

## Why NovaCart Stands Out

- **10,000 English SKUs (USD `$` Pricing):** 9,800 stratified real studio products curated from the Amazon Berkeley Objects (ABO) dataset plus 200 curated NovaCart hero SKUs, normalized to 512x512 JPEG assets in private GCS (`<YOUR_BUCKET_NAME>`).
- **True `$0/hr` Idle Scale-to-Zero Stack:** AlloyDB Express PG18 (`1 vCPU / 4 GB RAM`, auto-pauses after 15 minutes of zero connections, `< 2 s` resume) + Cloud Run (scale-to-zero frontend & private backend) + GCS Apache Iceberg v2 + zero-cost pluggable cache (`InMemoryCache` default; optional Valkey adapter without requiring an always-on cache cluster).
- **Direct Iceberg Access (`USING iceberg`):** Streams **250,000 historical orders** (`1.64 s`) and **50,000 customer reviews** (`83 ms`) stored as Apache Iceberg v2 Parquet tables in GCS with **0 B of AlloyDB operational disk**, joined live against operational catalog and inventory tables.
- **7 In-SQL AlloyDB AI Functions (`google_ml_integration`) + Forecast Probe:**
  - `ai.if()` with a live **Smart Batching** A/B benchmark toggle (`enable_ai_function_acceleration` `on` vs. `off`)
  - `ai.rank()` (`319 ms` warm) guarded by a `< 200 ms` HTTP `429` Circuit Breaker
  - `ai.classify()` & `ai.extract()` (`681–997 ms` warm) for zero-shot taxonomy tagging and structured attribute extraction
  - `ai.analyze_sentiment()` & `ai.agg_summarize()` for Iceberg buyer-review polarity and consensus synthesis
  - `ai.generate()` for concise in-SQL buyer recommendation and product comparison summaries
  - `ai.forecast()` probe evaluating in-database demand forecasting over Iceberg daily order series (with automatic seasonal fallback)
- **Hybrid & Multimodal AI Search (Unified `gemini-embedding-2`, 768-d):** **ScaNN `SQ8` (Multimodal + Visual)** (`num_leaves = 100`) across two `STORAGE EXTERNAL` `VECTOR(768)` columns in `product_vectors` powered by a single unified `gemini-embedding-2` model — `multimodal_embedding` (`[Image+Text]` for Hybrid Search & CIR, **`NDCG@10 = 0.9733`**) and `image_embedding` (`[Pure Photo]` for Visual Search & `< 2 ms` Category Centroids) — eliminating dual-model complexity in `us-west1` (`~82 ms` proximity to `global`) and cutting one-time 10k embedding prep to **`~$1.20 USD`**, achieving **`Recall@50 = 100.0%`** (**`5.14 ms`** ANN vs **`58.31 ms`** exact = **`11.3x`** speedup) fused with English `pg_textsearch` BM25 (**`31.9 ms`**), PostgreSQL built-in `pg_trgm` (`idx_pc_trgm`, **`15.96 ms`**, zero custom AlloyDB flag required), and a `< 1 ms` AlloyDB-driven Aho-Corasick Intent Router.
- **Interactive Storefront + Architect X-Ray Drawer:** Features 1-click **4-Pillar Quick Demos** (`Ultimate Best Combo`, `Dyson V15`, `Quiet Dehumidifier`, `Nike Running Shoes`, `Visual CIR`, `Smart Batching Benchmark`, `Lakehouse Radar`), **AI Catalog Studio**, and a live **Architect X-Ray** drawer displaying `EXPLAIN ANALYZE`, ScaNN Inline Filtering, Smart Batching telemetry, `Recall@50 = 100.0%`, HOT-update metrics, and Express scale-to-zero status.

---

## Key Documentation

| Document | Audience & Focus |
| --- | --- |
| [docs/novacart_alloydb_express_architecture.md](./docs/novacart_alloydb_express_architecture.md) | System topology, 4 Mermaid architecture/sequence/ER diagrams, AlloyDB Express limits & sizing budget, 9 ADRs (ADR-01 to ADR-09), and USD cost analysis. |
| [docs/novacart_alloydb_express_use_cases.md](./docs/novacart_alloydb_express_use_cases.md) | Hackathon category traceability matrix and detailed specifications for **UC-01 through UC-12** with English USD (`$`) queries, X-Ray criteria, and pass/fail gates. |
| [docs/novacart_alloydb_express_friction_log.md](./docs/novacart_alloydb_express_friction_log.md) | **Category 5 Friction Log** — **12 verified AlloyDB Express Preview findings** (2 Critical, 6 High, 2 Medium, 2 Low), Top 3 Pre-GA fixes, exact repros, and workarounds. |
| [docs/novacart_alloydb_express_runbook.md](./docs/novacart_alloydb_express_runbook.md) | **Operator & Presenter Runbook** — reproducible deployment (`create-time` flags -> Terraform -> 10k SKU/Iceberg load -> Cloud Run), 5-min pre-demo checklist, 4-min live demo script, and teardown. |
| [db/README.md](./db/README.md) | AlloyDB PG18 DDL execution order, vertical 3-table HOT isolation, ScaNN `SQ8` tuning, Direct Iceberg streaming rules, and dynamic least-privilege IAM grants. |

---

## Repository Map

| Path | Ownership & Purpose |
| --- | --- |
| `docs/` | Architecture blueprint, UC-01–UC-12 specification, **12-finding Category 5 Friction Log**, architecture diagram (`docs/assets/`), and Operator/Presenter Runbook. |
| `scripts/` & `Makefile` | Idempotent `v1beta` REST AlloyDB Express bootstrapper (`scripts/provision_express.sh` passing all 8 flags at create time), teardown (`scripts/destroy_express.sh`), Terraform wrappers, `scrypt` password CLI (`scripts/hash_password.py`), and `Makefile` operational targets. |
| `infra/terraform/` | Dedicated VPC (`novacart-express-vpc`), Pure Private Service Connect (PSC) endpoint, private GCS (`UBLA` + `PAP=enforced`), least-privilege GSAs, Secret Manager, and dual-mode (`iap` / `app_login`) Cloud Run services. |
| `db/` | PostgreSQL 18 DDL (`01_extensions.sql`–`04_iceberg_tables.sql`), dynamic grants (`05_grants.sql`), Intent Router seed (`06_intent_router_seed.sql`), and 13 reference SQL queries (`db/queries/`). |
| `data_pipeline/` | Offline 10,000-SKU ABO + curated hero catalog builder, unified `gemini-embedding-2` (768-d) embedding generator (`~$1.20 USD` one-time), `COPY BINARY` AlloyDB loader, and 250k orders / 50k reviews Apache Iceberg v2 generator. |
| `src/backend/` | Strictly private FastAPI microservice (Aho-Corasick Intent Router, `prepare_threshold = None` connection hygiene, pluggable cache, AI Functions & Iceberg HTAP endpoints, `< 200 ms` `429` circuit breaker, and X-Ray telemetry). |
| `src/frontend/` | Protected Next.js English USD (`$`) storefront (`Storefront & Combo Search`, `Lakehouse Radar`, `AI Catalog Studio`, `Architect X-Ray`), dynamic OIDC proxy, cached `/api/images/[...key]` GCS image proxy, and visual CIR upload. |
| `tests/` | **`86/86`** offline unit tests (`63` pytest + `23` Vitest), **`18/18`** live UC-01–UC-12 E2E smoke verifier, and **`10/10`** negative security & public-only posture audit. |

---

## Delivery Phase Status

| Phase | Scope | Status |
| --- | --- | --- |
| **Phase 0** | Standalone repo scaffold (`.gitignore`, `README.md`), Architecture Blueprint, UC-01–UC-12 Spec, and initial Friction Log | **Complete** |
| **Phase 1** | AlloyDB Express REST Provisioning (`scripts/provision_express.sh` with all 8 create-time flags) + Terraform VPC/PSC/GCS/IAM/Cloud Run Infrastructure (`infra/terraform/`) | **Complete** |
| **Phase 2** | AlloyDB PG18 Schema, ScaNN `SQ8` (Multimodal + Visual, `num_leaves = 100`) / BM25 / `pg_trgm` Indexes, Direct Iceberg Tables (`db/`) + 10k-SKU (`194.4 MB`, `Recall@50 = 100.0%`, `NDCG@10 = 0.9733`) & 300k-Row Iceberg Pipeline (`data_pipeline/`) | **Complete** |
| **Phase 3** | Private FastAPI Backend, Smart-Batched AI Functions, Iceberg HTAP & X-Ray APIs (`src/backend/`) | **Complete** |
| **Phase 4** | Next.js Storefront (`Storefront & Combo Search`, `Lakehouse Radar`, `AI Catalog Studio`, `Architect X-Ray`), Multimodal CIR & Dual-Mode Auth (`src/frontend/`) | **Complete** |
| **Phase 5** | Live Verification Across All 4 Hackathon Pillars (**`18/18`** live E2E PASS, **`86/86`** unit tests PASS: `63` pytest + `23` Vitest, **`10/10`** security & public-only audit PASS) (`tests/`) | **Complete** |
| **Phase 6** | Final 12-Finding Category 5 Friction Log (`docs/novacart_alloydb_express_friction_log.md`), Public Operator & 4-Min Demo Runbook (`docs/novacart_alloydb_express_runbook.md`), Architecture Diagram, and Public-Hygiene Audit | **Complete** |

---

## Quickstart

### Prerequisites

1. Authenticate with Google Cloud (`gcloud auth login` and `gcloud auth application-default login`) and configure your target project and Express-supported region (e.g., `us-west1` or `asia-east1`):
   ```bash
   export GCP_PROJECT_ID="<YOUR_GCP_PROJECT_ID>"
   export GCP_REGION="us-west1"
   export GCS_BUCKET="<YOUR_BUCKET_NAME>"
   export ADMIN_IAM_USER="<YOUR_ADMIN_EMAIL>"
   ```
2. Copy `infra/terraform/terraform.tfvars.example` to `infra/terraform/terraform.tfvars` (git-ignored) and configure `project_id`, `region`, `frontend_auth_mode` (`"iap"` default or `"app_login"`), and authorized IAP members (`domain:<YOUR_ORG_DOMAIN>`).

### End-to-End Workflow

```bash
# 1. Provision AlloyDB Express PG18 cluster & 1-vCPU ZONAL primary with all 8 flags at create time
#    (works around FL-01 CLI gap, FL-02 TF gap, FL-03 4.5m lockout, and FL-05 post-create PATCH bug)
make provision-express

# 2. Copy returned PSC/DNS/SA outputs into infra/terraform/terraform.tfvars and apply Terraform
make tf-apply

# 3. Initialize PG18 schema, load 10,000 SKUs (194.4 MB) + 300k GCS Iceberg rows (0 B DB disk)
#    (See docs/novacart_alloydb_express_runbook.md Stage 3 & db/README.md for exact sequence)

# 4. Run offline unit tests (86/86 PASS: 63 FastAPI pytest + 23 Next.js Vitest)
make test

# 5. Run live E2E verification (18/18 PASS) & security / public-only audit (10/10 PASS)
make smoke-live
make security-audit

# 6. Optional full teardown (idle compute is already $0.00/hr after 15 min auto-pause)
make tf-destroy
make destroy-express
```

For the full deployment guide, 5-minute pre-demo checklist, and 4-minute live demo script, see **[docs/novacart_alloydb_express_runbook.md](./docs/novacart_alloydb_express_runbook.md)**.

---

## Security & Public-Repository Hygiene

- Zero hardcoded project IDs, project numbers, personal emails, corporate domains, internal bug links, or plaintext secrets anywhere in version control.
- AlloyDB Express uses **IAM Database Authentication** (`alloydbiamuser`) over **Pure PSC**; Private GCS enforces **Uniform Bucket-Level Access (UBLA)** and **`public_access_prevention = "enforced"`**.
- Frontend supports **Cloud Run Built-in IAP** (default, zero `allUsers`) or optional Secret Manager-backed **`app_login`**, forwarding all API traffic to a strictly private backend over server-side OIDC.
