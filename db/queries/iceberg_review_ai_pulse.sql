-- =============================================================================
-- NovaCart | Phase 2A — Direct Iceberg Review AI Pulse (UC-08)
-- =============================================================================
-- Covers:  UC-08 — In-SQL `ai.analyze_sentiment()` + `ai.agg_summarize()`
--          directly over 50,000 customer reviews stored as Apache Iceberg v2
--          Parquet in private GCS (`iceberg_customer_reviews`, 0 B DB disk).
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN READ ONLY;
--   SET LOCAL google_ml_integration.enable_ai_function_acceleration = on;
--   -- Execute query below --
--   COMMIT;
--
-- Token & Latency Guardrail:
--   Always cap per-SKU reviews (`LIMIT $2::int`, default 30-40 recent verified
--   reviews) before invoking `ai.analyze_sentiment()` and `ai.agg_summarize()`
--   so latency stays crisp on 1-vCPU AlloyDB Express while keeping Smart
--   Batching active.
--
-- Parameters:
--   $1::bigint — Target product_id
--   $2::int    — Maximum recent verified reviews to analyze (default: 30)
-- =============================================================================

WITH
-- Step 1: Zero-ETL Iceberg Parquet scan for target SKU's recent verified reviews
recent_reviews AS (
    SELECT
        r.review_id,
        r.product_id,
        r.rating,
        r.verified_purchase,
        r.review_date,
        r.review_title,
        r.review_text,
        TRIM(CONCAT_WS(' - ', NULLIF(r.review_title, ''), r.review_text)) AS review_body
    FROM iceberg_customer_reviews AS r
    WHERE r.product_id = $1::bigint
      AND r.verified_purchase = TRUE
    ORDER BY r.review_date DESC, r.review_id DESC
    LIMIT $2::int
),

-- Step 2: Smart-Batched per-review sentiment classification in SQL
scored_reviews AS (
    SELECT
        rr.review_id,
        rr.product_id,
        rr.rating,
        rr.review_date,
        rr.review_body,
        lower(btrim(ai.analyze_sentiment(input => rr.review_body)::text)) AS sentiment_label
    FROM recent_reviews AS rr
),

-- Step 3: Aggregate sentiment breakdown + single-pass ai.agg_summarize() verdict
review_summary AS (
    SELECT
        sr.product_id,
        COUNT(*)::int                                                               AS analyzed_review_count,
        ROUND(AVG(sr.rating)::numeric, 2)                                           AS avg_verified_rating,
        COUNT(*) FILTER (WHERE sr.sentiment_label LIKE '%positive%')::int           AS positive_count,
        COUNT(*) FILTER (WHERE sr.sentiment_label LIKE '%negative%')::int           AS negative_count,
        COUNT(*) FILTER (
            WHERE sr.sentiment_label NOT LIKE '%positive%'
              AND sr.sentiment_label NOT LIKE '%negative%'
        )::int                                                                      AS neutral_count,
        ai.agg_summarize(sr.review_body)                                            AS buyer_consensus_summary
    FROM scored_reviews AS sr
    GROUP BY sr.product_id
)

-- Step 4: Hydrate with live catalog & USD pricing for the PDP Review Intelligence card
SELECT
    rs.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic')                                              AS brand_name,
    pls.price_usd,
    pls.stock_status,
    rs.analyzed_review_count,
    rs.avg_verified_rating,
    rs.positive_count,
    rs.neutral_count,
    rs.negative_count,
    ROUND((rs.positive_count::numeric / NULLIF(rs.analyzed_review_count, 0)) * 100.0, 1) AS positive_pct,
    ROUND((rs.negative_count::numeric / NULLIF(rs.analyzed_review_count, 0)) * 100.0, 1) AS negative_pct,
    -- Guarantee displayed percentages sum cleanly to 100.0%
    GREATEST(
        0.0,
        ROUND(
            100.0
            - ROUND((rs.positive_count::numeric / NULLIF(rs.analyzed_review_count, 0)) * 100.0, 1)
            - ROUND((rs.negative_count::numeric / NULLIF(rs.analyzed_review_count, 0)) * 100.0, 1),
            1
        )
    )                                                                               AS neutral_pct,
    rs.buyer_consensus_summary
FROM review_summary AS rs
JOIN product_catalog AS pc
    ON pc.product_id = rs.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = rs.product_id;
