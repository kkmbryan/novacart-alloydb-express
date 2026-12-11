-- =============================================================================
-- NovaCart | Phase 2A — Flagship "Best Combo" Single-SQL Query (UC-10)
-- =============================================================================
-- Track:   Hackathon Category 4 — Best Combo (AI Search + Live OLTP Stock +
--          Direct Iceberg Access + Smart-Batched ai.if() + ai.rank() +
--          ai.agg_summarize()) in ONE composite PostgreSQL 18 statement!
--
-- Hero Sample Query (English / USD):
--   "quiet espresso machine under $400 with strong durability reviews and
--    trending 30-day sales"
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN READ ONLY;
--   SET LOCAL scann.num_leaves_to_search = 25;
--   SET LOCAL scann.pre_reordering_num_neighbors = 250;
--   SET LOCAL google_ml_integration.enable_ai_function_acceleration = on; -- Toggle on|off in X-Ray
--   -- Execute query below --
--   COMMIT;
--
-- PLANNER-SAFE GUARANTEES:
--   - `vec_topk` isolates single-table ScaNN SQ8 scan on `product_vectors`
--     (NO MATERIALIZED param CTE, NO WindowAgg, NO cross-table JOIN).
--   - `bm25_topk` isolates `pg_textsearch` BM25 scan (`idx_pc_bm25`) with
--     explicit `to_bm25query($2::text, 'idx_pc_bm25')`.
--   - `ai.if()` and `ai.rank()` execute ONLY over a bounded <= 25-SKU live
--     in-stock candidate pool; `ai.agg_summarize()` executes ONLY over recent
--     verified GCS Iceberg reviews for the Top-K winning SKUs (default K = 5).
--   - Empty-survivor guard prevents `ai.rank()` from receiving a NULL array.
--
-- Parameters:
--   $1::vector(768)  — L2-normalized query embedding (Unified gemini-embedding-2, 768-d)
--   $2::text         — NFKC-normalized English search query (BM25 + ai.rank)
--   $3::text         — Semantic criterion for Smart-Batched ai.if()
--                      (e.g., 'quiet operation, durable construction, and
--                       suitable for home espresso brewing')
--   $4::real         — w_kw  lexical RRF weight (e.g., 0.20 for NATURAL_LANGUAGE)
--   $5::real         — w_vec vector  RRF weight (e.g., 0.80 for NATURAL_LANGUAGE)
--   $6::numeric(10,2)— Maximum USD price ceiling (e.g., 400.00)
--   $7::int          — Final enriched winner count (default: 5; max 10)
--   $8::text         — Reranker model_id (e.g., 'semantic-ranker-fast-004' or
--                      'semantic-ranker-fast-005'; pass NULL to default to
--                      'semantic-ranker-fast-004')
--   (Optional static inline filter: l1_category_id SMALLINT as $9 in vec_topk/bm25_topk)
-- =============================================================================

WITH
-- =============================================================================
-- CTE 1: AI Search — Planner-Safe ScaNN SQ8 + pg_textsearch BM25 Weighted RRF
-- =============================================================================
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.multimodal_embedding <=> $1::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        -- [DYNAMIC_VEC_FILTERS] Optionally push static L1/brand/color inline:
        -- AND pv.l1_category_id = $9::smallint
    ORDER BY pv.multimodal_embedding <=> $1::vector(768) ASC
    LIMIT 120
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
    WHERE TRUE
        -- [DYNAMIC_LEX_FILTERS] Mirror optional static filter:
        -- AND pc.l1_category_id = $9::smallint
    ORDER BY pc.search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25') ASC
    LIMIT 120
),
lex_ranked AS (
    SELECT
        product_id,
        (-bm25_raw)::real AS bm25_score,
        ROW_NUMBER() OVER (ORDER BY bm25_raw ASC, product_id ASC)::int AS lex_rank
    FROM bm25_topk
    WHERE bm25_raw < 0.0
),
rrf_candidates AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        l.bm25_score,
        (
            COALESCE($4::real / (60 + l.lex_rank), 0.0)
          + COALESCE($5::real / (60 + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
),

-- =============================================================================
-- CTE 2: Live OLTP — Enforce Real-Time Stock & USD Budget Ceiling (Top-25 Pool)
-- =============================================================================
live_candidates AS (
    SELECT
        r.product_id,
        pc.sku_code,
        pc.title,
        pc.specs_short,
        pc.description,
        pc.image_gcs_uri,
        pc.l1_category_id,
        pc.color_group,
        pc.fulfillment_badge,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pls.price_usd,
        pls.original_price_usd,
        pls.stock_qty,
        pls.stock_status,
        pls.rating_avg,
        pls.rating_count,
        pls.promo_badge,
        pls.flash_sale_flag,
        r.vec_sim,
        r.bm25_score,
        r.rrf_score
    FROM rrf_candidates AS r
    JOIN product_catalog AS pc
        ON pc.product_id = r.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = r.product_id
    WHERE pls.stock_qty > 0
      AND pls.price_usd <= $6::numeric(10,2)
    ORDER BY r.rrf_score DESC, r.product_id ASC
    LIMIT 25
),

-- =============================================================================
-- CTE 3: Direct Iceberg Access — 30-Day Velocity & 12-Month Return Rate (GCS)
--        (0 B Local AlloyDB Storage; Accelerated by 400 MB Columnar Engine)
-- =============================================================================
iceberg_velocity AS (
    SELECT
        oh.product_id,
        SUM(
            CASE
                WHEN oh.order_date >= (CURRENT_DATE - 30)
                THEN oh.qty
                ELSE 0
            END
        )::bigint                                                          AS iceberg_units_30d,
        ROUND(
            SUM(
                CASE
                    WHEN oh.order_date >= (CURRENT_DATE - 30)
                    THEN oh.qty * oh.unit_price_usd
                    ELSE 0
                END
            )::numeric,
            2
        )                                                                  AS iceberg_revenue_30d_usd,
        ROUND(
            (
                SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                / NULLIF(SUM(oh.qty)::numeric, 0)
            ) * 100.0,
            2
        )                                                                  AS iceberg_return_rate_12m_pct
    FROM iceberg_order_history AS oh
    WHERE oh.product_id IN (SELECT product_id FROM live_candidates)
      AND oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY oh.product_id
),

-- =============================================================================
-- CTE 4: Smart-Batched In-SQL ai.if() Semantic Predicate Verification
-- =============================================================================
ai_filtered AS (
    SELECT
        lc.*,
        COALESCE(iv.iceberg_units_30d, 0)              AS iceberg_units_30d,
        COALESCE(iv.iceberg_revenue_30d_usd, 0.00)     AS iceberg_revenue_30d_usd,
        COALESCE(iv.iceberg_return_rate_12m_pct, 0.00) AS iceberg_return_rate_12m_pct,
        ROW_NUMBER() OVER (ORDER BY lc.rrf_score DESC, lc.product_id ASC)::int AS ref_idx,
        TRIM(
            CONCAT_WS(
                ' | ',
                lc.title,
                lc.brand_name,
                LEFT(NULLIF(lc.specs_short, ''), 220)
            )
        ) AS rank_doc_text
    FROM live_candidates AS lc
    LEFT JOIN iceberg_velocity AS iv
        ON iv.product_id = lc.product_id
    WHERE ai.if(
        prompt => format(
            'Evaluate whether this product satisfies the shopper criteria. Criteria: %s | Product: %s | Brand: %s | Price: $%s | Specs: %s | Description: %s | 12m Return Rate: %s%%',
            $3::text,
            lc.title,
            lc.brand_name,
            lc.price_usd,
            LEFT(lc.specs_short, 220),
            LEFT(lc.description, 260),
            COALESCE(iv.iceberg_return_rate_12m_pct, 0.00)
        )
    )
),

-- =============================================================================
-- CTE 5: In-SQL ai.rank() Reranking Over ai.if() Survivors (Empty-Safe!)
-- =============================================================================
reranked AS (
    SELECT
        r.index::int  AS ref_idx,
        r.score::real AS ai_rank_score
    FROM (
        SELECT ARRAY_AGG(af.rank_doc_text ORDER BY af.ref_idx) AS docs
        FROM ai_filtered AS af
    ) AS batch
    CROSS JOIN LATERAL ai.rank(
        model_id      => COALESCE(NULLIF(btrim($8::text), ''), 'semantic-ranker-fast-004')::varchar,
        search_string => $2::text,
        documents     => batch.docs,
        top_n         => $7::int
    ) AS r
    WHERE batch.docs IS NOT NULL
      AND cardinality(batch.docs) > 0
),
top_winners AS (
    SELECT
        af.*,
        rk.ai_rank_score
    FROM ai_filtered AS af
    JOIN reranked AS rk
        ON rk.ref_idx = af.ref_idx
    ORDER BY
        rk.ai_rank_score DESC,
        af.iceberg_units_30d DESC,
        af.product_id ASC
    LIMIT $7::int
),

-- =============================================================================
-- CTE 6: Direct Iceberg Verified Reviews + In-SQL ai.agg_summarize() Verdict
-- =============================================================================
winner_reviews_bounded AS (
    SELECT
        r.product_id,
        r.rating,
        TRIM(CONCAT_WS(': ', NULLIF(r.review_title, ''), r.review_text)) AS review_body,
        ROW_NUMBER() OVER (
            PARTITION BY r.product_id
            ORDER BY r.review_date DESC, r.review_id DESC
        ) AS rn
    FROM iceberg_customer_reviews AS r
    WHERE r.product_id IN (SELECT product_id FROM top_winners)
      AND r.verified_purchase = TRUE
),
review_consensus AS (
    SELECT
        wrb.product_id,
        COUNT(*)::int                           AS verified_review_sample_count,
        ROUND(AVG(wrb.rating)::numeric, 2)      AS verified_review_avg_rating,
        ai.agg_summarize(wrb.review_body)       AS ai_review_consensus
    FROM winner_reviews_bounded AS wrb
    WHERE wrb.rn <= 15
    GROUP BY wrb.product_id
)

-- =============================================================================
-- Final Enriched Storefront + Architect X-Ray Payload (Single DB Roundtrip!)
-- =============================================================================
SELECT
    tw.product_id,
    tw.sku_code,
    tw.title,
    tw.brand_name,
    tw.specs_short,
    tw.image_gcs_uri,
    tw.l1_category_id,
    tw.color_group,
    tw.fulfillment_badge,
    -- Live OLTP USD price & inventory
    tw.price_usd,
    tw.original_price_usd,
    tw.stock_qty,
    tw.stock_status,
    tw.promo_badge,
    tw.flash_sale_flag,
    -- Hybrid Search + AI Functions scores
    tw.vec_sim,
    tw.bm25_score,
    tw.rrf_score,
    TRUE                                              AS ai_if_passed,
    tw.ai_rank_score,
    -- Zero-ETL GCS Iceberg 30-day velocity & 12-month quality
    tw.iceberg_units_30d,
    tw.iceberg_revenue_30d_usd,
    tw.iceberg_return_rate_12m_pct,
    -- In-SQL ai.agg_summarize() over GCS Iceberg verified reviews
    COALESCE(rc.verified_review_sample_count, 0)      AS verified_review_sample_count,
    COALESCE(rc.verified_review_avg_rating, ROUND(tw.rating_avg::numeric, 2)) AS verified_review_avg_rating,
    rc.ai_review_consensus
FROM top_winners AS tw
LEFT JOIN review_consensus AS rc
    ON rc.product_id = tw.product_id
ORDER BY
    tw.ai_rank_score DESC,
    tw.iceberg_units_30d DESC,
    tw.product_id ASC;
