# NovaCart — Public Operator & Presenter Runbook

> **Audience:** Cloud Architects, Hackathon Judges, and Demo Operators
> **Stack:** AlloyDB Express (`POSTGRES_18`, 1 vCPU / 4 GB RAM, `us-west1`, `$0/hr` idle) + Pure PSC + Private GCS Apache Iceberg v2 + Vertex AI Unified Multimodal Embeddings (`gemini-embedding-2`, 768-d) + Cloud Run (Next.js Storefront & Private FastAPI Backend)
> **Currency & Locale:** Strictly English & USD (`$`)

---

## 1. Verified Performance & Economics Snapshot

| Dimension | Measured Value | Significance |
| --- | --- | --- |
| **Local AlloyDB Express Disk** | **`194.4 MB`** | **`9.5%`** of the **2 GB/month Free Tier** (**`0.95%`** of 20 GB Express cap) post-`VACUUM FULL` for 10,000 SKUs + ScaNN `SQ8` (Multimodal + Visual, `num_leaves = 100`) + BM25 + built-in `pg_trgm`. |
| **Direct Iceberg Disk & Speed** | **`0 B` local disk** (`83 ms` / `1.64 s`) | 50,000 reviews + 250,000 historical orders streamed straight from GCS Parquet via `USING iceberg`. |
| **Hybrid Vector + Lexical Search** | **`Recall@50 = 100.0%`** (`5.14 ms` ANN vs `58.31 ms` exact = **`11.3x`**) · **`NDCG@10 = 0.9733`** | ScaNN `SQ8` (Multimodal + Visual, `num_leaves = 100`) inline filtering + English BM25 (**`31.9 ms`**) + GA `pg_trgm` (**`15.96 ms`**). |
| **In-SQL AI Functions (Warm)** | **`319 ms`** `ai.rank()` · **`681–997 ms`** `ai.classify`/`extract`/`generate` | All 7 AlloyDB AI Functions (`ai.if` Smart Batching, `ai.rank`, `ai.classify`, `ai.extract`, `ai.analyze_sentiment`, `ai.agg_summarize`, `ai.generate`) + `ai.forecast` probe. |
| **Automated Verification Gates** | **`18/18`** E2E · **`10/10`** Security · **`86/86`** Unit Tests | `63` pytest + `23` Vitest offline tests, `18/18` live UC-01–UC-12 smoke checks, and `10/10` security & public-only checks PASS. |
| **Idle Compute Cost** | **`$0.00/hr`** | AlloyDB Express auto-pauses after 15 min idle (`< 2 s` resume); Cloud Run scales to 0; zero always-on Valkey. |

---

## 2. Step-by-Step Reproducible Deployment

### Prerequisites

1. Required local CLI tools: `gcloud`, `terraform` (`>= 1.6`), `curl`, `jq`, `python3`, `psql`, `node`/`npm`.
2. Authenticate user credentials and Application Default Credentials (ADC), then export parameterized targets (zero hardcoded values):
   ```bash
   gcloud auth login
   gcloud auth application-default login

   export GCP_PROJECT_ID="<YOUR_GCP_PROJECT_ID>"
   export GCP_REGION="us-west1"
   export GCS_BUCKET="<YOUR_BUCKET_NAME>"
   export CLUSTER_ID="novacart-express-cluster"
   export INSTANCE_ID="novacart-express-primary"
   export DB_NAME="novacart_search"
   export ADMIN_IAM_USER="<YOUR_ADMIN_EMAIL>"
   ```

### Stage 1 — Provision AlloyDB Express PG18 (`v1beta` REST with Create-Time Flags)

> **CRITICAL (Friction Log FL-03 & FL-05):** Always pass all **8 `databaseFlags`** during the initial `CreateInstance` call via `make provision-express` (PostgreSQL built-in `pg_trgm` requires zero custom AlloyDB flag). Never run post-create `PATCH UpdateInstance` on Express preview instances, as doing so hits a ~4.5-minute hidden lockout and breaks `google_ml_integration` Vertex AI calls.

```bash
# 1. Create Express cluster + 1-vCPU ZONAL primary with all 8 flags at create time (~45s READY)
#    and register IAM DB users (sa-novacart-backend, sa-novacart-pipeline, ADMIN_IAM_USER)
make provision-express \
  GCP_PROJECT_ID="$GCP_PROJECT_ID" \
  GCP_REGION="$GCP_REGION" \
  ADMIN_IAM_USER="$ADMIN_IAM_USER"
```

