# NovaCart — AlloyDB Express Architecture Blueprint

> **Target Track:** AlloyDB Express Hackathon — **Best Combo** (*AI Search + In-SQL AI Functions with Smart Batching + Direct Iceberg Access*) & **Best Friction Log**
> **Engine:** AlloyDB Express (PostgreSQL 18 Preview) | **Region:** Express-supported region (e.g., `us-west1` or `asia-east1`) | **Currency:** USD (`$`)

---

## 1. Executive Overview & Four Architectural Pillars

**NovaCart** is a cloud-native, scale-to-zero e-commerce reference platform demonstrating how **AlloyDB Express (PostgreSQL 18)** unifies four historically fragmented data planes — **operational OLTP**, **multimodal vector & BM25 search**, **zero-ETL Apache Iceberg analytics**, and **in-SQL generative AI inference** — inside a single managed PostgreSQL endpoint with **`$0/hr` idle compute cost**.

### The Four Pillars

1. **AlloyDB Express Scale-to-Zero Core**
   - Provisioned as a PostgreSQL 18 **ZONAL** primary instance (`1 vCPU / 4 GB RAM` initial, optionally scalable post-create to `2 vCPU / 8 GB RAM`) over **Pure Private Service Connect (PSC)** with **IAM database authentication**.
   - Automatically pauses compute to **`$0/hr`** after **15 minutes of zero active connections** and resumes in **`< 2 seconds`** on the next query while preserving up to 20 GB of storage.
   - Paired with scale-to-zero Cloud Run services and a zero-cost pluggable cache (`InMemoryCache` default; optional Valkey adapter) to eliminate always-on idle infrastructure spend.

2. **10,000-SKU Hybrid & Multimodal AI Search**
   - Hosts **10,000 English SKUs** (9,800 stratified Amazon Berkeley Objects real studio products + 200 curated hero SKUs, priced in USD `$`) within a compact **`194.4 MB`** steady-state post-`VACUUM FULL` database footprint (**`9.5%`** of the 2 GB Free Tier, **`0.95%`** of the 20 GB cap).
   - Standardizes on a **single Unified Multimodal Embedding Model (`gemini-embedding-2`, 768-d)** with **ScaNN `SQ8` (Multimodal + Visual)** (`num_leaves = 100`) across two `STORAGE EXTERNAL` `VECTOR(768)` columns in `product_vectors` — `multimodal_embedding` (`[Image+Text]` for Hybrid Search & Composed Image Retrieval, **`NDCG@10 = 0.9733`**) and `image_embedding` (`[Pure Photo]` for Visual Search & `< 2 ms` Category Centroids) — fused with `pg_textsearch` BM25, PostgreSQL built-in `pg_trgm` (`idx_pc_trgm`, zero custom AlloyDB flag required), and a `< 1 ms` database-driven Aho-Corasick Intent Router.
   - Isolates volatile flash-sale stock and promotional prices into `product_live_signals` for PostgreSQL Heap-Only Tuple (HOT) updates without triggering vector or BM25 index churn.

3. **Direct Iceberg Access HTAP (Zero-ETL Lakehouse)**
   - Registers **250,000 historical orders** (`iceberg_order_history`) and **50,000 customer reviews** (`iceberg_customer_reviews`) stored as **Apache Iceberg v2** Parquet files in private GCS using PostgreSQL `USING iceberg` external tables.
   - Consumes **0 B of AlloyDB Express operational storage** (protecting both the 2 GB/month Free Tier and the 20 GB storage cap) while accelerating analytical scans and cross-table OLTP+Iceberg joins through AlloyDB Express's fixed **400 MB Columnar Engine**.

4. **Smart-Batched In-SQL AI Functions (`google_ml_integration`)**
   - Invokes Vertex AI directly inside PostgreSQL 18 SQL CTEs via **7 AI Functions** — `ai.if()` (with live **Smart Batching** toggle), `ai.rank()` (`semantic-ranker-fast-005`), `ai.classify()`, `ai.extract()`, `ai.analyze_sentiment()`, `ai.agg_summarize()`, and `ai.generate()` — plus an `ai.forecast()` time-series evaluation probe.
   - Protected by a `< 200 ms` HTTP `429` Circuit Breaker that degrades gracefully to deterministic RRF retrieval under Vertex AI quota spikes (`0%` user-facing 5xx rate).

