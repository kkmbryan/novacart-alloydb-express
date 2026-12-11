# NovaCart — AlloyDB Express Preview Friction Log

> **Hackathon Category:** **Category 5 — Best Friction Log**
> **Engine & Region Tested:** AlloyDB Express (`POSTGRES_18`, `1 vCPU / 4 GB RAM` `ZONAL` primary, Pure PSC + Public DNS, `us-west1`)
> **Scope:** **12 empirically verified, reproducible findings** encountered while designing, provisioning, loading 10,000 SKUs + 300,000 Apache Iceberg v2 rows, and running all 7 in-SQL AI Functions + Direct Iceberg Access end-to-end on AlloyDB Express Preview.

---

## 1. Executive Summary — Top 3 Pre-GA Fixes

Before taking AlloyDB Express from Preview to General Availability, fixing these three high-leverage issues would eliminate the sharpest enterprise and developer blockers we hit building NovaCart:

1. **Preserve `google_ml_integration` across `PATCH UpdateInstance` & Honor SQL Timeouts (FL-05 — Critical):**
   - Applying any post-create `PATCH UpdateInstance` (such as setting `databaseFlags` or scaling to `2 vCPU`) breaks subsequent in-SQL Vertex AI / Discovery Engine calls on that Express instance. Compounding this, `google_ml.remote_model_call()` ignores **both** `SET LOCAL statement_timeout` **and** `SET LOCAL google_ml_integration.request_timeout_in_seconds`, stalling connections for **~138.4 seconds** across 15 retries before returning an opaque `"retry budget exhausted (15 attempts)"` error.
   - **Pre-GA Fix:** Preserve control-plane AI service wiring across `UpdateInstance` patches, respect PostgreSQL cancellation/timeout GUCs inside `remote_model_call()`, and surface the underlying HTTP/IAM error code on failure.

2. **Bind Express Cluster Service Accounts Inside the Customer's Tenant Boundary for Direct Iceberg (FL-04 — Critical):**
   - AlloyDB Express assigns a per-cluster service account owned by an external Google-managed warm-pool project (`c-<EXTERNAL_POOL_PROJECT_NUMBER>-<hash>@gcp-sa-alloydb.iam.gserviceaccount.com`) rather than `<YOUR_PROJECT_NUMBER>`, and `USING iceberg` authenticates GCS reads as that external pool identity. Enterprise organizations enforcing Domain Restricted Sharing (`constraints/iam.managed.allowedPolicyMembers`) reject binding `roles/storage.objectViewer` (`HTTP 400/412 CUSTOM_ORG_POLICY_VIOLATION`), causing `SELECT` on Iceberg tables to fail with `403 storage.objects.list` even after `CREATE TABLE` succeeds.
   - **Pre-GA Fix:** Issue Express cluster identities within the customer project's organization boundary, or authenticate Direct Iceberg GCS reads using the customer project's standard AlloyDB Service Agent (`service-<YOUR_PROJECT_NUMBER>@gcp-sa-alloydb.iam.gserviceaccount.com`).

3. **Ship Day-1 `gcloud beta` + Terraform Parity & Accurate Readiness States (FL-01, FL-02, FL-03 — High):**
   - Current `gcloud beta` (`SDK 588.0.0`) lacks `--enable-express` and `--enable-public-dns`, Terraform `google`/`google-beta` (`v8.12.0`) lacks `express_config` and `public_dns_enabled`, and a hidden ~4.5-minute background setup window rejects `PATCH UpdateInstance` (`HTTP 400 FAILED_PRECONDITION`) even after `state == READY` and `reconciling == false` (while leaking internal server stack frames in `google.rpc.DebugInfo`).
   - **Pre-GA Fix:** Ship CLI and Terraform schema parity together, reflect post-create setup in `reconciling = true` until mutations are accepted, and sanitize `DebugInfo` error payloads.

---

## 2. Quick-Reference Severity Scorecard

| Severity | Count | Findings |
| --- | :---: | --- |
| **Critical** | **2** | FL-04 (Direct Iceberg & DRS Org Policy IAM), FL-05 (Post-Create `PATCH` Breaks AI Functions + 138.4s Timeout Bug) |
| **High** | **6** | FL-01 (`gcloud beta` CLI Flags), FL-02 (Terraform Schema), FL-03 (Hidden 4.5m Lockout & DebugInfo Leak), FL-06 (21–22s AI Cold Start), FL-07 (Iceberg Nullability & `version-hint.text`), FL-12 (Smart Batching ~20s Overhead on Small Batches) |
| **Medium** | **2** | FL-08 (Columnar Preload Stall on 1 vCPU), FL-09 (`ai.forecast()` Missing Default Model) |
| **Low** | **2** | FL-10 (`v1beta` REST Ergonomics & Flag Pagination Cap), FL-11 (`alloydbsuperuser` Ownership & `information_schema` Iceberg Omission) |
| **Total** | **12** | **100% reproduced live on AlloyDB Express PG18 (`us-west1`) with verified workarounds shipped in NovaCart** |

