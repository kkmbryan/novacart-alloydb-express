# NovaCart — Hackathon Use Cases Specification (UC-01 through UC-12)

> **Scope:** 10,000 English SKUs (9,800 stratified Amazon Berkeley Objects studio products + 200 curated NovaCart hero SKUs), 250,000 GCS Apache Iceberg v2 historical orders, 50,000 GCS Apache Iceberg v2 customer reviews, strictly **English** and **USD (`$`)** pricing.

---

## 1. Hackathon Category Traceability Matrix

| Use Case | Title | AI Search | AI Functions | Direct Iceberg Access | Best Combo | Primary AlloyDB Express Capabilities |
| --- | --- | :---: | :---: | :---: | :---: | --- |
| **UC-01** | Hybrid Semantic + BM25 Search with ScaNN Inline Filtering | Primary | — | — | Supporting | `alloydb_scann` (`SQ8` inline filter), `pg_textsearch` BM25, RRF, Aho-Corasick Intent Router |
| **UC-02** | Visual & Composed Image Retrieval (CIR) via Unified `gemini-embedding-2` | Primary | — | — | Supporting | Single unified `gemini-embedding-2` (768-d) ScaNN `SQ8` (Multimodal + Visual): `multimodal_embedding` (`[Image+Text]`, `NDCG@10 = 0.9733`) & `image_embedding` (`[Pure Photo]`), `category_centroids` (`< 2 ms`) |
| **UC-03** | Exact Brand, Typo-Tolerant & SKU Search with Selective Gating | Primary | Supporting | — | — | Built-in `pg_trgm` (`idx_pc_trgm`, zero custom flag), `brand_dictionary`, `intent_router_policies` selective `ai.rank()` bypass |
| **UC-04** | Smart-Batched `ai.if()` Semantic Predicate Filtering (A/B Toggle) | Supporting | Primary | — | Supporting | `google_ml_integration` `ai.if()` with Smart Batching ON vs. OFF latency & RPC telemetry |
| **UC-05** | In-SQL `ai.rank()` Semantic Reranking & `< 200 ms` `429` Circuit Breaker | Supporting | Primary | — | — | `ai.rank()` (`semantic-ranker-fast-005`), Chaos Mode `429` fault injection, zero-5xx fallback |
| **UC-06** | Dynamic In-SQL Enrichment (`ai.classify()`, `ai.extract()`, `ai.generate()`) | — | Primary | — | — | `ai.classify()`, `ai.extract()`, `ai.generate()` executing inside PostgreSQL 18 SQL |
| **UC-07** | Zero-ETL Historical Sales Analytics over 250k GCS Iceberg Orders | — | — | Primary | Supporting | `USING iceberg` (`iceberg_order_history`, 0 B DB disk), 400 MB Columnar Engine, live OLTP join |
| **UC-08** | Iceberg Review Sentiment (`ai.analyze_sentiment()`) & `ai.agg_summarize()` | — | Primary | Primary | Supporting | `iceberg_customer_reviews` + `ai.analyze_sentiment()` + `ai.agg_summarize()` in single SQL |
| **UC-09** | Demand Forecasting Probe (`ai.forecast()`) over Iceberg Order Series | — | Primary | Primary | — | `iceberg_order_history` daily rollup + `ai.forecast()` probe (with Friction Log telemetry) |
| **UC-10** | **Flagship Best Combo:** Unified Search + Stock + Iceberg + Smart-Batched `ai.if()` + `ai.agg_summarize()` | Primary | Primary | Primary | **Primary** | Single composite SQL CTE combining all 4 NovaCart pillars in one database roundtrip |
| **UC-11** | Flash-Sale HOT-Update Stock Isolation & Zero-Churn Vector Serving | Supporting | — | Supporting | **Primary** | `product_live_signals` HOT updates (`n_tup_hot_upd`), zero `product_vectors` write amplification |
| **UC-12** | Express Scale-to-Zero Auto-Pause, `< 2 s` Cold Wake-Up & Recall Audit | Supporting | — | — | **Primary** | 15-min auto-pause (`$0/hr`), `< 2 s` resume, `/health` isolation, `evaluate_query_recall()` |