---

## 2. System Architecture Diagrams

### 2.1 Online Serving Architecture

```mermaid
flowchart TB
    User["Shopper / Architect Browser"]

    subgraph Edge["Protected Cloud Run Frontend (Scale-to-Zero)"]
        Auth["Dual-Mode Auth Gate (IAP Default or Secret Manager app_login)"]
        UI["Next.js Storefront + Architect X-Ray Drawer"]
        Proxy["Server-Side OIDC API Proxy + Cached /api/images Proxy"]
        Auth --> UI --> Proxy
    end

    subgraph App["Strictly Private Cloud Run Backend (Direct VPC Egress)"]
        API["FastAPI Search & HTAP Service"]
        Router["Aho-Corasick Intent Router (< 1 ms, DB-Reloadable)"]
        Cache["Zero-Cost Pluggable Cache (InMemory Default / Optional Valkey)"]
        CB["< 200 ms HTTP 429 Circuit Breaker"]
        API --- Router
        API --- Cache
        API --- CB
    end

    subgraph VPC["Dedicated VPC (novacart-express-vpc)"]
        PSC["Pure PSC Endpoint (Forwarding Rule)"]
    end

    subgraph DB["AlloyDB Express PG18 (1 vCPU / 4 GB, Auto-Pause 15m -> $0/hr)"]
        OLTP["OLTP + HOT Signals (product_catalog, product_live_signals)"]
        Search["ScaNN SQ8 (Multimodal + Visual, num_leaves=100) + pg_textsearch BM25 + pg_trgm"]
        ColEng["400 MB Fixed Columnar Engine"]
        IceExt["Direct Iceberg Access (USING iceberg External Tables)"]
        AIFn["google_ml_integration (ai.if Smart Batch, ai.rank, ai.agg_summarize, etc.)"]
        IceExt --- ColEng
    end

    subgraph GCPData["Managed Google Cloud Data & AI Services"]
        VAI["Vertex AI Unified Multimodal (gemini-embedding-2 768-d Global, Gemini Flash, semantic-ranker)"]
        GCS["Private GCS Bucket (<YOUR_BUCKET_NAME>, UBLA + PAP Enforced): 10k 512x512 Images + Apache Iceberg v2 Parquet Warehouse"]
    end

    User --> Auth
    Proxy -- "OIDC Auth" --> API
    Proxy -- "sa-frontend storage.objectViewer" --> GCS
    API -- "IAM DB Auth (alloydbiamuser) / prepare_threshold=None" --> PSC
    PSC --> DB
    API -- "Online Query Embed / CIR" --> VAI
    AIFn -- "In-SQL Smart-Batched Inference" --> VAI
    IceExt -- "Zero-ETL Parquet Reads (0 B DB Disk)" --> GCS
```

### 2.2 Offline 10,000-SKU & Apache Iceberg v2 Data Pipeline

```mermaid
flowchart LR
    subgraph Sources["Source Catalog & Synthetic Commerce Generators"]
        ABO["Amazon Berkeley Objects (9,800 Stratified Studio SKUs)"]
        Hero["Curated NovaCart Hero Catalog (200 USD SKUs)"]
        Sim["Synthetic Order & Review Generator (250k Orders, 50k Reviews)"]
    end

    subgraph Prep["Offline Python Pipeline (data_pipeline/)"]
        Norm["English Normalization, USD Pricing, 512x512 JPEG Resize, SHA-256 Delta Hash"]
        Embed["Vertex AI Unified Embedding Worker (gemini-embedding-2, 768-d L2, ~$1.20)"]
        IceBuild["PyArrow / PyIceberg v2 Writer (Partitioned by order_month / rating_bucket)"]
    end

    subgraph GCSLake["Private GCS (<YOUR_BUCKET_NAME>)"]
        ImgDir["images/512/ (10,000 Studio JPEGs)"]
        StageDir["staging/v1/ (Pre-Embedded Parquet for $0 Reloads)"]
        IceDir["iceberg/warehouse/ (250k Orders + 50k Reviews Parquet + Metadata)"]
    end

    subgraph ExpressDB["AlloyDB Express PG18 (194.4 MB Local Footprint)"]
        CopyLoad["COPY BINARY Loader -> product_catalog, product_vectors, product_live_signals, category_centroids"]
        IdxBuild["Build ScaNN SQ8 (Multimodal + Visual), BM25, pg_trgm & Intent Router Seed"]
        IceReg["DDL Registration: CREATE TABLE ... USING iceberg (0 B Local Disk)"]
    end

    ABO --> Norm
    Hero --> Norm
    Norm --> ImgDir
    Norm --> Embed --> StageDir
    StageDir --> CopyLoad --> IdxBuild
    Sim --> IceBuild --> IceDir --> IceReg
```