### Master Index

| ID | Severity | Category | Component | One-Line Summary | Verified Workaround |
| --- | :---: | --- | --- | --- | --- |
| **FL-01** | High | CLI | `gcloud beta alloydb` (`SDK 588.0.0`) | Missing `--enable-express` and `--enable-public-dns` flags despite preview guides referencing them. | `v1beta` REST API (`scripts/provision_express.sh`) |
| **FL-02** | High | IaC | Terraform `google` / `google-beta` (`v8.12.0`) | `google_alloydb_cluster` / `instance` lack `express_config` and `public_dns_enabled`. | 2-stage bootstrap (`scripts/provision_express.sh` + Terraform) |
| **FL-03** | High | Provisioning | AlloyDB `v1beta` Control Plane | Hidden ~4.5m background setup blocks `PATCH` after `state=READY` & leaks internal debug stack traces. | Pass all 8 `databaseFlags` inside initial `CreateInstance` (~45s READY) |
| **FL-04** | **Critical** | Direct Iceberg & IAM | Express Pool SA + Enterprise DRS Policy | `USING iceberg` uses external pool SA rejected by `allowedPolicyMembers` org policy (`403 storage.objects.list`). | Grant on non-DRS project / DRS org-policy exception; document tenant-SA fix |
| **FL-05** | **Critical** | AI Functions | `PATCH UpdateInstance` + `google_ml_integration` | Post-create `PATCH` breaks Vertex AI calls; `remote_model_call()` ignores SQL timeouts (~138.4s hang). | Set all 8 `databaseFlags` at `CreateInstance`; disable post-create `PATCH` by default |
| **FL-06** | High | AI Functions | `ai.if()` / `ai.rank()` Session Init | ~21–22s cold init on first session call vs. 319–997 ms warm, inverting naive Smart Batching A/B tests. | Session warm-up probe before benchmarking; surface cold vs. warm in X-Ray |
| **FL-07** | High | Direct Iceberg | Iceberg Reader & Metadata | Strict `NOT NULL` parity error on read (not DDL) + mandatory `metadata/version-hint.text`. | Match `NOT NULL` in `04_iceberg_tables.sql` & emit `version-hint.text` in pipeline |
| **FL-08** | Medium | Columnar Engine | `google_columnar_engine_add()` (1 vCPU) | Eager preloading of 100k–250k Iceberg rows risks stalling a 1-vCPU / 400 MB Express instance. | Stream GCS Iceberg directly (`83 ms` / `1.64 s`); make preload opt-in for `>= 2 vCPU` |
| **FL-09** | Medium | AI Functions | `ai.forecast()` | Flag defaults `on` and proc exists, but fails with `model_id: <NULL>` and zero pre-registered models. | Log native probe telemetry + deterministic in-SQL seasonal moving-average fallback |
| **FL-10** | Low | API Ergonomics | `v1beta` REST & Flag Discovery | Field naming asymmetry, trailing `.` on DNS names, `STANDARD` sub type, 305/442 flag page cap. | Strip trailing `.` in scripts; paginate `supportedDatabaseFlags` via `nextPageToken` |
| **FL-11** | Low | PG Metadata / Roles | `alloydbsuperuser` & `information_schema` | Cross-user DDL ownership conflicts + `role_table_grants` omits `USING iceberg` tables. | Explicit `SET ROLE alloydbsuperuser` and `has_table_privilege()` privilege checks |
| **FL-12** | High | AI Functions | Smart Batching (`enable_ai_function_acceleration`) | Warm `ai.if()` on `N = 12` rows takes `20.60–20.68 s` ON vs. `6.70–7.15 s` OFF (`0.32x–0.35x` speedup, ~20s fixed overhead). | Live X-Ray A/B toggle; default to OFF or bypass acceleration on small interactive batches (`N <= 25`) |

---

## 3. Detailed Verified Findings

### FL-01: `gcloud beta alloydb` CLI Lacks `--enable-express` and `--enable-public-dns`

- **Severity / Category:** High — CLI
- **Component:** `gcloud beta alloydb clusters create`, `gcloud beta alloydb instances create` (`Google Cloud SDK 588.0.0`, `beta 2026.10.02`)

#### Reproduction Steps
```bash
gcloud --version | head -n 2
gcloud beta alloydb clusters create --help | grep -iE 'express|public-dns'
gcloud beta alloydb instances create --help | grep -iE 'express|public-dns'

gcloud beta alloydb clusters create novacart-express-cluster \
  --region=us-west1 \
  --project=<YOUR_GCP_PROJECT_ID> \
  --enable-express
```

#### Observed Behavior & Error
- Both `--help` inspections return zero flag definitions for `--enable-express` or `--enable-public-dns`.
- Invoking the documented preview CLI command fails immediately with an unrecognized argument error before contacting the AlloyDB API.

#### Impact
Developers following AlloyDB Express Preview guides or shell quickstarts hit an immediate Day-0 failure and must reverse-engineer raw `v1beta` REST payloads.

