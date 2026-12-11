-- =============================================================================
-- NovaCart | Phase 2A — Visual Search & Dual-Track CIR Queries (UC-02)
-- =============================================================================
-- Contains 3 planner-safe SQL queries powering Unified `gemini-embedding-2`
-- visual and Composed Image Retrieval (e.g., reference desk lamp photo +
-- "matte black brushed metal under $120"):
--
--   Query 1: < 2 ms Training-Free Category Centroid Routing (`category_centroids`)
--   Query 2: Dual-Track CIR + Single-Table ScaNN Inline Filter (`multimodal_embedding`)
--   Query 3: Pure Visual Search (`image_embedding`)
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN READ ONLY;
--   SET LOCAL scann.num_leaves_to_search = 25;
--   SET LOCAL scann.pre_reordering_num_neighbors = 250;
--   -- Execute query below --
--   COMMIT;
-- =============================================================================


-- -----------------------------------------------------------------------------
-- QUERY 1: < 2 ms Training-Free Category Centroid Router (UC-02)
-- -----------------------------------------------------------------------------
-- Computes cosine similarity & temperature-scaled softmax probability over all
-- L1 (or L2) centroids resident in shared buffers (< 2 ms, zero custom CV model).
--
-- 3-Tier Confidence Routing Decision in Backend:
--   - confidence_prob >= 0.85        -> Tier 1: Hard Single-Table ScaNN Inline Filter
--   - 0.50 <= confidence_prob < 0.85 -> Tier 2: Unfiltered ScaNN + Soft Category Boost
--   - confidence_prob < 0.50         -> Tier 3: Unfiltered ScaNN + Dynamic Facet Chips
--
-- Parameters:
--   $1::vector(768) — L2-normalized image embedding (gemini-embedding-2)
--   $2::smallint    — category_level (1 for L1 routing, 2 for L2 drill-down)
--   $3::real        — Softmax inverse temperature / logit scale (e.g., 15.0)
-- -----------------------------------------------------------------------------
WITH scores AS (
    SELECT
        cc.category_id,
        cc.category_level,
        cc.parent_category_id,
        cc.category_name,
        cc.sample_count,
        cc.empirical_sim_floor,
        -- For L2-normalized vectors, -(a <#> b) == 1.0 - (a <=> b) == cosine similarity
        (-(cc.centroid_embedding <#> $1::vector(768)))::real AS cos_sim
    FROM category_centroids AS cc
    WHERE cc.category_level = $2::smallint
),
exp_scores AS (
    SELECT
        s.*,
        EXP(LEAST(40.0, (s.cos_sim - MAX(s.cos_sim) OVER ()) * $3::real)) AS exp_val
    FROM scores AS s
)
SELECT
    category_id,
    category_level,
    parent_category_id,
    category_name,
    sample_count,
    empirical_sim_floor,
    cos_sim,
    (exp_val / NULLIF(SUM(exp_val) OVER (), 0.0))::real AS confidence_prob
FROM exp_scores
ORDER BY cos_sim DESC
LIMIT 3;


-- -----------------------------------------------------------------------------
-- QUERY 2: Dual-Track CIR Search — Single-Table ScaNN Inline Filter (UC-02)
-- -----------------------------------------------------------------------------
-- Eliminates original-color bleed by pairing:
--   Track A: `gemini-embedding-2` composed [Image + Text] 768-d query vector
--            against `product_vectors.multimodal_embedding` (`idx_pv_multimodal_scann`)
--   Track B: `< 1 ms` Intent Router parser extracting canonical `color_group`
--            (via `cir_color` in `v_intent_router_dictionary`) and USD ceiling
--            (`max_price_usd`), pushing `l1_category_id` + `color_group` into
--            single-table ScaNN Inline Filtering and applying `price_usd` post-join.
--
-- Parameters:
--   $1::vector(768)  — L2-normalized composed [Image + Text] CIR query embedding
--   $2::smallint     — Predicted L1 category_id (Tier 1 inline filter; omit for Tier 2/3)
--   $3::text         — Track B canonical target `color_group` (e.g., 'black', 'beige')
--   $4::numeric(10,2)— Track B USD price ceiling (pass 999999.99 when unconstrained)
--   $5::int          — Output candidate limit (default: 60)
-- -----------------------------------------------------------------------------
WITH
-- Step 1: Isolated Single-Table ScaNN Inline-Filtered Scan (Bitmap assisted vector Scan)
cir_topk AS (
    SELECT
        pv.product_id,
        (pv.multimodal_embedding <=> $1::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
      AND pv.l1_category_id = $2::smallint
      AND pv.color_group = $3::text
    ORDER BY pv.multimodal_embedding <=> $1::vector(768) ASC
    LIMIT 150
),

-- Step 2: Outer similarity projection (no WindowAgg pushed into ScaNN)
cir_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM cir_topk
)

-- Step 3: Post-Fusion Primary-Key Hydration + Live USD Ceiling Enforcement
SELECT
    r.product_id,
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
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.rating_avg,
    pls.rating_count,
    pls.biz_score,
    pls.promo_badge,
    pls.flash_sale_flag,
    r.vec_sim,
    r.vec_rank
FROM cir_ranked AS r
JOIN product_catalog AS pc
    ON pc.product_id = r.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = r.product_id
WHERE pls.price_usd <= $4::numeric(10,2)
ORDER BY r.vec_sim DESC, r.product_id ASC
LIMIT $5::int;


-- -----------------------------------------------------------------------------
-- QUERY 3: Pure Visual Search — `image_embedding` ScaNN Scan (UC-02)
-- -----------------------------------------------------------------------------
-- Uses pure visual space (`product_vectors.image_embedding`, `idx_pv_image_scann`).
--   - Tier 1 (confidence_prob >= 0.85): include `AND pv.l1_category_id = $2::smallint`
--   - Tier 2 / Tier 3 / Fallback: omit `l1_category_id` predicate dynamically.
--
-- Parameters:
--   $1::vector(768) — L2-normalized pure image embedding (gemini-embedding-2)
--   $2::smallint    — Predicted L1 category_id (included ONLY for Tier 1)
--   $3::int         — Output candidate limit (default: 60)
-- -----------------------------------------------------------------------------
WITH
vis_topk AS (
    SELECT
        pv.product_id,
        (pv.image_embedding <=> $1::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
      -- [TIER_1_INLINE_FILTER] Include ONLY when centroid confidence_prob >= 0.85:
      AND pv.l1_category_id = $2::smallint
    ORDER BY pv.image_embedding <=> $1::vector(768) ASC
    LIMIT 150
),
vis_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vis_topk
)
SELECT
    r.product_id,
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
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.rating_avg,
    pls.rating_count,
    pls.biz_score,
    pls.promo_badge,
    pls.flash_sale_flag,
    r.vec_sim,
    r.vec_rank
FROM vis_ranked AS r
JOIN product_catalog AS pc
    ON pc.product_id = r.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = r.product_id
ORDER BY r.vec_sim DESC, r.product_id ASC
LIMIT $3::int;