### 2.3 Ultimate Best Combo Sequence Diagram (UC-10 Flagship Query)

Single-SQL query unifying **AI Search + Real-Time OLTP Stock + GCS Iceberg Analytics + Smart-Batched `ai.if()` + `ai.agg_summarize()`** for *"quiet espresso machine under $400 with strong durability reviews and trending 30-day sales"*:

```mermaid
sequenceDiagram
    autonumber
    actor User as Shopper / Architect
    participant FE as Next.js Storefront + X-Ray
    participant BE as FastAPI Backend (Private)
    participant VAI as Vertex AI (Embeddings & Gemini)
    participant DB as AlloyDB Express PG18
    participant GCS as GCS Apache Iceberg v2

    User->>FE: Submit Best Combo query ($400 budget, quiet, durable, trending)
    FE->>BE: POST /api/v1/search/combo (OIDC)
    BE->>BE: Aho-Corasick Intent Router (< 1 ms) extracts price_max=400 & espresso category
    BE->>VAI: Embed query text via unified gemini-embedding-2 (768-d L2-normalized)
    VAI-->>BE: Query vector [768]

    BE->>DB: Execute single composite SQL CTE query (with smart_batching flag)
    Note over DB: CTE 1: ScaNN SQ8 (inline price_usd <= 400) + BM25 RRF Top-30 SKUs
    Note over DB: CTE 2: Inner join product_live_signals (is_in_stock = true)
    DB->>GCS: CTE 3: Direct Iceberg scan (400 MB Columnar Engine) on iceberg_order_history (30d velocity) & iceberg_customer_reviews
    GCS-->>DB: Projected Parquet columns (orders & verified reviews)
    DB->>VAI: CTE 4: Smart-Batched ai.if() verifying quiet operation & durability criteria + ai.rank()
    VAI-->>DB: Batched boolean filter & semantic relevance scores
    DB->>VAI: CTE 5: ai.agg_summarize() synthesizing verified Iceberg review consensus per top SKU
    VAI-->>DB: Concise buyer consensus summaries
    DB-->>BE: Final ranked products + EXPLAIN ANALYZE + X-Ray telemetry

    BE-->>FE: JSON payload (products, stock, 30d trend, consensus, SQL timing & RPC counts)
    FE-->>User: Render NovaCart product cards + live Architect X-Ray Drawer
```

### 2.4 Logical Entity-Relationship Diagram