---

## 2. Detailed Use Case Specifications

### UC-01 — Hybrid Semantic + BM25 Search with ScaNN Inline Filtering
- **Category:** AI Search
- **Sample Query (English / USD):** `"noise cancelling wireless headphones for long flights under $200"`
- **SQL & Architecture Flow:**
  1. `< 1 ms` Aho-Corasick Intent Router parses `price_max = 200` and `Electronics / Audio` category hint.
  2. Backend embeds query via unified `gemini-embedding-2` (`768`-d L2-normalized).
  3. AlloyDB Express executes a single CTE query combining `alloydb_scann` (`SQ8`, `num_leaves = 100`) with **inline predicate filtering** (`price_usd <= 200`) on `product_vectors.multimodal_embedding` and `pg_textsearch` BM25 lexical scoring on `product_catalog`, fused via Reciprocal Rank Fusion (RRF).
- **Expected Storefront Output:** Top 20 relevant noise-cancelling headphones strictly priced `<= $200.00`, displaying USD price, studio image (served via `/api/images/[...key]`), stock badge, and match reason.
- **Expected Architect X-Ray Drawer Output:**
  - `EXPLAIN ANALYZE` plan confirming `Index Scan using idx_pv_multimodal_scann` with inline filter (zero post-filter recall starvation).
  - Separate timings for Intent Router (`< 1 ms`), Unified `gemini-embedding-2` Embedding RTT, ScaNN ANN (`5.14 ms` vs. `58.31 ms` exact = `11.3x` speedup), English BM25 (`31.9 ms`), and GA `pg_trgm` (`15.96 ms`).
- **Pass / Fail Criteria:**
  - `PASS` if 100% of returned SKUs have `price_usd <= 200.00`, top-5 results are semantically relevant headphones, and `EXPLAIN ANALYZE` verifies ScaNN index scan.

---

### UC-02 — Visual & Composed Image Retrieval (CIR) via Unified `gemini-embedding-2`
- **Category:** AI Search
- **Sample Query (English / USD):** Upload reference photo of a **minimalist walnut desk lamp** + refinement text `"matte black brushed metal under $120"`
- **SQL & Architecture Flow:**
  1. Backend invokes unified `gemini-embedding-2` (`768`-d L2-normalized) to produce a composed multimodal query vector in the exact same shared vector space as text queries.
  2. `< 2 ms` pre-query against `category_centroids` narrows candidate space to `Lighting & Home Decor`.
  3. **ScaNN `SQ8` (Multimodal + Visual)** (`num_leaves = 100`) search against `product_vectors.multimodal_embedding` (`[Image+Text]` for Hybrid Search & Composed Image Retrieval, `NDCG@10 = 0.9733`) and `product_vectors.image_embedding` (`[Pure Photo]` for Visual Search & `< 2 ms` Category Centroids) with inline `price_usd <= 120`.
- **Expected Storefront Output:** Visually similar desk lamps shifted toward matte-black brushed metal aesthetics, strictly `<= $120.00`.
- **Expected Architect X-Ray Drawer Output:**
  - Centroid routing category + distance score (`< 2 ms`).
  - Active embedding provider (`gemini-embedding-2`, 768-d unified space) and ScaNN index used (`idx_pv_multimodal_scann` / `idx_pv_image_scann`).
- **Pass / Fail Criteria:**
  - `PASS` if image+text upload returns `HTTP 200`, all returned items satisfy `price_usd <= 120.00`, and visual/category coherence holds in top-5 results.

---

### UC-03 — Exact Brand, Typo-Tolerant & SKU Search with Selective Gating
- **Category:** AI Search (with AI Functions Selective Gating)
- **Sample Queries (English / USD):**
  - Exact brand/model: `"Sony WH-1000XM5"` or exact SKU `"NC-HERO-0012"`
  - Misspelled query: `"espreso machne under $350"`
