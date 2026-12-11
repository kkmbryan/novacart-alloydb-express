-- =============================================================================
-- NovaCart | Phase 2A — Planner-Safe Hybrid Search (Native BM25 + ScaNN Track)
-- =============================================================================
-- Track:   AlloyDB Express PG18 — alloydb_scann (SQ8 cosine, num_leaves=100) +
--          pg_textsearch native BM25 (`idx_pc_bm25`, text_config='english',
--          k1=1.2, b=0.75)
-- Covers:  UC-01 (Primary Hybrid Semantic + BM25 Search with ScaNN Inline
--          Filtering), UC-03 (Brand/SKU fusion), UC-11 (Live HOT hydration)
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN READ ONLY;
--   SET LOCAL scann.num_leaves_to_search = 25;
--   SET LOCAL scann.pre_reordering_num_neighbors = 250;
--   -- Execute query below --
--   COMMIT;
--
-- PLANNER-SAFE & PG_TEXTSEARCH BM25 RULES:
--   1. NO `WITH q AS MATERIALIZED (...)` parameter CTE (Trap 1 avoided).
--   2. NO `ROW_NUMBER()` inside `vec_topk` OR `bm25_topk` (Trap 2 avoided —
--      LIMIT 150 pushes into BOTH `Custom Scan (ScaNN)` and `bm25` index scan).
--   3. NO cross-table `JOIN` inside `vec_topk` (Trap 3 avoided — single-table
--      co-located B-tree filters on `product_vectors`).
--   4. Parameterized BM25 MUST bind explicitly with
--      `to_bm25query($2::text, 'idx_pc_bm25')` so prepared/parameterized queries
--      resolve corpus IDF statistics cleanly.
--   5. `<@>` returns NEGATIVE BM25 scores (more negative = higher relevance) for
--      PostgreSQL ascending (`ASC`) index scans; outer `lex_ranked` filters
--      `bm25_raw < 0.0` and flips sign to positive `bm25_score`.
--
-- Parameters:
--   $1::vector(768)  — L2-normalized query embedding (Unified gemini-embedding-2, 768-d)
--   $2::text         — NFKC-normalized English query string
--   $3::real         — w_kw  lexical RRF weight from intent_router_policies
--   $4::real         — w_vec vector  RRF weight from intent_router_policies
--   $5::int          — RRF smoothing constant k (default: 60)
--   $6::int          — Final candidate pool limit (e.g., 100 or 200)
--   (Optional dynamically appended filter parameters:
--      l1_category_id SMALLINT, l2_category_id INT, brand_id INT,
--      color_group TEXT, min_price_usd NUMERIC(10,2),
--      max_price_usd NUMERIC(10,2), in_stock_only BOOL)
-- =============================================================================

WITH
-- Branch 1A: Isolated Single-Table ScaNN Top-K Vector Scan (NO WindowAgg, NO JOIN!)
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.multimodal_embedding <=> $1::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        -- [DYNAMIC_VEC_FILTERS] Append strictly when non-NULL for ScaNN Inline Filtering:
        -- AND pv.l1_category_id = $7::smallint
        -- AND pv.l2_category_id = $8::int
        -- AND pv.brand_id       = $9::int
        -- AND pv.color_group    = $10::text
    ORDER BY pv.multimodal_embedding <=> $1::vector(768) ASC
    LIMIT 150
),

-- Branch 1B: Outer Vector Ranking (WindowAgg safely operates over <= 150 rows)
vec_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vec_topk
),

-- Branch 2A: Isolated Single-Table pg_textsearch BM25 Top-K Scan (NO WindowAgg!)
bm25_topk AS (
    SELECT
        pc.product_id,
        (pc.search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25'))::real AS bm25_raw
    FROM product_catalog AS pc
    WHERE TRUE
        -- [DYNAMIC_LEX_FILTERS] Mirror active static filters when non-NULL:
        -- AND pc.l1_category_id = $7::smallint
        -- AND pc.l2_category_id = $8::int
        -- AND pc.brand_id       = $9::int
        -- AND pc.color_group    = $10::text
    ORDER BY pc.search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25') ASC
    LIMIT 150
),

-- Branch 2B: Outer BM25 Ranking — drops zero-match rows & exposes positive BM25
lex_ranked AS (
    SELECT
        product_id,
        (-bm25_raw)::real AS bm25_score,
        ROW_NUMBER() OVER (ORDER BY bm25_raw ASC, product_id ASC)::int AS lex_rank
    FROM bm25_topk
    WHERE bm25_raw < 0.0
),

-- Step 3: Weighted Reciprocal Rank Fusion (RRF) over bounded <= 300 candidates
fused AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        v.vec_rank,
        l.bm25_score AS lex_score,
        l.lex_rank,
        (l.product_id IS NOT NULL) AS lex_hit,
        (
            COALESCE($3::real / ($5::int + l.lex_rank), 0.0)
          + COALESCE($4::real / ($5::int + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
)

-- Step 4: Post-Fusion Primary-Key Hydration (< 1-2 ms on <= 300 rows)
SELECT
    f.product_id,
    pc.sku_code,
    pc.title,
    pc.specs_short,
    pc.image_gcs_uri,
    pc.l1_category_id,
    pc.l2_category_id,
    pc.brand_id,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.color_group,
    pc.fulfillment_badge,
    -- Live USD commercial signals (HOT-updated table)
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.sales_norm,
    pls.rating_avg,
    pls.rating_count,
    pls.rating_norm,
    pls.cvr_norm,
    pls.biz_score,
    pls.promo_badge,
    pls.flash_sale_flag,
    -- Retrieval & Architect X-Ray telemetry
    f.vec_sim,
    f.vec_rank,
    f.lex_score,
    f.lex_rank,
    f.lex_hit,
    f.rrf_score
FROM fused AS f
JOIN product_catalog AS pc
    ON pc.product_id = f.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = f.product_id
JOIN product_vectors AS pv_chk
    ON pv_chk.product_id = f.product_id
   AND pv_chk.is_active = TRUE
WHERE TRUE
    -- [DYNAMIC_LIVE_FILTERS] Append volatile USD/stock predicates strictly post-fusion:
    -- AND pls.price_usd >= $11::numeric(10,2)
    -- AND pls.price_usd <= $12::numeric(10,2)
    -- AND pls.stock_qty > 0
ORDER BY f.rrf_score DESC, f.product_id ASC
LIMIT $6::int;