```mermaid
erDiagram
    brand_dictionary ||--o{ product_catalog : "classifies"
    brand_dictionary ||--o{ intent_router_terms : "maps_alias"
    product_catalog ||--|| product_vectors : "has_embeddings"
    product_catalog ||--|| product_live_signals : "has_hot_signals"
    product_catalog ||--o{ iceberg_order_history : "ordered_in_gcs"
    product_catalog ||--o{ iceberg_customer_reviews : "reviewed_in_gcs"
    intent_router_policies ||--o{ intent_router_terms : "governs_routing"

    product_catalog {
        text sku_id PK
        text title
        text description
        text category
        int brand_id FK
        numeric price_usd
        text image_gcs_uri
        jsonb attributes_jsonb
        text content_hash
        timestamptz updated_at
    }

    product_vectors {
        text sku_id PK,FK
        vector_768 multimodal_embedding
        vector_768 image_embedding
        text vector_hash
    }

    product_live_signals {
        text sku_id PK,FK
        int stock_qty
        boolean is_in_stock
        numeric promo_price_usd
        boolean flash_sale_active
        int view_count_1h
        timestamptz updated_at
    }

    category_centroids {
        int category_id PK
        text category_name
        vector_768 centroid_embedding
        int sku_count
    }

    brand_dictionary {
        int brand_id PK
        text canonical_name
        text aliases_text
        text tier
    }

    intent_router_terms {
        int term_id PK
        text term_text
        text intent_type
        text mapped_category
        int brand_id FK
        int priority
    }

    intent_router_policies {
        int policy_id PK
        text intent_type
        boolean enable_rerank
        boolean enable_ai_if
        int scann_num_leaves_to_search
        numeric bm25_weight
        numeric vector_weight
    }

    iceberg_order_history {
        text order_id "Iceberg GCS Parquet (0 B DB disk)"
        text sku_id FK
        timestamptz order_ts
        int quantity
        numeric unit_price_usd
        text region
        text channel
        boolean returned
    }

    iceberg_customer_reviews {
        text review_id "Iceberg GCS Parquet (0 B DB disk)"
        text sku_id FK
        int rating
        text review_text
        boolean verified_purchase
        timestamptz review_ts
    }
```

---

## 3. AlloyDB Express Sizing & Limits Budget

NovaCart is explicitly engineered to operate cleanly within AlloyDB Express Preview quotas and Free Tier boundaries while modeling production 10k-to-multi-million-SKU database patterns.

| Resource / Constraint | AlloyDB Express Limit / Free Tier | NovaCart Allocation / Estimated Usage | Headroom & Engineering Guardrail |
| --- | --- | --- | --- |
| **Operational Storage** | **20 GB** hard cap (**2 GB/month** Free Tier) | **`194.4 MB`** post-`VACUUM FULL` (`9.5%` of Free Tier; `0.95%` of 20 GB cap) | **>99% cap headroom**. Steady-state live breakdown across `product_catalog`, `product_vectors` (`2x768-d`), ScaNN `SQ8` (Multimodal + Visual, `num_leaves = 100`), BM25 + `pg_trgm` (`idx_pc_trgm`) + B-trees, `product_live_signals`, and metadata. |
| **Lakehouse Storage (Iceberg)** | Stored in GCS (external to Express disk) | **0 B** AlloyDB disk (~45 MB Parquet in GCS) | 250,000 orders + 50,000 reviews remain off operational storage via `USING iceberg`, preventing storage cap pressure. |
| **Compute & Memory** | **1 vCPU / 4 GB RAM** initial (optional post-create scale to `2 vCPU / 8 GB`); **50 CU/month** Free Tier | `1 vCPU / 4 GB RAM` primary (`ZONAL`) | ScaNN `SQ8` (Multimodal + Visual, `num_leaves = 100`) quantization keeps both vector indexes compact in RAM; `STORAGE EXTERNAL` avoids TOAST decompression overhead during metadata-only scans. |
| **Columnar Engine** | **400 MB** fixed allocation on Express | Active for Iceberg projections & OLAP aggregations | Projected hot columns of 250k orders + 50k reviews fit cleanly within the 400 MB columnar cache budget. |
| **Connections (`max_connections`)** | **200** fixed cap | Backend pool capped at `min=0, max=20` per Cloud Run instance (`max_instances=4`) | Maximum theoretical burst (`<= 80` conns) stays well under 200; `min=0` idle pool expiry allows clean drain to 0 connections. |
| **Auto-Pause & Resume** | Auto-pause after **15 min** idle (`0` active connections); **`< 2 s`** wake-up | `$0/hr` idle; lightweight `/health` bypasses DB | Application health checks never touch PostgreSQL unless `?deep=true`, guaranteeing reliable 15-minute auto-pause. |
| **Availability & Networking** | `ZONAL` single primary; Pure PSC and/or Public DNS (no read pools, VPC peering, CMEK, or PITR) | Pure PSC (`allowedConsumerProjects`) + IAM DB Auth (`alloydbiamuser`) | Zero raw public IPv4 exposure; seamless upgrade path to AlloyDB Standard Edition when HA read pools, PITR, or >20 GB storage are required. |

---

