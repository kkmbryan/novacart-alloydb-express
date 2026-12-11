-- =============================================================================
-- NovaCart | Phase 2A — Smart-Batched ai.if() Semantic Predicate Filter (UC-04)
-- =============================================================================
-- Covers:  UC-04 — Semantic suitability filtering (e.g., "compact kitchen
--          gadgets safe for college dorm rooms under $75") with live X-Ray
--          Smart Batching A/B Toggle (ON vs. OFF).
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   NEVER issue session-level `SET google_ml_integration.enable_ai_function_acceleration`.
--   Always toggle inside an explicit read-only transaction:
--
--   -- Mode A: Smart Batching ON (Default — Batched AI Function Apply) --
--   BEGIN READ ONLY;
--   SET LOCAL google_ml_integration.enable_ai_function_acceleration = on;
--   SET LOCAL scann.num_leaves_to_search = 25;
--   SET LOCAL scann.pre_reordering_num_neighbors = 250;
--   -- Execute Query 1 or Query 2 below --
--   COMMIT;
--
--   -- Mode B: Smart Batching OFF (A/B Baseline — Row-by-Row LLM Calls) --
--   BEGIN READ ONLY;
--   SET LOCAL google_ml_integration.enable_ai_function_acceleration = off;
--   -- Execute Query 1 or Query 2 below on the exact same candidate pool --
--   COMMIT;
--
-- Cost & Latency Guardrail:
--   Always bound the input set to a small Top-K candidate pool (`K <= 30`)
--   produced by ScaNN + BM25 before calling `ai.if(prompt => ...)` so token
--   spend and latency stay predictable on 1-vCPU AlloyDB Express.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- QUERY 1: Standalone Hybrid Retrieval -> Smart-Batched ai.if() Filter (UC-04)
-- -----------------------------------------------------------------------------
-- Parameters:
--   $1::vector(768)  — L2-normalized query embedding (gemini-embedding-2, 768-d)
--   $2::text         — NFKC-normalized English query string (BM25)
--   $3::text         — Natural-language boolean semantic criterion for ai.if()
--                      (e.g., 'compact, low-risk, and appropriate for a college
--                       dorm room with no open flames or exposed heating coils')
--   $4::numeric(10,2)— Maximum USD selling price (e.g., 75.00)
--   $5::int          — Bounded candidate pool size K fed to ai.if() (default: 30)
--   $6::int          — Final returned row limit (default: 20)
-- -----------------------------------------------------------------------------
WITH
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.multimodal_embedding <=> $1::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
    ORDER BY pv.multimodal_embedding <=> $1::vector(768) ASC
    LIMIT 100
),
vec_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vec_topk
),
bm25_topk AS (
    SELECT
        pc.product_id,
        (pc.search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25'))::real AS bm25_raw
    FROM product_catalog AS pc
    ORDER BY pc.search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25') ASC
    LIMIT 100
),
lex_ranked AS (
    SELECT
        product_id,
        (-bm25_raw)::real AS bm25_score,
        ROW_NUMBER() OVER (ORDER BY bm25_raw ASC, product_id ASC)::int AS lex_rank
    FROM bm25_topk
    WHERE bm25_raw < 0.0
),
candidates AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        l.bm25_score,
        (
            COALESCE(0.30::real / (60 + l.lex_rank), 0.0)
          + COALESCE(0.70::real / (60 + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
),
bounded_pool AS (
    SELECT
        c.product_id,
        pc.sku_code,
        pc.title,
        pc.specs_short,
        pc.description,
        pc.image_gcs_uri,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.color_group,
        pc.fulfillment_badge,
        pls.price_usd,
        pls.original_price_usd,
        pls.stock_qty,
        pls.stock_status,
        pls.rating_avg,
        pls.rating_count,
        pls.promo_badge,
        pls.flash_sale_flag,
        c.vec_sim,
        c.bm25_score,
        c.rrf_score
    FROM candidates AS c
    JOIN product_catalog AS pc
        ON pc.product_id = c.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = c.product_id
    WHERE pls.price_usd <= $4::numeric(10,2)
      AND pls.stock_qty > 0
    ORDER BY c.rrf_score DESC, c.product_id ASC
    LIMIT $5::int
)
SELECT
    bp.product_id,
    bp.sku_code,
    bp.title,
    bp.brand_name,
    bp.specs_short,
    bp.image_gcs_uri,
    bp.color_group,
    bp.fulfillment_badge,
    bp.price_usd,
    bp.original_price_usd,
    bp.stock_qty,
    bp.stock_status,
    bp.rating_avg,
    bp.rating_count,
    bp.promo_badge,
    bp.flash_sale_flag,
    bp.vec_sim,
    bp.bm25_score,
    bp.rrf_score,
    TRUE AS ai_if_passed
FROM bounded_pool AS bp
WHERE ai.if(
    prompt => format(
        'Determine whether this product satisfies the shopper requirement. Requirement: %s | Product: %s | Brand: %s | Price: $%s | Specs: %s | Description: %s',
        $3::text,
        bp.title,
        bp.brand_name,
        bp.price_usd,
        LEFT(bp.specs_short, 240),
        LEFT(bp.description, 320)
    )
)
ORDER BY bp.rrf_score DESC, bp.product_id ASC
LIMIT $6::int;


-- -----------------------------------------------------------------------------
-- QUERY 2: Deterministic A/B Benchmark Over Fixed Candidate ID Array (UC-04)
-- -----------------------------------------------------------------------------
-- Evaluates `ai.if()` on the exact same Top-K `product_id[]` array under both
-- `SET LOCAL google_ml_integration.enable_ai_function_acceleration = on` and
-- `off` so X-Ray reports an exact apples-to-apples speedup multiplier.
--
-- Parameters:
--   $1::bigint[] — Ordered Top-K product_ids from Hybrid Search (K <= 30)
--   $2::text     — Natural-language boolean semantic criterion for ai.if()
-- -----------------------------------------------------------------------------
WITH candidate_rows AS (
    SELECT
        u.ord::int AS input_pos,
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pc.description,
        pls.price_usd
    FROM UNNEST($1::bigint[]) WITH ORDINALITY AS u(product_id, ord)
    JOIN product_catalog AS pc
        ON pc.product_id = u.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = u.product_id
)
SELECT
    cr.product_id,
    cr.sku_code,
    cr.title,
    cr.price_usd,
    cr.input_pos,
    ai.if(
        prompt => format(
            'Determine whether this product satisfies the shopper requirement. Requirement: %s | Product: %s | Brand: %s | Price: $%s | Specs: %s | Description: %s',
            $2::text,
            cr.title,
            cr.brand_name,
            cr.price_usd,
            LEFT(cr.specs_short, 240),
            LEFT(cr.description, 320)
        )
    ) AS ai_if_passed
FROM candidate_rows AS cr
ORDER BY cr.input_pos ASC;