Capture these four values from the clean JSON summary printed to `stdout`:
- `psc_service_attachment_link`
- `psc_dns_name` (trailing dot automatically stripped)
- `public_dns_name` (trailing dot automatically stripped)
- `cluster_service_account_email` (Express cluster SA required for GCS Iceberg `roles/storage.objectViewer`; see FL-04)

### Stage 2 — Apply Surrounding GCP Infrastructure via Terraform

1. Copy the template variable file and populate your project-specific values:
   ```bash
   cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
   ```
2. Edit `infra/terraform/terraform.tfvars` (git-ignored) with:
   - `project_id = "<YOUR_GCP_PROJECT_ID>"`
   - `region = "us-west1"`
   - `alloydb_instance_uri`, `alloydb_psc_service_attachment`, `alloydb_psc_dns_name`, `alloydb_public_dns_name`, and `alloydb_cluster_service_account_email` from Stage 1
   - `frontend_auth_mode = "iap"` (default, zero `allUsers`, compatible with Domain Restricted Sharing) and `iap_authorized_members = ["domain:<YOUR_ORG_DOMAIN>", "user:<YOUR_ADMIN_EMAIL>"]`
3. Apply Terraform (uses the shared-project VPC safety wrapper in `scripts/tf_apply.sh`):
   ```bash
   make tf-apply GCP_PROJECT_ID="$GCP_PROJECT_ID" GCP_REGION="$GCP_REGION"
   ```

#### Optional: Standalone Username/Password Frontend Auth (`app_login`)
On projects that permit public frontend ingress (while keeping FastAPI Backend, Private GCS, and AlloyDB Express 100% private):
```bash
# 1. Set frontend_auth_mode = "app_login" in infra/terraform/terraform.tfvars and apply
make tf-apply FRONTEND_AUTH_MODE=app_login

# 2. Generate scrypt-hashed demo credentials and store in Secret Manager (never in Git/TF state)
python3 scripts/hash_password.py --user demo-judge \
  | gcloud secrets versions add novacart-express-app-auth-users \
      --project="$GCP_PROJECT_ID" --data-file=-

# 3. Pin the new secret version with zero Terraform drift
make tf-apply FRONTEND_AUTH_MODE=app_login APP_AUTH_USERS_SECRET_VERSION=2
```

### Stage 3 — Load 10,000 SKUs, Build Indexes & Register 300,000 Iceberg Rows

Connect to `novacart_search` as `alloydbsuperuser` (via AlloyDB Auth Proxy over Public DNS or Private Cloud Run Pipeline Job) and follow the exact post-load ScaNN ordering documented in [db/README.md](../db/README.md):

```bash
# 1. Enable extensions & database-level AI GUCs, then create the 3-table isolated schema
psql -v ON_ERROR_STOP=1 -f db/ddl/01_extensions.sql
psql -v ON_ERROR_STOP=1 -f db/ddl/02_schema.sql

# 2. Run offline curation, unified gemini-embedding-2 (768-d) embeddings (~$1.20 USD one-time, or reuse cached staging/v1/ for $0!),
#    COPY BINARY 10,000-SKU load, and 250k orders + 50k reviews Apache Iceberg v2 export
python3 data_pipeline/curate_catalog_10k.py
python3 data_pipeline/embed_catalog_10k.py
python3 data_pipeline/load_alloydb.py
python3 data_pipeline/generate_iceberg_tables.py --gcs-bucket "$GCS_BUCKET"

# 3. Seed Intent Router policies & build ScaNN SQ8 (Multimodal + Visual, num_leaves=100), BM25 & pg_trgm indexes
#    (Run AFTER COPY BINARY so ScaNN Voronoi centroids train on all 10,000 vectors!)
psql -v ON_ERROR_STOP=1 -f db/seed/06_intent_router_seed.sql
psql -v ON_ERROR_STOP=1 -f db/ddl/03_indexes.sql

# 4. Register GCS Apache Iceberg v2 tables (0 B local disk; streaming-first on 1 vCPU — see FL-08)
psql -v ON_ERROR_STOP=1 \
  -c "SET app.iceberg_warehouse_uri = 'gs://${GCS_BUCKET}/iceberg/warehouse';" \
  -f db/ddl/04_iceberg_tables.sql

# 5. Apply dynamic least-privilege IAM grants to sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam
psql -v ON_ERROR_STOP=1 \
  -c "SET app.backend_iam_user = 'sa-novacart-backend@${GCP_PROJECT_ID}.iam';" \
  -f db/grants/05_grants.sql

# 6. Verify 194.4 MB post-VACUUM FULL footprint, 0 B Iceberg disk, STORAGE EXTERNAL & HOT setup
psql -f db/queries/express_telemetry.sql
```

### Stage 4 — Build & Deploy Container Images