## 4. Architecture Decision Records (ADRs)

### ADR-01: AlloyDB Express PG18 Scale-to-Zero Primary vs. AlloyDB Standard Edition

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Interactive demos, PoCs, and low-duty-cycle AI prototypes incur avoidable hourly compute charges (`~$0.28+/hr` minimum) on always-on Standard Edition clusters even when idle overnight or between reviews. |
| **Decision** | Provision **AlloyDB Express (PostgreSQL 18)** (`1 vCPU / 4 GB RAM`, `ZONAL`) as the primary transactional, vector, Iceberg, and AI Functions engine, leveraging automatic 15-minute idle pause (`$0/hr`) and `< 2 s` resume. |
| **Trade-offs & Upgrade Path** | Accepts Express non-production boundaries (`ZONAL` only, no read pools, no continuous backup/PITR, no CMEK, 20 GB storage cap, 400 MB fixed Columnar Engine). Upgrading to production requires only a cluster tier upgrade to **AlloyDB Standard Edition** with zero SQL or application schema rewrites. |

### ADR-02: Split Provisioning (`v1beta` REST Bootstrapper + Terraform for Surrounding GCP Infra)

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | During Phase 0 validation, both current Google Cloud SDK builds (`gcloud beta alloydb clusters create` missing `--enable-express` and `--enable-public-dns`) and Terraform `google_alloydb_cluster` / `google_alloydb_instance` lacked native AlloyDB Express schema support (documented in the Friction Log). |
| **Decision** | Decouple Express cluster/instance creation into an idempotent `v1beta` REST script (`scripts/provision_express.sh`), then pass the resulting PSC Service Attachment URI into Terraform (`infra/terraform/`) to manage VPC, PSC forwarding rules, private GCS, IAM, Secret Manager, and Cloud Run declaratively. |
| **Trade-offs & Upgrade Path** | Introduces a 2-step bootstrap (`provision_express.sh` then `make tf-apply`) instead of a single `terraform apply`, but achieves zero Terraform state drift and immediate reproducibility. Once `hashicorp/google-beta` ships `express_config`, the cluster can be imported directly into Terraform state. |

### ADR-03: Single Unified Multimodal Embedding Model (`gemini-embedding-2`, 768-d) with ScaNN `SQ8` (Multimodal + Visual) in `us-west1`

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Maintaining separate text-only and multimodal embedding models doubles offline embedding pipelines, adds a third `VECTOR(768)` column and ScaNN index to AlloyDB Express's 4 GB RAM / 2 GB Free Tier budget, and introduces cross-model embedding drift. Because NovaCart deploys in `us-west1` — geographically close to Vertex AI's `global` endpoint — the latency difference between a regional text model and `gemini-embedding-2` (`global`) is only **~82 ms**. |
| **Decision** | Standardize on **one single Unified Multimodal Embedding Model (`gemini-embedding-2`, 768-d L2-normalized MRL)** powering **ScaNN `SQ8` (Multimodal + Visual)** (`num_leaves = 100`) across two `STORAGE EXTERNAL` `VECTOR(768)` columns in `product_vectors`: `multimodal_embedding` (`[Image+Text]` via `idx_pv_multimodal_scann` for Hybrid Search & Composed Image Retrieval, achieving **`NDCG@10 = 0.9733`**) and `image_embedding` (`[Pure Photo]` via `idx_pv_image_scann` for Visual Search & `< 2 ms` Category Centroids). |
| **Trade-offs & Upgrade Path** | Cuts vector storage and ScaNN index RAM by ~33%, lowers one-time 10k-SKU embedding cost to **`~$1.20 USD`**, and simplifies serving to a single shared vector space with zero model-switching toggles. Keeping `[Image+Text]` separate from `[Pure Photo]` ensures text+image retrieval never dilutes pure photo similarity or visual category centroids. For far-APAC regions where `global` RTT exceeds regional targets by >200 ms, the schema remains model-agnostic and can plug in a regional text adapter without changing SQL templates. |