- **SQL & Architecture Flow:**
  1. Intent Router matches `brand_dictionary` (`Sony`) or exact SKU pattern (`NC-HERO-*`), applying `intent_router_policies` **Selective Gating** (`enable_rerank = false` for exact SKU/high-confidence brand hits).
  2. For typos (`espreso machne`), PostgreSQL built-in `pg_trgm` trigram similarity (`idx_pc_trgm`, zero custom AlloyDB flag required) and `multimodal_embedding` vector fallback recover exact espresso machine candidates.
- **Expected Storefront Output:** Exact product pinned at position `#1` for SKU/brand queries; clean espresso machine results `<= $350.00` despite spelling errors.
- **Expected Architect X-Ray Drawer Output:**
  - Intent Router decision badge (`EXACT_SKU` / `BRAND_EXACT` / `FUZZY_RECOVERY`).
  - Explicit indicator: `ai.rank() SKIPPED by Selective Gating (Saved ~120 ms & LLM call)`.
- **Pass / Fail Criteria:**
  - `PASS` if exact SKU query hits position `#1` with `ai.rank()` bypassed (`0` ranker calls) and typo query returns `>= 5` valid espresso machines under `$350.00`.

---

### UC-04 — Smart-Batched `ai.if()` Semantic Predicate Filtering (Live Batching A/B Toggle)
- **Category:** AI Functions
- **Sample Query (English / USD):** `"compact kitchen gadgets safe for college dorm rooms under $75"`
- **SQL & Architecture Flow:**
  1. Hybrid ScaNN + BM25 retrieves top-30 compact kitchen products `<= $75.00` (which may include high-wattage open-coil hot plates or bulky appliances).
  2. In-SQL `ai.if()` evaluates a semantic safety/suitability predicate (*"Is this product compact, low-risk, and appropriate for a typical college dorm room with no open-flame or exposed heating coils?"*).
  3. X-Ray toggle switches **Smart Batching ON** (batched LLM inference inside AlloyDB AI Functions) vs. **Smart Batching OFF** (row-by-row evaluation) on the exact same candidate pool.
- **Expected Storefront Output:** Dorm-safe items (electric kettle with auto-shutoff, mini waffle maker, insulated French press, compact rice cooker `<= $75.00`), filtering out unsuitable open-coil/oversized appliances.
- **Expected Architect X-Ray Drawer Output:**
  - Side-by-side comparison metrics: Candidate count (`30`), Passed count, SQL Wall-Clock Latency (Batched vs. Unbatched), Speedup Multiplier, and Estimated LLM RPC Calls Saved.
- **Pass / Fail Criteria:**
  - `PASS` if both Smart Batching ON and OFF return consistent filtered SKUs (`price_usd <= 75.00`) and Smart Batching ON demonstrates measurable latency and RPC reduction over row-by-row execution.

---

### UC-05 — In-SQL `ai.rank()` Semantic Reranking & `< 200 ms` `429` Circuit Breaker
- **Category:** AI Functions
- **Sample Query (English / USD):** `"ergonomic lumbar support office chair for tall people under $350"`
- **SQL & Architecture Flow:**
  1. **Normal Mode:** Top-30 RRF candidates are reranked directly inside SQL via `ai.rank()` (`semantic-ranker-fast-005`), lifting genuinely tall-frame ergonomic chairs to top-5.
  2. **Chaos Mode (`429` Simulation Toggle in X-Ray):** Injects simulated Vertex AI quota exhaustion (`HTTP 429`); backend circuit breaker trips in `< 200 ms` and serves deterministic Hybrid RRF results seamlessly.
- **Expected Storefront Output:** High-precision ergonomic chairs `<= $350.00` in normal mode; zero error screen in Chaos Mode with subtle "Fast Fallback Active" banner in X-Ray.
- **Expected Architect X-Ray Drawer Output:**
  - Pre-rerank vs. post-rerank rank shift delta (`+4`, `-2`, etc.) for top-10 SKUs.
  - Under Chaos Mode: `Circuit Breaker: OPEN`, fallback trigger time `< 200 ms`, `HTTP 200` status (`0%` 5xx).
- **Pass / Fail Criteria:**
  - `PASS` if normal mode shows non-zero `ai.rank()` score deltas and Chaos Mode returns `HTTP 200` with valid products and circuit-breaker overhead `< 200 ms`.