```bash
# Build and push pinned backend & frontend images via Cloud Build to Artifact Registry
gcloud builds submit --project="$GCP_PROJECT_ID" --region="$GCP_REGION" \
  --config=src/backend/cloudbuild.yaml src/backend/
gcloud builds submit --project="$GCP_PROJECT_ID" --region="$GCP_REGION" \
  --config=src/frontend/cloudbuild.yaml src/frontend/

# Pin deployed image tags in Terraform (zero drift)
make tf-apply BACKEND_TAG=v1 FRONTEND_TAG=v1
```

### Stage 5 — Run Unit Tests, Live Smoke Suite & Security Audit

```bash
# 1. Offline FastAPI (63 pytest) + Next.js (23 Vitest) unit tests (86/86 PASS)
make test

# 2. Live E2E API verification across Health + UC-01..UC-12 (18/18 PASS; auto-resets flash sale & chaos mode)
make smoke-live GCP_PROJECT_ID="$GCP_PROJECT_ID" GCP_REGION="$GCP_REGION"

# 3. Negative security posture & public-only / Terraform zero-drift audit (10/10 PASS)
make security-audit GCP_PROJECT_ID="$GCP_PROJECT_ID" GCP_REGION="$GCP_REGION"
```

---

## 3. Five-Minute Pre-Demo Readiness Checklist

Run this quick checklist 5 minutes before a live judge presentation or screen recording:

- [ ] **Auth & Browser Ready:** Open the Cloud Run Frontend URL (`terraform output -raw frontend_url`), sign in cleanly via IAP (or `app_login`), and confirm the header displays `AlloyDB Express · PG18 · 10,000 SKUs · $0/hr Idle` with studio product thumbnails loading cleanly via `/api/images/[...key]`.
- [ ] **Warm Up AI Functions Session (Mitigates FL-06):** Run one `Ultimate Best Combo` or `Smart Batching Benchmark` query **before** hitting Record. Remember that the first Vertex AI / Discovery Engine call on a brand-new Express DB session pays a ~21–22s cold init penalty (FL-06), whereas warmed calls complete in `319–997 ms`.
- [ ] **Reset Demo Fault-Injection State:** Confirm Flash Sale burst and HTTP `429` Chaos Mode are clean:
  ```bash
  # Optional API reset check via ADC OIDC token
  curl -sf -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
    "${BACKEND_URL}/api/v1/demo/chaos"
  ```
- [ ] **Verify Iceberg GCS Access:** Click **Lakehouse Radar** once to confirm the 250,000-order GCS Iceberg query streams cleanly (`~1.64 s`, `0 B` local disk) and zero `403` errors occur (FL-04).
- [ ] **Zoom & Layout:** Set browser zoom to `90%`–`100%` at `1920x1080` so both the Storefront grid and the slide-over **Architect X-Ray** drawer remain readable side by side.

---

## 4. Four-Minute English Live Demo & Video Presenter Script

Use this beat-by-beat 4-minute script to hit every Hackathon judging criterion (**AI Search**, **AI Functions + Smart Batching**, **Direct Iceberg Access**, **Best Combo**, and **Best Friction Log**) without rushing.

### `[0:00 – 0:35]` Hook: Scale-to-Zero AI-Native Commerce on AlloyDB Express
- **Action:** Land on **Storefront & Combo Search**. Hover over the top badge (`AlloyDB Express · PG18 · 10,000 SKUs · $0/hr Idle`), then click **Architect X-Ray** -> **Express Telemetry** tab.
- **Narration:**
  > *"Welcome to **NovaCart** — a 10,000-SKU English e-commerce platform running completely on **AlloyDB Express PostgreSQL 18** with true **`$0/hr` idle compute**. Look at the live telemetry in Architect X-Ray: all 10,000 products, **ScaNN `SQ8` (Multimodal + Visual)** powered by one unified `gemini-embedding-2` model, `pg_textsearch` BM25, and built-in `pg_trgm` fit in just **`194.4 MB`** — **`9.5%`** of AlloyDB Express's 2 GB Free Tier and **`0.95%`** of its 20 GB cap — with zero always-on cache cluster and automatic 15-minute scale-to-zero."*