### ADR-04: Direct Iceberg Access (`USING iceberg`) for 250k Historical Orders & 50k Customer Reviews

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Loading hundreds of thousands of analytical orders and verbose customer reviews directly into operational AlloyDB heap tables inflates local storage toward the Express 2 GB Free Tier / 20 GB cap and forces ETL pipelines to keep lakehouse analytics synchronized. |
| **Decision** | Write 250,000 orders and 50,000 customer reviews as partitioned **Apache Iceberg v2** Parquet datasets in private GCS (`<YOUR_BUCKET_NAME>/iceberg/warehouse/`) and query them directly from AlloyDB Express via `USING iceberg` external tables accelerated by the fixed 400 MB Columnar Engine. |
| **Trade-offs & Upgrade Path** | Cold GCS Parquet reads add ~50–150 ms compared to local SSD heap scans, mitigated by Iceberg partition pruning and the 400 MB Columnar Engine cache. Keeps AlloyDB operational storage at **0 B** for analytical history while enabling native SQL joins with live catalog and AI Functions. |

### ADR-05: Zero-Cost Pluggable Cache (`InMemoryCache` Default) vs. Always-On Memorystore for Valkey

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | An always-on Memorystore for Valkey cluster adds ~$0.08–$0.11/hr continuously and breaks the true `$0/hr` idle cost goal of an AlloyDB Express scale-to-zero architecture. |
| **Decision** | Implement a clean `CacheProvider` interface in `src/backend/` defaulting to bounded TTL `InMemoryCache` inside Cloud Run (supporting head-query caching and `< 10 ms` deep pagination while warm), with an optional `ValkeyCacheProvider` adapter configurable via environment variables for multi-instance production deployments. |
| **Trade-offs & Upgrade Path** | Cache state is instance-local and clears when Cloud Run scales to zero, which is ideal for a `$0/hr` Express stack. Switching to Memorystore for Valkey in production requires zero route or business-logic changes. |

### ADR-06: HOT-Update Table Isolation (`product_live_signals` Separate from Catalog & Vectors)

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Flash-sale inventory decrements, view counters, and promotional price toggles generate high-frequency `UPDATE` traffic. Updating columns on the same table that holds `VECTOR(768)` or BM25 indexes forces non-HOT tuple re-indexing, rapid dead-tuple bloat, and autovacuum pressure on a 1-vCPU Express instance. |
| **Decision** | Isolate all volatile merchandising fields (`stock_qty`, `is_in_stock`, `promo_price_usd`, `flash_sale_active`, `view_count_1h`) into `product_live_signals` with `fillfactor = 80` and zero vector/text indexes, joined by primary key `sku_id`. |
| **Trade-offs & Upgrade Path** | Adds one lightweight PK hash/nested-loop join per query (`< 1 ms`), completely eliminating vector/BM25 index churn during flash-sale bursts and keeping Express disk usage predictable. |

### ADR-07: In-SQL Smart-Batched AI Functions with `< 200 ms` `429` Circuit Breaker

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Evaluating semantic predicates (`ai.if()`) or summarizing reviews (`ai.agg_summarize()`) row-by-row from application code creates N+1 network roundtrips, excessive LLM API latency, and fragile error handling when Vertex AI throttles (`HTTP 429`). |
| **Decision** | Execute `ai.if()` (with Smart Batching enabled by default and toggleable in X-Ray), `ai.rank()`, `ai.classify()`, `ai.extract()`, `ai.analyze_sentiment()`, `ai.agg_summarize()`, and `ai.generate()` directly inside PostgreSQL 18 CTEs over bounded ScaNN/BM25 top-K candidate pools (`K <= 40`), wrapped by a backend `< 200 ms` circuit breaker that falls back cleanly to RRF ordering on quota exhaustion. |
| **Trade-offs & Upgrade Path** | Constrains per-query LLM token spend and exposes transparent A/B latency telemetry in X-Ray. Candidate pool size `K` is policy-driven via `intent_router_policies` and tunable without redeployment. |