---

### UC-06 — Dynamic In-SQL Merchandising Enrichment (`ai.classify()`, `ai.extract()`, `ai.generate()`)
- **Category:** AI Functions
- **Sample Trigger (English / USD):** Merchandising Workbench / Product Detail X-Ray inspection on hero SKU (e.g., `"HydroPeak 20oz Vacuum Insulated Stainless Steel Travel Mug — $29.95"`) or pasted raw vendor product blurb.
- **SQL & Architecture Flow:**
  - Executes a single PostgreSQL 18 statement invoking:
    - `ai.classify()` -> assigns merchandising occasion tags (`["Commute", "Outdoor", "Giftable", "Office"]`)
    - `ai.extract()` -> parses structured specs (`capacity: 20oz`, `material: stainless steel`, `care: dishwasher safe`, `bpa_free: true`)
    - `ai.generate()` -> writes a concise 1-sentence buyer value pitch grounded strictly in catalog columns.
- **Expected Storefront Output:** Clean structured spec pills, occasion badges, and "Why Shoppers Love It" 1-sentence summary on the product detail view.
- **Expected Architect X-Ray Drawer Output:** Exact SQL query executed, raw structured outputs from all three AI Functions, and per-function execution latency.
- **Pass / Fail Criteria:**
  - `PASS` if all three functions (`ai.classify()`, `ai.extract()`, `ai.generate()`) execute inside PostgreSQL 18 and return non-empty, schema-valid JSON/text without external Python LLM glue code.

---

### UC-07 — Zero-ETL Historical Sales Analytics over 250,000 GCS Iceberg Orders
- **Category:** Direct Iceberg Access
- **Sample Query (English / USD):** Merchandising Insights tab: `"Top-selling Home & Kitchen products over the last 90 days with revenue > $5,000 and return rate < 5%"`
- **SQL & Architecture Flow:**
  - Queries GCS Apache Iceberg v2 table `iceberg_order_history` (`USING iceberg`, 250,000 rows, **0 B AlloyDB local storage**) joined directly with operational `product_catalog` and `product_live_signals`.
  - Leverages AlloyDB Express's fixed **400 MB Columnar Engine** to accelerate columnar scan, aggregation (`SUM(quantity * unit_price_usd)`), and return-rate ratio calculation.
- **Expected Storefront Output:** Ranked merchandising leaderboard table showing SKU, USD price, 90-day units sold, 90-day gross USD revenue, return rate `%`, and live stock status.
- **Expected Architect X-Ray Drawer Output:**
  - `EXPLAIN (ANALYZE, BUFFERS)` verifying Iceberg foreign/table scan + Columnar Engine acceleration metrics.
  - Storage Proof badge: `iceberg_order_history local DB size: 0 B | GCS Parquet rows scanned: 250,000`.
- **Pass / Fail Criteria:**
  - `PASS` if query returns accurate aggregated USD revenue and return rates (`< 5%`) across 250k Iceberg rows with `0 B` AlloyDB table storage confirmed by `pg_relation_size()`.

---

### UC-08 — Iceberg Review Sentiment (`ai.analyze_sentiment()`) & Consensus Synthesis (`ai.agg_summarize()`)
- **Category:** Direct Iceberg Access + AI Functions
- **Sample Query (English / USD):** Product Detail Page "Verified Buyer Review Intelligence" for hero espresso machine (`$349.00`) or noise-cancelling headphones (`$179.99`).
- **SQL & Architecture Flow:**
  - Filters verified customer reviews for `sku_id` from GCS Apache Iceberg v2 table `iceberg_customer_reviews` (50,000 rows total, 0 B local disk).
  - Applies `ai.analyze_sentiment()` to compute positive/neutral/negative sentiment distribution across recent reviews and `ai.agg_summarize()` to synthesize a single grounded Pros / Cons buyer verdict in SQL.