#### Verified Workaround in NovaCart
Implemented a 100% parameterized, idempotent `v1beta` REST provisioner (`scripts/provision_express.sh`) that sends `{"expressConfig": {"enabled": true}}` to `/v1beta/projects/<YOUR_GCP_PROJECT_ID>/locations/<REGION>/clusters` and creates the 1-vCPU `ZONAL` primary via REST (also compatible with AlloyDB remote MCP tools).

#### Suggested Pre-GA Fix
Release `--enable-express` (allowing passwordless IAM-only creation) and `--enable-public-dns` in `gcloud beta` concurrently with REST API preview launches, and document minimum SDK versions alongside copy-paste `curl` fallbacks.

---

### FL-02: Terraform `google` / `google-beta` (`v8.12.0`) Lacks Native AlloyDB Express Schema

- **Severity / Category:** High — IaC
- **Component:** Terraform providers `hashicorp/google` and `hashicorp/google-beta` (`v8.12.0`), resources `google_alloydb_cluster` & `google_alloydb_instance`

#### Reproduction Steps
```hcl
resource "google_alloydb_cluster" "novacart" {
  provider   = google-beta
  cluster_id = "novacart-express-cluster"
  location   = var.region
  project    = var.project_id
  express_config { enabled = true } # Rejected by schema
}

resource "google_alloydb_instance" "primary" {
  provider          = google-beta
  cluster           = google_alloydb_cluster.novacart.name
  instance_id       = "novacart-express-primary"
  instance_type     = "PRIMARY"
  availability_type = "ZONAL"
  machine_config { cpu_count = 1 }
  network_config { public_dns_enabled = true } # Rejected by schema
}
```

#### Observed Behavior & Error
- `terraform validate` / `terraform plan` rejects `express_config` and `public_dns_enabled` as unsupported block/argument names.
- Existing `google_alloydb_cluster` defaults assume VPC peering, `REGIONAL` availability, or `>= 2` vCPUs, all of which return `INVALID_ARGUMENT` against AlloyDB Express.

#### Impact
Terraform-standardized platform teams cannot declaratively provision AlloyDB Express alongside VPC, PSC, IAM, and Cloud Run in a single `terraform apply`.

#### Verified Workaround in NovaCart
Adopted a clean 2-stage workflow (`make provision-express` -> `make tf-apply`): `scripts/provision_express.sh` creates the Express cluster/instance via `v1beta` REST and outputs `psc_service_attachment_link`, `psc_dns_name`, `public_dns_name`, and `cluster_service_account_email`; Terraform (`infra/terraform/`) consumes those outputs to manage VPC, Pure PSC forwarding rule, Private GCS, Secret Manager, IAM, and Cloud Run with zero plan drift.

#### Suggested Pre-GA Fix
Add `express_config { enabled = true }` to `google_alloydb_cluster` and `network_config.public_dns_enabled` to `google_alloydb_instance` in `hashicorp/google-beta`, with plan-time validation against incompatible Standard Edition attributes (`REGIONAL`, `READ_POOL`, `enable_public_ip`, VPC peering, CMEK).

---

### FL-03: Hidden ~4.5-Minute Background Setup Window Blocks `PATCH` After `state == READY` & Leaks Debug Traces

- **Severity / Category:** High — Provisioning
- **Component:** AlloyDB Express `v1beta` Control Plane (`PATCH .../instances/<INSTANCE_ID>?updateMask=databaseFlags`)

#### Reproduction Steps
1. Create an AlloyDB Express cluster and 1-vCPU `ZONAL` primary instance via `POST .../instances`.
2. Poll `GET .../instances/<INSTANCE_ID>` until `state == "READY"` and `reconciling == false` (~45 seconds).
3. Immediately issue `PATCH .../instances/<INSTANCE_ID>?updateMask=databaseFlags`.

#### Observed Behavior & Error
- For approximately **4.5 minutes** after the instance reports `state == "READY"` and `reconciling == false`, every `PATCH UpdateInstance` request fails with:
  ```text
  HTTP 400 FAILED_PRECONDITION: background setup in progress
  ```
- Furthermore, the JSON error response's `details` array includes `google.rpc.DebugInfo` frames exposing internal server source file paths and server stack traces.

#### Impact
1. Automated provisioning scripts that legitimately trust `state == "READY"` and `reconciling == false` crash on subsequent configuration updates.
2. Exposing internal server stack traces in customer-facing `DebugInfo` payloads violates API hygiene standards.

#### Verified Workaround in NovaCart
Passed **all 8 required `databaseFlags`** directly inside the initial `CreateInstance` `POST` payload in `scripts/provision_express.sh`. The instance reaches `READY` with all 8 flags active in **~45 seconds** with zero post-create lockout. We also added a `compact_error_json()` helper to strip verbose `DebugInfo` payloads from operator logs.

