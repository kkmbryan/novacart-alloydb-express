# NovaCart Database Layer — AlloyDB Express (PostgreSQL 18)

> **Engine:** AlloyDB Express (`POSTGRES_18`, 1–2 vCPU / 4–8 GB RAM, 20 GB storage cap, 400 MB fixed Columnar Engine, 15-min auto-pause -> `$0/hr` idle)
> **Corpus:** 10,000 English SKUs (USD `$`) + 250,000 GCS Apache Iceberg v2 historical orders + 50,000 GCS Apache Iceberg v2 customer reviews
> **Target Footprint:** `< 400 MB` local operational disk (`~280 MB` nominal, fitting comfortably inside the 2 GB/month Free Tier; **0 B** AlloyDB disk for Iceberg datasets)

---

## 1. Directory Layout

```text
db/
├── ddl/
│   ├── 01_extensions.sql           # vector, alloydb_scann, pg_trgm, pg_textsearch, google_ml_integration
│   ├── 02_schema.sql               # Vertical 3-table OLTP schema (Multimodal + Visual VECTOR 768), centroids, Intent Router
│   ├── 03_indexes.sql              # Post-load ScaNN SQ8 (Multimodal + Visual, num_leaves=100), BM25, pg_trgm, GIN, B-trees
│   └── 04_iceberg_tables.sql       # Parameterized USING iceberg registration (opt-in columnar preload)
├── grants/
│   └── 05_grants.sql               # Dynamic project-portable least-privilege IAM DB grants
├── seed/
│   └── 06_intent_router_seed.sql   # Idempotent English + USD Intent Router policies & CIR vocabulary
└── queries/
    ├── hybrid_search_ga.sql            # UC-01 / UC-03: ScaNN + English tsvector + pg_trgm RRF
    ├── hybrid_search_bm25.sql          # UC-01: ScaNN + native pg_textsearch BM25 RRF
    ├── visual_cir_search.sql           # UC-02: <2 ms centroid routing + Dual-Track CIR + visual search
    ├── ai_rank_rerank.sql              # UC-05: In-SQL ai.rank() + <200 ms HTTP 429 Circuit Breaker
    ├── ai_semantic_filter_if.sql       # UC-04: Smart-Batched ai.if() ON vs. OFF A/B toggle
    ├── iceberg_product_analytics.sql   # UC-07: Live OLTP JOIN 250k GCS Iceberg orders
    ├── iceberg_review_ai_pulse.sql     # UC-08: ai.analyze_sentiment() + ai.agg_summarize() over Iceberg
    ├── iceberg_merchandising_radar.sql # UC-07 / UC-09 / UC-11: Low-stock radar + ai.forecast() probe + fallback
    ├── ai_catalog_studio.sql           # UC-06: ai.classify(), ai.extract(), ai.generate() + live SKU onboarding
    ├── ai_smart_compare.sql            # UC-06 / UC-07: Grounded multi-SKU ai.generate() + Iceberg return rate
    ├── ultimate_combo_query.sql        # UC-10: Flagship Best Combo single-SQL query uniting all 4 pillars
    ├── evaluate_recall.sql             # UC-12: Native evaluate_query_recall() Recall@50 >= 95% audit
    └── express_telemetry.sql           # UC-07 / UC-11 / UC-12: Storage, Columnar Engine, HOT & connection audit
```

---

## 2. Exact Execution Order

All scripts are **100% project-portable** with zero hardcoded GCP project IDs, bucket names, or IAM emails.

Run as `alloydbsuperuser` (e.g., `sa-novacart-pipeline@<YOUR_GCP_PROJECT_ID>.iam` or an admin IAM user) connected to database `novacart_search`:

```bash
# 1. Enable extensions & defensive database-level AI GUCs
psql -v ON_ERROR_STOP=1 -f db/ddl/01_extensions.sql

# 2. Create vertically isolated 3-table schema, centroids, Intent Router tables & view
psql -v ON_ERROR_STOP=1 -f db/ddl/02_schema.sql

# 3. Bulk load 10,000 English SKUs via COPY BINARY (Phase 2B data_pipeline)
#    Tables loaded: brand_dictionary, product_catalog (omit generated search_tsv),
#                   product_vectors, product_live_signals, category_centroids

# 4. Seed English + USD Intent Router policies & CIR vocabulary (idempotent)
psql -v ON_ERROR_STOP=1 -f db/seed/06_intent_router_seed.sql

# 5. Build ScaNN SQ8 (Multimodal + Visual, num_leaves=100), BM25, pg_trgm, GIN & B-tree indexes + ANALYZE
#    CRITICAL: Run STRICTLY AFTER COPY BINARY so ScaNN Voronoi centroids train on 10k vectors!
psql -v ON_ERROR_STOP=1 -f db/ddl/03_indexes.sql

# 6. Register Direct Iceberg Access tables (0 B local disk; streams via Columnar Engine without 1-vCPU preload)
psql -v ON_ERROR_STOP=1 \
  -c "SET app.iceberg_warehouse_uri = 'gs://<YOUR_BUCKET_NAME>/iceberg/warehouse';" \
  -f db/ddl/04_iceberg_tables.sql
#    (Optional >= 2 vCPU opt-in preload: add -c "SET app.iceberg_preload_columnar = 'true';")

# 7. Apply dynamic least-privilege IAM grants to sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam
#    (Auto-discovers uniquely matching `sa-novacart-backend@%` if app.backend_iam_user is unset)
psql -v ON_ERROR_STOP=1 \
  -c "SET app.backend_iam_user = 'sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam';" \
  -f db/grants/05_grants.sql

# 8. Verify storage footprint, STORAGE EXTERNAL, HOT isolation & Columnar Engine
psql -f db/queries/express_telemetry.sql
```