- **Expected Storefront Output:** Sentiment breakdown bar (`84% Positive / 10% Neutral / 6% Negative`), total verified review count, and a crisp 2–3 sentence AI-synthesized Pros & Cons consensus card.
- **Expected Architect X-Ray Drawer Output:** Exact SQL joining `iceberg_customer_reviews` with `ai.analyze_sentiment()` and `ai.agg_summarize()`, Iceberg scan latency, and review rows aggregated.
- **Pass / Fail Criteria:**
  - `PASS` if sentiment percentages sum to `100%`, `ai.agg_summarize()` returns a coherent summary grounded in actual Iceberg reviews for that SKU, and zero review rows reside in local AlloyDB heap tables.

---

### UC-09 — Demand Forecasting Probe (`ai.forecast()`) over Iceberg Daily Order Time Series
- **Category:** Direct Iceberg Access + AI Functions
- **Sample Query (English / USD):** Merchandising Planner: `"Forecast next 30-day unit demand for Coffee & Espresso hero SKUs"`
- **SQL & Architecture Flow:**
  - Aggregates historical daily unit demand from `iceberg_order_history` over the trailing 180 days.
  - Invokes `ai.forecast()` directly inside AlloyDB Express PostgreSQL 18 to project 30-day forward demand and confidence intervals (`lower_bound`, `upper_bound`), comparing predicted demand against `product_live_signals.stock_qty` to flag reorder alerts.
  - *Graceful Preview Probe Behavior:* If `ai.forecast()` encounters an Express Preview feature/flag limitation during live execution, the backend captures the exact PostgreSQL error into X-Ray + Friction Log and transparently switches to an in-SQL seasonal moving-average baseline so the planner UI stays functional.
- **Expected Storefront Output:** 30-day forecast chart (historical daily Iceberg actuals + 30-day projected band) and USD restock recommendation badge.
- **Expected Architect X-Ray Drawer Output:** Probe status (`NATIVE_AI_FORECAST` or `PREVIEW_FALLBACK_LOGGED`), exact SQL statement, historical Iceberg rows aggregated, and predicted stockout date.
- **Pass / Fail Criteria:**
  - `PASS` if 30-day forecast series and restock risk are computed end-to-end from GCS Iceberg order history, with native `ai.forecast()` telemetry (or verified Friction Log entry if gated in Express Preview).

---

### UC-10 — Flagship Best Combo: Unified Search + Live Stock + Iceberg Sales/Reviews + Smart-Batched `ai.if()` + `ai.agg_summarize()`
- **Category:** **Best Combo** (AI Search + AI Functions + Direct Iceberg Access + OLTP)
- **Sample Query (English / USD):** `"quiet espresso machine under $400 with strong durability reviews and trending 30-day sales"`
- **SQL & Architecture Flow (Single Composite PostgreSQL 18 Statement):**
  1. **CTE 1 (AI Search):** Hybrid `alloydb_scann` (`SQ8` inline `price_usd <= 400`) + `pg_textsearch` BM25 RRF produces top-25 espresso candidates.
  2. **CTE 2 (Live OLTP):** Joins `product_live_signals` requiring `is_in_stock = true` and surfacing active `promo_price_usd`.
  3. **CTE 3 (Direct Iceberg Access):** Aggregates 30-day order velocity and return rate from GCS `iceberg_order_history` (400 MB Columnar Engine) and fetches recent verified reviews from GCS `iceberg_customer_reviews`.
  4. **CTE 4 (Smart-Batched AI Functions):** Runs Smart-Batched `ai.if()` to verify quiet operation and durability signals across candidates + `ai.rank()` for final relevance ordering.
  5. **CTE 5 (In-SQL Synthesis):** Invokes `ai.agg_summarize()` over top-5 winning SKUs' Iceberg reviews to attach a buyer-facing durability & noise verdict in the very same result set.
- **Expected Storefront Output:** Top-5 in-stock quiet espresso machines `<= $400.00`, each enriched with live inventory count, "Trending: N sold in 30d" Iceberg badge, Smart-Batched `ai.if()` verification checkmark, and a 2-sentence AI-summarized durability verdict from verified reviews.
- **Expected Architect X-Ray Drawer Output:**
  - Unified pipeline breakdown bar: Intent Router (`< 1 ms`), Query Embed, Single Composite SQL total time, ScaNN inline filter confirmation, Iceberg rows scanned (`0 B` local disk), Smart-Batched `ai.if()` calls saved, and `ai.agg_summarize()` count.
  - Expandable formatted SQL & `EXPLAIN ANALYZE` tree proving all 4 workloads ran inside one AlloyDB Express query.