#### Suggested Pre-GA Fix
1. Keep `reconciling = true` (or expose an explicit `setupInProgress` / `BOOTSTRAPPING` state) until the instance accepts `UpdateInstance` calls.
2. Strip internal server source paths and stack traces from external `google.rpc.DebugInfo` responses.

---

### FL-04: Express External Warm-Pool Service Account Breaks Direct Iceberg Under Enterprise Domain Restricted Sharing

- **Severity / Category:** **Critical** — Direct Iceberg & Enterprise IAM
- **Component:** AlloyDB Express Cluster Service Account (`serviceAccountEmail`) + Direct Iceberg GCS Reader (`USING iceberg`) + Org Policy `constraints/iam.managed.allowedPolicyMembers`

#### Reproduction Steps
1. Provision an AlloyDB Express cluster inside an enterprise GCP organization enforcing Domain Restricted Sharing (`constraints/iam.managed.allowedPolicyMembers`).
2. Inspect `cluster.serviceAccountEmail` returned by `GET /v1beta/.../clusters/<CLUSTER_ID>`.
3. Observe that instead of a customer-project service agent (`service-<YOUR_PROJECT_NUMBER>@gcp-sa-alloydb.iam.gserviceaccount.com`), Express assigns a per-cluster SA belonging to an external Google-managed warm-pool project:
   ```text
   c-<EXTERNAL_POOL_PROJECT_NUMBER>-<hash>@gcp-sa-alloydb.iam.gserviceaccount.com
   ```
4. Grant `roles/storage.objectViewer` on `<YOUR_BUCKET_NAME>` to the customer project's standard AlloyDB Service Agent, register `iceberg_order_history` via `CREATE TABLE ... USING iceberg`, and run `SELECT count(*) FROM iceberg_order_history;`.
5. Attempt to bind `roles/storage.objectViewer` directly to `c-<EXTERNAL_POOL_PROJECT_NUMBER>-<hash>@gcp-sa-alloydb.iam.gserviceaccount.com`.

#### Observed Behavior & Error
- `CREATE TABLE ... USING iceberg` **succeeds silently** (reporting `0 B` local storage), giving a false impression that bucket IAM is properly configured.
- Running any `SELECT` against the Iceberg table fails because Direct Iceberg authenticates GCS requests as the external pool SA, not the customer project's AlloyDB Service Agent:
  ```text
  ERROR: 403 Forbidden — storage.objects.list access denied for c-<EXTERNAL_POOL_PROJECT_NUMBER>-<hash>@gcp-sa-alloydb.iam.gserviceaccount.com
  ```
- Attempting to grant `roles/storage.objectViewer` to that external pool SA inside a DRS-governed organization fails with:
  ```text
  HTTP 400 / 412 FAILED_PRECONDITION (CUSTOM_ORG_POLICY_VIOLATION):
  Principal belongs to a customer/organization not allowed by constraints/iam.managed.allowedPolicyMembers
  ```

#### Impact
**Complete enterprise blocker** for Direct Iceberg Access on AlloyDB Express inside any organization enforcing Domain Restricted Sharing — one of the most widely deployed Google Cloud security org policies.

#### Verified Workaround in NovaCart
- `scripts/provision_express.sh` captures and exports `cluster_service_account_email` explicitly so Terraform (`infra/terraform/iam_storage.tf`) binds `roles/storage.objectViewer` directly on `<YOUR_BUCKET_NAME>` in environments where the pool principal is permitted (or where an org-policy exception is granted for the Express warm-pool customer ID).
- Verified end-to-end once bucket IAM succeeds: `iceberg_order_history` (250k rows) and `iceberg_customer_reviews` (50k rows) query cleanly at `0 B` AlloyDB disk.

#### Suggested Pre-GA Fix
Mint or bind AlloyDB Express cluster service accounts under the **customer project's own tenant identity** (`service-<YOUR_PROJECT_NUMBER>@gcp-sa-alloydb.iam.gserviceaccount.com` or a customer-project-scoped SA), or automatically delegate Direct Iceberg GCS access through the customer project's AlloyDB Service Agent so DRS org policies allow IAM bindings out of the box.

---

### FL-05: Post-Create `PATCH UpdateInstance` Breaks In-SQL Vertex AI Functions + `remote_model_call()` Ignores SQL Timeouts (~138.4s Hang)

- **Severity / Category:** **Critical** — AI Functions
- **Component:** AlloyDB Express `PATCH UpdateInstance` + `google_ml_integration` (`google_ml.remote_model_call()`)

#### Reproduction Steps
1. Provision an AlloyDB Express 1-vCPU primary without `google_ml_integration.*` flags, wait for the hidden background setup window (FL-03) to clear, and apply flags (or resize `cpuCount`) via `PATCH UpdateInstance`.
2. Connect to PostgreSQL 18 and execute any in-SQL Vertex AI / Discovery Engine function with strict timeouts:
   ```sql
   BEGIN READ ONLY;
   SET LOCAL statement_timeout = '5000';
   SET LOCAL google_ml_integration.request_timeout_in_seconds = '5';
   SELECT ai.if(prompt => 'Is this waterproof?', content => 'Gore-Tex rain jacket');
   COMMIT;
   ```

