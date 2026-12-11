-- =============================================================================
-- NovaCart | Phase 2A — Planner-Safe Hybrid Search (GA Lexical + ScaNN Track)
-- =============================================================================
-- Track:   100% GA — alloydb_scann (SQ8 cosine, num_leaves=100) +
--          PostgreSQL English tsvector GIN + built-in pg_trgm GIN (`idx_pc_trgm`)
-- Covers:  UC-01 (GA lexical comparison), UC-03 (Exact brand, SKU & typo
--          recovery with Selective Gating), UC-11 (Live HOT signal hydration)
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN READ ONLY;
--   SET LOCAL scann.num_leaves_to_search = 25;
--   SET LOCAL scann.pre_reordering_num_neighbors = 250;
--   SET LOCAL pg_trgm.word_similarity_threshold = 0.30;
--   -- Execute query below --
--   COMMIT;
--
-- PLANNER-SAFE GUARANTEES (ZERO AlloyDB ScaNN Planner Traps):
--   [Trap 1 Avoided] NO `WITH q AS MATERIALIZED (...)` parameter CTE;
--                    `$1::vector(768)` binds directly inside `vec_topk`.
--   [Trap 2 Avoided] NO `ROW_NUMBER()` / `WindowAgg` inside `vec_topk`;
--                    Top-K `LIMIT 150` pushes directly into `Custom Scan (ScaNN)`.
--   [Trap 3 Avoided] NO cross-table `JOIN` inside `vec_topk`; static filters
--                    target co-located B-tree columns on `product_vectors` so
--                    AlloyDB activates `Bitmap assisted vector Scan`.
--
-- Unified Multimodal Embedding Space:
--   Queries `pv.multimodal_embedding` (`idx_pv_multimodal_scann`,
--   `gemini-embedding-2` 768-d L2-normalized) for text, hybrid, and CIR search.
--
-- Parameters:
--   $1::vector(768)  — L2-normalized query embedding (gemini-embedding-2, 768-d)
--   $2::text         — NFKC-normalized English query string (tsvector)
--   $3::text         — NFKC-normalized lowercased substring / exact SKU (pg_trgm)
--   $4::real         — w_kw  lexical RRF weight from intent_router_policies
--   $5::real         — w_vec vector  RRF weight from intent_router_policies
--   $6::int          — RRF smoothing constant k (default: 60)
--   $7::int          — Final candidate pool limit (e.g., 100 or 200)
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
        -- AND pv.l1_category_id = $8::smallint
        -- AND pv.l2_category_id = $9::int
        -- AND pv.brand_id       = $10::int
        -- AND pv.color_group    = $11::text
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

-- Branch 2A: Isolated Single-Table GA Lexical Top-K Scan (tsvector + pg_trgm)
-- NOTE: Both `LIKE '%...%'` (for >=3-char substrings) and `query <% document`
--       (`word_similarity >= pg_trgm.word_similarity_threshold`) leverage
--       `idx_pc_trgm` (`gin_trgm_ops`) natively with zero custom AlloyDB flags.
lex_topk AS (
    SELECT
        pc.product_id,
        (
            CASE WHEN lower(pc.sku_code) = lower($3::text) THEN 10.0 ELSE 0.0 END
          + ts_rank_cd(pc.search_tsv, plainto_tsquery('english', $2::text))
          + word_similarity(lower($3::text), pc.search_text_nfkc)
        )::real AS lex_score
    FROM product_catalog AS pc
    WHERE (
        pc.search_tsv @@ plainto_tsquery('english', $2::text)
        OR pc.search_text_nfkc LIKE ('%' || regexp_replace(lower($3::text), '([%_\\])', '\\\1', 'g') || '%')
        OR lower($3::text) <% pc.search_text_nfkc
    )
        -- [DYNAMIC_LEX_FILTERS] Mirror active static filters when non-NULL:
        -- AND pc.l1_category_id = $8::smallint
        -- AND pc.l2_category_id = $9::int
        -- AND pc.brand_id       = $10::int
        -- AND pc.color_group    = $11::text
    ORDER BY lex_score DESC, pc.product_id ASC
    LIMIT 150
),

-- Branch 2B: Outer Lexical Ranking (WindowAgg safely operates over <= 150 rows)
lex_ranked AS (
    SELECT
        product_id,
        lex_score,
        ROW_NUMBER() OVER (ORDER BY lex_score DESC, product_id ASC)::int AS lex_rank
    FROM lex_topk
),

-- Step 3: Weighted Reciprocal Rank Fusion (RRF) over bounded <= 300 candidates
fused AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        v.vec_rank,
        l.lex_score,
        l.lex_rank,
        (l.product_id IS NOT NULL) AS lex_hit,
        (
            COALESCE($4::real / ($6::int + l.lex_rank), 0.0)
          + COALESCE($5::real / ($6::int + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
)

-- Step 4: Post-Fusion Primary-Key Hydration (< 1-2 ms on <= 300 rows)
-- Volatile USD price and stock filters execute strictly here, never inside ScaNN.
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
    -- AND pls.price_usd >= $12::numeric(10,2)
    -- AND pls.price_usd <= $13::numeric(10,2)
    -- AND pls.stock_qty > 0
ORDER BY f.rrf_score DESC, f.product_id ASC
LIMIT $7::int;