- **Pass / Fail Criteria:**
  - `PASS` if a single SQL execution returns `>= 3` in-stock espresso machines `<= $400.00` populated with real Iceberg 30-day sales counts, Smart-Batched `ai.if()` pass flags, and non-empty `ai.agg_summarize()` buyer verdicts.

---

### UC-11 — Flash-Sale HOT-Update Stock Isolation & Zero-Churn Vector Serving
- **Category:** Best Combo (OLTP Resiliency + Vector Search)
- **Sample Trigger (English / USD):** Click **"Simulate Flash Sale Burst (500 Updates)"** in X-Ray on hero SKU (`$199.00` -> `$149.00` promo price, rapidly decrementing `stock_qty`) while concurrently running hybrid search and Iceberg analytics queries.
- **SQL & Architecture Flow:**
  - Burst updates target only `product_live_signals` (`fillfactor = 80`, zero vector/BM25 indexes).
  - Diagnostics query inspects `pg_stat_user_tables` deltas (`n_tup_upd`, `n_tup_hot_upd`) on `product_live_signals` vs. `product_vectors` (`0` writes).
- **Expected Storefront Output:** Live promo badge (`$149.00` — Save `$50.00`) and real-time remaining stock counter immediately reflected on search cards without search latency degradation; automated reset restores original stock/price cleanly.
- **Expected Architect X-Ray Drawer Output:**
  - `product_live_signals` HOT-update ratio (`>= 90%`).
  - `product_vectors` write count = `0` (proving zero ScaNN index churn).
  - Total DB storage delta `< 1 MB`.
- **Pass / Fail Criteria:**
  - `PASS` if 500 concurrent stock/price updates achieve `>= 90%` HOT-update efficiency on `product_live_signals`, `0` tuple updates on `product_vectors`, and `0` failed search requests.

---

### UC-12 — AlloyDB Express Scale-to-Zero Auto-Pause, `< 2 s` Cold Wake-Up & Recall Audit
- **Category:** Best Combo (Cloud-Native Lifecycle & Vector Quality)
- **Sample Trigger (English / USD):**
  1. Leave system idle for `>= 15 minutes` (with `/health` liveness probes active) until AlloyDB Express pauses compute (`$0/hr`).
  2. Issue fresh search query `"lightweight waterproof hiking backpack under $150"` and run X-Ray **"Verify ScaNN Recall@50"** audit (`evaluate_query_recall()`).
- **SQL & Architecture Flow:**
  - Verifies `/health` returns `HTTP 200` without opening PostgreSQL connections (`active_connections = 0` during idle).
  - First query wakes AlloyDB Express automatically, logs exact cold-resume latency, and executes hybrid search cleanly.
  - `evaluate_query_recall()` compares ScaNN `SQ8` approximate nearest neighbors against exact brute-force vector scan on the 10,000-SKU corpus.
- **Expected Storefront Output:** First post-idle search succeeds transparently (`HTTP 200`, zero user error) with relevant hiking backpacks `<= $150.00`; X-Ray Recall panel displays live `Recall@50` score.
- **Expected Architect X-Ray Drawer Output:**
  - Express Lifecycle Card: Idle Auto-Pause status (`PAUSED -> RESUMED`), measured cold wake-up time (target `< 2,000 ms` DB resume), current DB footprint (`194.4 MB / 20,480 MB` = `0.95%` of 20 GB cap; `9.5%` of 2 GB Free Tier), and live `Recall@50 = 100.0%` (`5.14 ms` ANN vs. `58.31 ms` exact = `11.3x` speedup).
- **Pass / Fail Criteria:**
  - `PASS` if idle cluster reaches paused state (`$0/hr`) despite active Cloud Run healthchecks, wakes automatically on the next storefront request with `0` HTTP 5xx errors, stays `< 500 MB` total DB footprint, and achieves `Recall@50 >= 0.95`.