#### Observed Behavior & Error
1. **Control-Plane Regression:** Any instance that undergoes a post-create `PATCH UpdateInstance` loses functional in-SQL Vertex AI / Discovery Engine egress (`ai.if()`, `ai.rank()`, `ai.classify()`, `ai.extract()`, `ai.analyze_sentiment()`, `ai.agg_summarize()`, `ai.generate()` all fail).
2. **Timeout Override Bug:** Despite setting **both** `statement_timeout = '5000'` (5s) **and** `google_ml_integration.request_timeout_in_seconds = '5'` (5s), `google_ml.remote_model_call()` ignores both limits and blocks the backend connection for **~138.4 seconds** across 15 internal retries before returning an opaque error that discards the underlying cause:
   ```text
   ERROR: remote model call failed: retry budget exhausted (15 attempts)
   ```

#### Impact
- Silently breaks all AlloyDB AI Functions on any Express instance modified post-creation (flag updates or scaling from 1 to 2 vCPU).
- Ignoring `statement_timeout` allows failing AI calls to pin connection-pool workers for >2 minutes each, rapidly exhausting the fixed `max_connections = 200` limit under load.
- The opaque `"retry budget exhausted"` message forces hours of blind debugging.

#### Verified Workaround in NovaCart
- `scripts/provision_express.sh` passes **all 8 `databaseFlags` atomically in the initial `CreateInstance` `POST` request** and **blocks post-create `PATCH` by default** (requiring explicit `--patch-flags` override with a loud warning).
- Verified immediately on fresh create-time-flagged Express instances: **all 7 `ai.*` functions succeed cleanly on the first run**.
- In `src/backend/`, added an outer application-level async timeout and `< 200 ms` HTTP `429` Circuit Breaker around AI SQL calls so pool workers are never pinned indefinitely.

#### Suggested Pre-GA Fix
1. Fix `UpdateInstance` on AlloyDB Express so AI service egress/credentials remain intact after flag updates or 1-to-2 vCPU scaling.
2. Honor PostgreSQL `statement_timeout` / query cancellation interrupts and `google_ml_integration.request_timeout_in_seconds` inside `google_ml.remote_model_call()`.
3. Include the last upstream HTTP status code and error message alongside retry count in the PostgreSQL error string.

---

### FL-06: ~21–22s Cold Initialization Penalty on First `ai.if()` / `ai.rank()` Call Per Fresh Session

- **Severity / Category:** High — AI Functions Performance
- **Component:** `google_ml_integration` (`ai.if()` Vertex AI Gemini, `ai.rank()` Discovery Engine)

#### Reproduction Steps
1. Open a brand-new PostgreSQL session against a freshly started/resumed AlloyDB Express instance.
2. Run a Smart Batching A/B benchmark executing `ai.if()` with Smart Batching `ON` first, immediately followed by Smart Batching `OFF`.
3. Repeat the exact same pair of queries on the now-warmed session.

#### Observed Behavior & Error
- The **very first** Vertex AI (`ai.if()`) call and **very first** Discovery Engine (`ai.rank()`) call in a cold session pay a **~21–22 second** initialization penalty.
- Subsequent warm calls drop dramatically to production-interactive latency:
  - Warm `ai.rank()`: **`319 ms`**
  - Warm `ai.classify()` / `ai.extract()` / `ai.generate()`: **`681–997 ms`**
- Running an un-warmed A/B test makes the first branch (Smart Batching `ON`) appear ~20 seconds slower than the second branch (`OFF`), completely inverting the benchmark!

#### Impact
Surprises developers during interactive demos, PoC latency evaluations, and automated benchmarks — especially on scale-to-zero Express instances that resume fresh sessions after 15 minutes idle.

#### Verified Workaround in NovaCart
- `POST /api/v1/ai/smart-batch-benchmark` issues a lightweight warm-up call (or flags cold-session init explicitly) before timing `enable_ai_function_acceleration = on` vs. `off`, ensuring fair apples-to-apples comparisons.
- Pre-demo readiness checklist includes a single warm-up query so live presentations showcase true warm latencies.

#### Suggested Pre-GA Fix
Pre-initialize or cache `google_ml_integration` TLS/OAuth model clients at instance wake-up/postmaster level (rather than lazily paying ~21s per backend process), and document expected cold vs. warm latency in AlloyDB Express AI Functions docs.

---

### FL-07: Direct Iceberg Strict Nullability Mismatch on Read & Undocumented `version-hint.text` Requirement

- **Severity / Category:** High — Direct Iceberg Access
- **Component:** AlloyDB Express Iceberg Table Access Method (`USING iceberg`)