### `[0:35 – 1:25]` Pillar 1: Hybrid & Multimodal AI Search
- **Action:**
  1. Click **`Dyson V15 (Exact / Skip ai.rank)`** in the 4-Pillar Quick Demos bar. Point to X-Ray showing `< 1 ms` Aho-Corasick Intent Router **Selective Gating** skipping `ai.rank()` and GA `pg_trgm` fuzzy matching in **`15.96 ms`**.
  2. Click **`Quiet Dehumidifier (Pain-Point + BM25)`** (or **`Nike Running Shoes`** for ScaNN Inline Filter). Point to X-Ray `EXPLAIN ANALYZE`: ScaNN `SQ8` ANN in **`5.14 ms`** vs. **`58.31 ms`** exact (**`11.3x`** speedup) at **`Recall@50 = 100.0%`**, **`NDCG@10 = 0.9733`**, and English BM25 in **`31.9 ms`**.
  3. Click **`Visual CIR: Sneaker → Red <$100`**. Highlight **Unified Multimodal Embeddings (`gemini-embedding-2`, 768-d)** handling text search, visual upload, Composed Image Retrieval, and `< 2 ms` `category_centroids` in a single shared vector space (`~82 ms` proximity from `us-west1` to Vertex AI `global`, cutting 10k embedding prep to `~$1.20 USD`).
- **Narration:**
  > *"For exact model lookups like 'Dyson V15', our database-driven Intent Router skips reranking automatically with built-in `pg_trgm` running in **`15.96 ms`**. For natural-language pain points or filtered footwear queries, AlloyDB Express executes ScaNN inline filtering in **`5.14 ms`** — **`11.3x` faster than exact scan at `100.0% Recall@50` and `0.9733 NDCG@10`** — fused with English BM25 in **`31.9 ms`**. And because a single **`gemini-embedding-2`** model powers both text and images in one shared 768-d vector space, shoppers can upload a sneaker photo plus 'red under $100' for instant Composed Image Retrieval."*

### `[1:25 – 2:15]` Pillar 2: In-SQL AI Functions & Smart Batching
- **Action:**
  1. Click **`Smart Batching Benchmark (ai.if ON vs OFF)`** on the warm session. Show X-Ray comparing `google_ml_integration.enable_ai_function_acceleration = on` vs. `off` over the same candidate set.
  2. Switch briefly to the **`AI Catalog Studio`** tab and trigger enrichment on a vendor description to show live in-SQL **`ai.classify()`**, **`ai.extract()`**, and **`ai.generate()`** (`681–997 ms` warm), while noting **`ai.rank()`** (`319 ms` warm) protected by a `< 200 ms` `429` Circuit Breaker.
- **Narration:**
  > *"Next, instead of N+1 Python LLM loops, NovaCart runs **7 AlloyDB AI Functions directly inside SQL**. Toggling **Smart Batching** on `ai.if()` lets AlloyDB batch semantic predicates across candidates instead of row-by-row calls. In **AI Catalog Studio**, a single SQL query classifies occasions, extracts structured JSON specs, and generates shopper copy in under a second."*

### `[2:15 – 2:55]` Pillar 3: Direct Iceberg Access (Zero-ETL Lakehouse)
- **Action:**
  1. Click **`Open Lakehouse Radar`**. Point out the live **250,000 historical USD orders** queried directly from private GCS Apache Iceberg v2 Parquet via `USING iceberg` joined with operational stock, plus the **`ai.forecast()`** probe & seasonal fallback.
  2. Click any hero product card to open **Product Detail** -> **Review Pulse**, streaming **50,000 GCS Iceberg reviews** (`83 ms`) directly into **`ai.analyze_sentiment()`** and **`ai.agg_summarize()`**.
- **Narration:**
  > *"Here is how we protect Express's 20 GB storage cap: our **250,000 historical orders** and **50,000 customer reviews** live in private GCS as Apache Iceberg v2 tables — occupying **`0 bytes`** of AlloyDB local disk. AlloyDB Express streams 50k reviews in **`83 ms`** and 250k orders in **`1.64 seconds`**, feeding directly into `ai.analyze_sentiment()` and `ai.agg_summarize()` with zero ETL."*

### `[2:55 – 3:45]` Pillar 4: Ultimate Best Combo (`1 SQL · 4 Pillars`) & Flash-Sale HOT Isolation
- **Action:**
  1. Click the highlighted **`Ultimate Best Combo (1 SQL · 4 Pillars)`** button.
  2. Open **Architect X-Ray** -> **SQL & Plan** tab and scroll slowly over the single composite PostgreSQL 18 CTE query uniting:
     - CTE 1: ScaNN `SQ8` inline filter + BM25 RRF (`AI Search`)
     - CTE 2: Real-time `product_live_signals` stock & flash-sale join (`OLTP`, ~100% HOT-update isolated with `0` vector writes)
     - CTE 3: Direct Iceberg 30-day sales velocity & verified reviews (`0 B` DB disk)
     - CTE 4–5: Smart-Batched `ai.if()` + `ai.rank()` + `ai.agg_summarize()` (`AI Functions`)