---

## 3. Vertical 3-Table Isolation & 10,000-SKU ScaNN Tuning

| Table | Role | Churn Profile | Storage / Indexing Strategy |
| --- | --- | --- | --- |
| `product_catalog` | English titles, specs, `search_text_nfkc`, generated English `search_tsv` | Low–Medium | `idx_pc_search_tsv` (GIN), `idx_pc_trgm` (`gin_trgm_ops`), `idx_pc_bm25` (`USING bm25`, `text_config='english'`), B-trees on `l1_category_id`, `brand_id` |
| `product_vectors` | Unified `gemini-embedding-2` `VECTOR(768)` (`multimodal_embedding`, `image_embedding`) + compact co-located filters | Very Low | Both vectors explicitly `STORAGE EXTERNAL` (`attstorage='e'`); 7 co-located B-trees for single-table **ScaNN Inline Filtering**; **ScaNN SQ8 (Multimodal + Visual)** indexes (`num_leaves = 100`) |
| `product_live_signals` | Live USD `price_usd`, `stock_qty`, `stock_status`, `flash_sale_flag`, `biz_score` | Very High | `WITH (fillfactor = 80)` and **ZERO secondary indexes** (PK-only) -> ~100% PostgreSQL HOT updates (`n_tup_hot_upd`) with zero vector/BM25 write amplification |

### 10,000-SKU ScaNN `SQ8` Query-Time Presets (`SET LOCAL` Only)

With `num_leaves = 100` (`~sqrt(10,000)`, ~100 vectors/leaf), configure runtime recall/latency tradeoffs strictly inside transaction blocks using `SET LOCAL` (safe for Managed Connection Pooling — never issue session-level `SET`):

| Preset | `scann.num_leaves_to_search` | `scann.pre_reordering_num_neighbors` | Target Use Case |
| --- | :---: | :---: | --- |
| **Default Balanced (`Recall@50 >= 0.95`)** | `25` | `250` | UC-01, UC-02, UC-04, UC-10 online serving |
| **High Recall (`Recall@50 >= 0.98`)** | `40` | `400` | Precision audits & tight inline-filtered queries |
| **Low-Probe Pareto Baseline** | `4` | `60` | UC-12 `evaluate_query_recall()` latency/recall comparison |

---

## 4. Direct Iceberg Access & 400 MB Columnar Engine

`db/ddl/04_iceberg_tables.sql` maps two private GCS Apache Iceberg v2 tables via PostgreSQL's native `USING iceberg` Table Access Method:

- `iceberg_order_history` (`<warehouse>/order_history`): 250,000 historical USD orders
- `iceberg_customer_reviews` (`<warehouse>/customer_reviews`): 50,000 customer reviews

Prerequisites:
1. Instance flags: `google_columnar_engine.enabled = on` and `google_columnar_engine.enable_iceberg_reads = on`.
2. AlloyDB cluster Service Agent holds `roles/storage.objectViewer` on `<YOUR_BUCKET_NAME>`.
3. **1-vCPU Columnar Streaming Guardrail:** `db/ddl/04_iceberg_tables.sql` skips eager `google_columnar_engine_add(...)` by default because AlloyDB Express already streams/scans `USING iceberg` directly via the Columnar Engine (`~370 ms` on 250k orders), whereas eager preloading of 100k–250k row Iceberg tables can stall a 1-vCPU Express primary. To opt in explicitly (e.g., on `>= 2 vCPU`), pass `SET app.iceberg_preload_columnar = 'true';` before running `04_iceberg_tables.sql`.
4. Confirm `0 B` AlloyDB local storage via `db/queries/express_telemetry.sql` (`pg_total_relation_size()`).

---

## 5. In-SQL AI Functions & Smart Batching Flags

> **Reranker Model Portability:** `db/queries/ai_rank_rerank.sql` (`$4`) and `db/queries/ultimate_combo_query.sql` (`$8`) parameterize the `ai.rank()` `model_id` with a safe default fallback to `'semantic-ranker-fast-004'` (pre-registered in AlloyDB Express PG18 `google_ml.model_info_view`), while allowing explicit override (e.g., `'semantic-ranker-fast-005'` or `'semantic-ranker-default-004'`).