#### Reproduction Steps
1. Write an Apache Iceberg v2 dataset to GCS using Python (`pyiceberg` / `pyarrow`) with required (`nullable=False`) schema fields such as `order_id` and without manually writing `metadata/version-hint.text`.
2. Register the table in AlloyDB Express with standard PostgreSQL column declarations (default nullable):
   ```sql
   CREATE TABLE iceberg_order_history (
     order_id TEXT,
     product_id TEXT,
     ...
   ) USING iceberg WITH (metadata_location = 'gs://<YOUR_BUCKET_NAME>/iceberg/warehouse/order_history');
   ```
3. Run `SELECT count(*) FROM iceberg_order_history;`.

#### Observed Behavior & Error
- `CREATE TABLE ... USING iceberg` succeeds with zero warnings even when `version-hint.text` is absent or column nullability disagrees with the Iceberg schema.
- At query time (`SELECT`), reads fail with:
  1. Missing metadata pointer error when `metadata/version-hint.text` is not present in the GCS metadata directory (common with catalog-free Python Iceberg writers).
  2. Strict nullability parity error:
     ```text
     ERROR: Column order_id is nullable in Postgres, but required in Iceberg
     ```

#### Impact
Forces iterative trial-and-error between Python lakehouse writers and PostgreSQL DDL because schema validation is deferred until `SELECT` time instead of failing fast at `CREATE TABLE`.

#### Verified Workaround in NovaCart
- Explicitly declared matching `NOT NULL` constraints on every required Iceberg column in `db/ddl/04_iceberg_tables.sql`.
- Updated `data_pipeline/generate_iceberg_tables.py` to write `metadata/version-hint.text` pointing to the latest `vN.metadata.json` snapshot automatically.

#### Suggested Pre-GA Fix
1. Validate Iceberg metadata availability and column nullability parity during `CREATE TABLE ... USING iceberg` (or support `CREATE TABLE ... USING iceberg` automatic schema inference from Iceberg metadata JSON).
2. Allow `metadata_location` to accept either a directory containing `version-hint.text` OR a direct path to a `*.metadata.json` file (and document `version-hint.text` prominently).

---

### FL-08: Manual `google_columnar_engine_add()` Preload Risks Stalling 1-vCPU Express Instances

- **Severity / Category:** Medium — Columnar Engine on 1 vCPU
- **Component:** Fixed 400 MB Columnar Engine (`google_columnar_engine_add()`) on 1-vCPU Express primary

#### Reproduction Steps
1. Register `iceberg_order_history` (250,000 rows) and `iceberg_customer_reviews` (50,000 rows) via `USING iceberg` on a 1-vCPU / 4 GB RAM AlloyDB Express instance.
2. Execute `SELECT google_columnar_engine_add('iceberg_order_history');` to eagerly preload all 250k rows into the 400 MB Columnar Engine.

#### Observed Behavior & Error
- Eagerly preloading large (100k–250k row) external Iceberg tables onto a 1-vCPU Express primary can saturate CPU/memory background workers and stall client queries or require instance recovery.
- Conversely, skipping manual preload and **streaming GCS Iceberg directly** executes reliably and rapidly on 1 vCPU with **0 B local disk**:
  - `iceberg_customer_reviews` (50,000 rows): **`83 ms`**
  - `iceberg_order_history` (250,000 rows): **`1.64 s`**

#### Impact
Developers following Standard Edition Columnar Engine tutorials (`google_columnar_engine_add()`) can unintentionally destabilize a 1-vCPU Express instance.

#### Verified Workaround in NovaCart
Made `google_columnar_engine_add()` strictly **opt-in** inside `db/ddl/04_iceberg_tables.sql` (`SET app.iceberg_preload_columnar = 'true'` recommended only on `>= 2 vCPU`), defaulting to clean direct streaming on 1-vCPU Express.

#### Suggested Pre-GA Fix
Throttle background columnar population concurrency on 1-vCPU Express primaries to preserve interactive query headroom, and publish explicit "stream-first on 1-vCPU Express" guidance in Direct Iceberg documentation.

---

### FL-09: `ai.forecast()` Enabled by Default Yet Fails With Zero Pre-Registered Models

- **Severity / Category:** Medium — AI Functions
- **Component:** `google_ml_integration` (`ai.forecast()`, `google_ml_integration.enable_forecasting`, `google_ml.model_info_view`)

#### Reproduction Steps
1. Verify `SHOW google_ml_integration.enable_forecasting;` returns `on` and `\df ai.forecast` exists in `pg_proc`.
2. Inspect `SELECT model_id, model_type FROM google_ml.model_info_view WHERE model_type ILIKE '%forecast%';`.
3. Call `ai.forecast(...)` over aggregated daily Iceberg order series without specifying a custom `model_id` (matching the ergonomics of `ai.if()` and `ai.generate()`).

#### Observed Behavior & Error
- `google_ml.model_info_view` contains **zero** pre-registered `ts_forecasting` models (whereas Gemini LLM and Semantic Ranker models ship pre-registered out of the box).
- Invoking `ai.forecast()` without a manually registered endpoint fails with:
  ```text
  ERROR: Model does not exist for model_id: <NULL>
  ```