- **Narration:**
  > *"Now let's combine everything into our **Ultimate Best Combo**: one click executes **a single PostgreSQL 18 SQL statement** that retrieves hybrid vector+BM25 candidates, joins real-time flash-sale inventory, streams 30-day sales and reviews straight from GCS Iceberg, verifies natural-language constraints with Smart-Batched `ai.if()`, reranks with `ai.rank()`, and synthesizes a live buyer consensus with `ai.agg_summarize()`."*

### `[3:45 – 4:00]` Wrap-Up: `$0/hr` Idle & Category 5 Friction Log
- **Action:** Show the **Express Telemetry** storage/pause summary card.
- **Narration:**
  > *"When our demo finishes, AlloyDB Express and Cloud Run pause to **`$0/hr` idle** after 15 minutes and wake in under 2 seconds. We also documented **12 reproducible AlloyDB Express Preview findings** — complete with workarounds and Top 3 Pre-GA fixes — in our Category 5 Friction Log. Thanks for watching NovaCart!"*

---

## 5. Troubleshooting Quick Reference

| Symptom | Root Cause (Friction Log ID) | Immediate Fix |
| --- | --- | --- |
| `gcloud beta alloydb ... --enable-express` fails with unrecognized flag | Cloud SDK `588.0.0` omits Express CLI flags (**FL-01**) | Use `make provision-express` (`v1beta` REST). |
| `PATCH UpdateInstance` returns `HTTP 400 background setup in progress` | Hidden ~4.5m setup window after `state=READY` (**FL-03**) | Recreate cleanly via `make provision-express` so all 8 flags are set at create time. |
| `ai.if()` / `ai.rank()` hangs ~138.4s -> `retry budget exhausted` | Post-create `PATCH` broke AI egress (**FL-05**) | Destroy & recreate via `make destroy-express && make provision-express` (never run post-create `PATCH`). |
| First `ai.if()` / `ai.rank()` takes ~21–22s, inverting A/B test | Cold session init penalty (**FL-06**) | Run 1 warm-up call before recording Smart Batching benchmarks. |
| Warm `ai.if()` Smart Batching ON (`~20.6 s`) slower than OFF (`~6.9 s`) on `N = 12` rows | Fixed ~20s Smart Batching coordinator overhead on small Express batches (**FL-12**) | Keep `enable_ai_function_acceleration = off` for small interactive batches (`N <= 25`); inspect live via X-Ray A/B benchmark. |
| `SELECT` on Iceberg fails with `403 storage.objects.list` | External warm-pool cluster SA lacks bucket IAM / blocked by DRS (**FL-04**) | Grant `roles/storage.objectViewer` to `cluster_service_account_email` (with DRS policy allowance if applicable). |
| `SELECT` on Iceberg fails with `nullable in Postgres, required in Iceberg` | Schema nullability mismatch or missing `version-hint.text` (**FL-07**) | Re-run `data_pipeline/generate_iceberg_tables.py` and `db/ddl/04_iceberg_tables.sql`. |
| 1-vCPU Express stalls after `google_columnar_engine_add()` | Eager preload saturates 1-vCPU instance (**FL-08**) | Leave `app.iceberg_preload_columnar` unset (stream directly on 1 vCPU). |

---

## 6. Idle Cost Control & Clean Teardown

### Option A — Keep Deployed at `$0.00/hr` Idle (Recommended for Judging Window)
No action is required after your demo:
- Backend `/healthz` never touches PostgreSQL (`min_size = 0` pool), allowing AlloyDB Express to reach 0 active connections and auto-pause to **`$0.00/hr`** after **15 minutes**.
- Cloud Run services scale to 0 (`$0.00/hr`).
- GCS storage (~650 MB images + ~45 MB Iceberg Parquet + `staging/v1/`) costs **`~$0.02/month`**.

### Option B — Full Ephemeral Teardown (Shared-Project Safe)
Destroys **only** NovaCart resources without affecting pre-existing VPCs or workloads:

```bash
# 1. Destroy Terraform-managed VPC, PSC endpoint, Cloud Run, IAM & Secret Manager
make tf-destroy GCP_PROJECT_ID="$GCP_PROJECT_ID" GCP_REGION="$GCP_REGION"

# 2. Delete AlloyDB Express cluster & primary instance via v1beta REST (force=true)
make destroy-express GCP_PROJECT_ID="$GCP_PROJECT_ID" GCP_REGION="$GCP_REGION"
```
*(Tip: Retaining the GCS `staging/v1/` Parquet cache allows recreating the entire 10,000-SKU database later with **`$0.00`** Vertex AI re-embedding cost.)*