| Instance / Session Flag | Scope | Purpose |
| --- | --- | --- |
| `google_ml_integration.enable_model_support = on` | Instance | Enables AlloyDB AI Vertex AI integration |
| `google_ml_integration.enable_ai_query_engine = on` | Instance / DB | Enables `ai.*` query operators (`ai.rank()`, `ai.if()`, etc.) |
| `google_ml_integration.enable_ai_function_acceleration = on` | Instance / `SET LOCAL` | Controls **Smart Batching** (`ai.if()`, `ai.analyze_sentiment()`, `ai.classify()`, `ai.extract()`). Toggled live `on`/`off` per transaction in UC-04 (`ai_semantic_filter_if.sql`). |
| `google_ml_integration.enable_preview_ai_functions = on` | Instance / `SET LOCAL` | Enables preview functions `ai.classify()` and `ai.extract()` (UC-06) |
| `google_ml_integration.enable_forecasting = on` | Instance / `SET LOCAL` | Required for UC-09 `ai.forecast()` probe (`iceberg_merchandising_radar.sql` includes deterministic SQL seasonal fallback if gated on Express Preview) |

---

## 6. Dynamic Least-Privilege Grants & Connection Pooling Safety

- **Zero-hardcode IAM grant resolution:** `db/grants/05_grants.sql` reads `current_setting('app.backend_iam_user', true)` or uniquely auto-discovers `sa-novacart-backend@%` from `pg_roles`.
- **Least-privilege table matrix:**
  - Read-only `SELECT`: `brand_dictionary`, `category_centroids`, `intent_router_terms`, `intent_router_policies`, `v_intent_router_dictionary`, `iceberg_order_history`, `iceberg_customer_reviews`.
  - `SELECT, INSERT` ONLY: `product_catalog`, `product_vectors` (`INSERT` strictly for the live UC-06 AI Catalog Studio SKU onboarding demo; zero `UPDATE`/`DELETE`/`TRUNCATE`).
  - `SELECT, INSERT, UPDATE` ONLY: `product_live_signals` (`UPDATE` for UC-11 flash-sale HOT updates; `INSERT` for UC-06 onboarding; zero `DELETE`/`TRUNCATE`).
  - Database `CONNECT, TEMPORARY` (required for `evaluate_query_recall()` internal `TEMP TABLE` execution).
  - Zero DDL privileges (`REVOKE CREATE ON SCHEMA public FROM PUBLIC`).
- **Managed Connection Pooling & Scale-to-Zero rules:**
  - Always use `SET LOCAL` inside explicit transactions (`BEGIN READ ONLY; ... COMMIT;`) — never session-level `SET`.
  - Keep application pools at `min_size = 0` with `prepare_threshold = None` and zero-DB `/health` probes so AlloyDB Express cleanly reaches 0 connections and auto-pauses to `$0/hr` after 15 minutes idle.

---

## 7. Use Case Traceability (UC-01 through UC-12)

| UC | Capability | Reference SQL File |
| --- | --- | --- |
| **UC-01** | Hybrid Semantic + BM25 Search with ScaNN Inline Filtering | `db/queries/hybrid_search_bm25.sql`, `db/queries/hybrid_search_ga.sql` |
| **UC-02** | Visual & Composed Image Retrieval (CIR) via Unified `gemini-embedding-2` | `db/queries/visual_cir_search.sql` |
| **UC-03** | Exact Brand, Typo-Tolerant & SKU Search + Selective Gating | `db/queries/hybrid_search_ga.sql`, `db/seed/06_intent_router_seed.sql` |
| **UC-04** | Smart-Batched `ai.if()` Semantic Predicate Filtering (A/B Toggle) | `db/queries/ai_semantic_filter_if.sql` |
| **UC-05** | In-SQL `ai.rank()` Reranking & `< 200 ms` `429` Circuit Breaker | `db/queries/ai_rank_rerank.sql` |
| **UC-06** | Dynamic In-SQL Enrichment (`ai.classify`, `ai.extract`, `ai.generate`) | `db/queries/ai_catalog_studio.sql`, `db/queries/ai_smart_compare.sql` |
| **UC-07** | Zero-ETL Historical Sales Analytics (250k GCS Iceberg Orders) | `db/queries/iceberg_product_analytics.sql`, `db/queries/express_telemetry.sql` |
| **UC-08** | Iceberg Review Sentiment (`ai.analyze_sentiment`) & `ai.agg_summarize` | `db/queries/iceberg_review_ai_pulse.sql` |
| **UC-09** | Demand Forecasting Probe (`ai.forecast`) + SQL Seasonal Fallback | `db/queries/iceberg_merchandising_radar.sql` |
| **UC-10** | **Flagship Best Combo** Single-SQL Composite Query | `db/queries/ultimate_combo_query.sql` |
| **UC-11** | Flash-Sale HOT-Update Isolation & Zero Vector Churn | `db/queries/express_telemetry.sql`, `db/queries/iceberg_merchandising_radar.sql` |
| **UC-12** | Express Auto-Pause Telemetry & Native `evaluate_query_recall()` | `db/queries/evaluate_recall.sql`, `db/queries/express_telemetry.sql` |