### ADR-08: Scale-to-Zero Connection Hygiene & Healthcheck Separation

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Persistent application connection pools (`min_size >= 1`) or periodic liveness probes that run `SELECT 1` against PostgreSQL prevent AlloyDB Express from ever reaching zero active connections, silently defeating the 15-minute auto-pause feature. |
| **Decision** | Configure `psycopg` v3 async connection pools with `min_size = 0`, aggressive idle connection eviction (`max_idle = 120s`), and `prepare_threshold = None` (preventing prepared-statement collisions across pooled sessions). Expose `/health` as a zero-DB readiness endpoint and reserve `/health?deep=true` for explicit operator diagnostics. |
| **Trade-offs & Upgrade Path** | First request after 15 minutes idle pays a single `< 2 s` AlloyDB Express cold wake-up plus TCP/mTLS handshake; backend implements transparent single-retry backoff on transient wake-up reset so users never observe a 500 error. |

### ADR-09: Zero-Trust Dual-Mode Frontend Auth & Pure PSC Private Data Plane

| Attribute | Decision Detail |
| --- | --- |
| **Status** | Accepted |
| **Context** | Enterprise GCP organizations frequently enforce Domain Restricted Sharing (`iam.allowedPolicyMemberDomains`), blocking public `allUsers` Cloud Run invokers, while public hackathon reviewers may require standalone demo login access on projects that allow public frontend ingress. |
| **Decision** | Support Terraform-configurable `frontend_auth_mode` (`"iap"` default using Cloud Run Built-in IAP with zero `allUsers`, or `"app_login"` using fail-closed middleware with `scrypt` hashes in Secret Manager). Keep FastAPI backend strictly private (`roles/run.invoker` granted only to `sa-frontend`), GCS private (`UBLA` + `PAP=enforced`), and AlloyDB Express strictly private via Pure PSC + IAM authentication. |
| **Trade-offs & Upgrade Path** | Adds a thin Next.js server-side OIDC proxy and cached `/api/images/[...key]` proxy, ensuring zero credentials or private bucket URLs ever leak to the browser. |

---

## 5. Cost Estimate (USD)

All costs are estimated in **USD (`$`)** for a single hackathon/reference environment using AlloyDB Express Preview pricing and Free Tier allowances.

| Cost Category | Component | Estimated Cost (USD) | Notes |
| --- | --- | --- | --- |
| **Idle Ongoing Cost** | AlloyDB Express PG18 (Auto-Paused >15m) | **`$0.00/hr`** | Compute billing pauses to `$0` after 15 minutes of zero connections. |
| **Idle Ongoing Cost** | Cloud Run (Frontend + Private Backend) | **`$0.00/hr`** | Configured with `min_instances = 0` scale-to-zero. |
| **Idle Ongoing Cost** | Cache Tier (`InMemoryCache` Default) | **`$0.00/hr`** | Eliminates ~$0.08–$0.11/hr always-on Memorystore Valkey cost. |
| **Idle Ongoing Cost** | Private GCS (~650 MB 10k JPEGs + 45 MB Iceberg Parquet + Staging) | **`~$0.02/month`** | Standard GCS regional storage (`$0.020/GB-month`); negligible. |
| **Active Monthly Free Tier** | AlloyDB Express Free Tier Allowance | **`$0.00/month`** (within allowance) | Includes **50 Compute Units (CU)/month** and **2 GB/month** storage free. NovaCart uses **`194.4 MB`** (**`9.5%`** of Free Tier storage; **`0.95%`** of 20 GB cap). Beyond 50 CU/month, active 1-vCPU Express usage bills only while unpaused. |
| **One-Time 10k Dataset Prep** | Vertex AI Unified Embeddings (`gemini-embedding-2`, 768-d) | **`~$1.20 USD`** one-time | Single unified multimodal embedding pass; pre-embedded vectors are persisted in GCS `staging/v1/` Parquet so subsequent DB rebuilds cost **`$0.00`** in re-embedding spend. |
| **Interactive Demo Queries** | Vertex AI (`ai.if()` Smart Batched, `ai.rank()`, `ai.agg_summarize()`, online query embed) | **`< $0.05` per 100 queries** | Selective Gating skips `ai.rank()` on exact SKU/brand queries; single `gemini-embedding-2` model handles text and CIR cleanly. |

> **Total Expected Monthly Run Rate (Hackathon / Reference Demo):** **`< $1.00/month`** ongoing after the one-time **`~$1.20 USD`** 10k-SKU dataset preparation, with **`$0.00/hr`** idle compute cost.