#### Impact
Breaks expectation parity across the `ai.*` function family: developers see `enable_forecasting = on` and `ai.forecast()` installed, assume zero-config TimesFM/forecasting support, and hit a runtime `<NULL>` model error.

#### Verified Workaround in NovaCart
Implemented a transparent **probe + fallback** pattern in `db/queries/iceberg_merchandising_radar.sql` and `src/backend/app/services/iceberg_analytics.py`: NovaCart probes `ai.forecast()` availability, records the exact result in Architect X-Ray, and automatically computes a deterministic in-SQL 30-day seasonal moving-average forecast over the 250k GCS Iceberg order history so Lakehouse Radar remains 100% functional.

#### Suggested Pre-GA Fix
Pre-register a default managed TimesFM forecasting model in `google_ml.model_info_view` on AlloyDB Express (matching Gemini and Semantic Ranker ergonomics), or clearly return a remediation error pointing to the exact `google_ml.create_model()` command required.

---

### FL-10: `v1beta` REST Field Naming Asymmetry, Trailing Dots on DNS Names & Silent Flag Pagination Cap

- **Severity / Category:** Low — API Ergonomics
- **Component:** AlloyDB `v1beta` REST API (`clusters`, `instances`, `supportedDatabaseFlags`)

#### Reproduction Steps & Observed Quirks
1. **Field Naming Asymmetry:** `CreateInstance` expects `networkConfig.publicDnsEnabled` alongside legacy `enablePublicIp` naming conventions (`enable*` vs. `*Enabled`).
2. **Trailing Dot on DNS Names:** `networkInfo.publicDnsName` and `pscInstanceConfig.pscDnsName` are returned as FQDN strings with a trailing dot (e.g., `...alloydb.goog.`), causing TLS SNI/certificate hostname checks or URL builders in Python/Node clients to fail unless stripped.
3. **Misleading `subscriptionType`:** `GET /v1beta/.../clusters/<CLUSTER_ID>` reports `"subscriptionType": "STANDARD"` even when `"expressConfig": {"enabled": true}`, confusing cost/tier inventory scripts.
4. **Silent `pageSize` Cap on `supportedDatabaseFlags`:** Requesting `GET .../supportedDatabaseFlags?pageSize=500` silently returns only **305 of 442** flags on page 1, hiding key Preview flags like `google_columnar_engine.enable_iceberg_reads` on page 2 if callers assume `pageSize=500` fetches the entire list.

#### Verified Workaround in NovaCart
- `scripts/provision_express.sh` strips trailing dots (`sub("\\.$"; "")`) before emitting `public_dns_name` and `psc_dns_name` to Terraform/backend configs.
- Flag discovery loops strictly follow `nextPageToken` until exhausted.

#### Suggested Pre-GA Fix
Normalize DNS outputs (or document trailing-dot semantics explicitly), expose a distinct `EXPRESS` value or clear tier enum alongside `expressConfig.enabled`, and document the server-side `pageSize` ceiling on `supportedDatabaseFlags`.

---

### FL-11: Cross-User `alloydbsuperuser` DDL Ownership Conflicts & `information_schema` Omitting Iceberg Grants

- **Severity / Category:** Low — PostgreSQL Metadata & Roles
- **Component:** AlloyDB IAM Role Membership (`alloydbsuperuser`) + `information_schema.role_table_grants`

#### Reproduction Steps
1. Create schema/tables using a human admin IAM user (member of `alloydbsuperuser`), then run subsequent index creation or `GRANT` statements from a pipeline Service Account (also a member of `alloydbsuperuser`) without issuing `SET ROLE alloydbsuperuser;`.
2. Audit least-privilege backend grants on `iceberg_order_history` and `iceberg_customer_reviews` via:
   ```sql
   SELECT table_name, privilege_type
   FROM information_schema.role_table_grants
   WHERE grantee = 'sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam';
   ```

#### Observed Behavior & Error
- Without `SET ROLE alloydbsuperuser;`, objects created by one IAM superuser member are owned by that individual IAM role, causing `must be owner of table ...` errors when the pipeline SA runs `ALTER`/`GRANT`/`CREATE INDEX`.
- `information_schema.role_table_grants` **omits** `USING iceberg` tables owned by another role (per SQL standard filtering on `information_schema` views), producing false-negative failures in security/privilege audit scripts even when `GRANT SELECT` succeeded.

#### Verified Workaround in NovaCart
- Standardized on explicit `SET ROLE alloydbsuperuser;` ownership semantics across DDL and `db/grants/05_grants.sql`.
- Switched privilege verification from `information_schema.role_table_grants` to PostgreSQL native `has_table_privilege('<grantee>', 'iceberg_order_history', 'SELECT')`.

#### Suggested Pre-GA Fix
Document the `SET ROLE alloydbsuperuser;` best practice for multi-identity IAM CI/CD pipelines and note `has_table_privilege()` as the canonical check for `USING iceberg` table permissions.

---

### FL-12: Smart Batching (`enable_ai_function_acceleration = on`) Fixed ~20s Overhead on Small Batches in Express Preview

- **Severity / Category:** High — AI Functions Performance
- **Component:** `google_ml_integration` Smart Batching (`google_ml_integration.enable_ai_function_acceleration`, `ai.if()` on `gemini-2.5-flash`)

#### Reproduction Steps
1. Warm up a 1-vCPU AlloyDB Express PG18 session (`warmup_ms = 592.6 ms` verified via single `ai.if()` probe so FL-06 cold init is completely excluded).
2. Execute the exact same `ai.if()` semantic filter across `N = 12` search candidates in two back-to-back read-only transactions:
   ```sql
   -- Run A: Smart Batching ON
   BEGIN READ ONLY;
   SET LOCAL google_ml_integration.enable_ai_function_acceleration = on;
   SELECT product_id, ai.if(prompt => 'Quiet enough for a nursery', content => title) AS matches
   FROM top_12_candidates;
   COMMIT;

   -- Run B: Smart Batching OFF
   BEGIN READ ONLY;
   SET LOCAL google_ml_integration.enable_ai_function_acceleration = off;
   SELECT product_id, ai.if(prompt => 'Quiet enough for a nursery', content => title) AS matches
   FROM top_12_candidates;
   COMMIT;
   ```

#### Observed Behavior & Error
- On a warm 1-vCPU Express session (`warmup_ms = 592.6 ms`, `gemini-2.5-flash`), running `ai.if()` across `N = 12` candidates consistently exhibited a repeatable **~20-second fixed overhead** when acceleration was enabled:
  - **`enable_ai_function_acceleration = on`:** **`20.60–20.68 s`**
  - **`enable_ai_function_acceleration = off`:** **`6.70–7.15 s`**
  - **Measured Speedup:** **`0.32x–0.35x`** (nearly 3x slower on `N = 12`), alongside **`66.7%`** boolean decision consistency across repeated runs.

#### Impact
Interactive e-commerce search typically evaluates `ai.if()` over small top-K candidate pools (`N = 10–25` products after ScaNN + BM25 retrieval). A ~20s fixed coordinator tax makes Smart Batching counterproductive for interactive search UX unless bypassed at small batch sizes or fixed before GA.

#### Verified Workaround in NovaCart
- Exposed a transparent, live **Smart Batching A/B Benchmark (`POST /api/v1/ai/smart-batch-benchmark`)** and toggle in **Architect X-Ray** so operators can measure exact warm `ON` vs. `OFF` latencies side by side and keep `enable_ai_function_acceleration = off` for low-latency small-N interactive filtering while reserving Smart Batching for larger analytical batches.

#### Suggested Pre-GA Fix
Eliminate the ~20s fixed overhead in the AlloyDB Express Smart Batching coordinator so small interactive batches (`N = 10–25` search results) realize net latency savings over row-at-a-time execution, or automatically bypass acceleration below an internal cost-model row-count threshold.

---

## 4. End-to-End Verification Proof (Post-Workaround Benchmarks)

Once these 12 Preview rough edges are navigated using the workarounds shipped in NovaCart, **AlloyDB Express PG18** delivers compelling all-in-one AI + HTAP performance at scale-to-zero economics:

| Metric | Measured Result on NovaCart (AlloyDB Express PG18, 1 vCPU) |
| --- | --- |
| **Total Local Operational DB Footprint (10,000 SKUs + ScaNN `SQ8` (Multimodal + Visual) + BM25 + `pg_trgm`, post-`VACUUM FULL`)** | **`194.4 MB`** (**`9.5%`** of 2 GB/month Free Tier; **`0.95%`** of 20 GB cap) |
| **ScaNN `SQ8` Vector Quality & Speed (`evaluate_query_recall()`, `num_leaves = 100`)** | **`Recall@50 = 100.0%`** (**`5.14 ms`** ANN vs. **`58.31 ms`** exact = **`11.3x`** speedup) · **`NDCG@10 = 0.9733`** |
| **Lexical & Hybrid Search Latency (English BM25 / GA `pg_trgm`)** | English BM25 **`31.9 ms`** · GA `pg_trgm` **`15.96 ms`** |
| **Direct Iceberg Storage Footprint (250k Orders + 50k Reviews in GCS)** | **`0 B`** AlloyDB operational disk |
| **Direct Iceberg Streaming Scan Latency (1 vCPU, No Preload)** | **`83 ms`** (50k reviews) · **`1.64 s`** (250k orders) |
| **Warm In-SQL AI Functions Latency** | **`319 ms`** (`ai.rank()`) · **`681–997 ms`** (`ai.classify()` / `ai.extract()` / `ai.generate()`) |
| **Automated Quality & Security Gates** | **`18/18`** live E2E PASS · **`10/10`** security & public-only audit PASS · **`86/86`** unit tests PASS (`63` pytest + `23` Vitest) |
| **Idle Compute Cost (>15 min auto-pause)** | **`$0.00/hr`** (resumes automatically in `< 2 s`) |
