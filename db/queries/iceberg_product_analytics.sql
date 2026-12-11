-- =============================================================================
-- NovaCart | Phase 2A — Direct Iceberg Product Sales Analytics (UC-07)
-- =============================================================================
-- Covers:  UC-07 — Zero-ETL HTAP analytics joining live OLTP tables
--          (`product_catalog`, `product_live_signals`) with 250,000 historical
--          Apache Iceberg v2 orders in private GCS (`iceberg_order_history`,
--          0 B AlloyDB local storage, accelerated by 400 MB Columnar Engine).
--
-- Managed Connection Pooling Safety:
--   Read-only HTAP queries require no session-level GUC mutations.
--   Use `EXPLAIN (ANALYZE, BUFFERS)` in X-Ray to confirm Iceberg scan +
--   Columnar Engine acceleration.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- QUERY 1: Merchandising Revenue & Return-Rate Leaderboard (UC-07)
-- -----------------------------------------------------------------------------
-- Sample Use Case:
--   "Top-selling Home & Kitchen products over the last 90 days with gross
--    revenue >= $5,000 and return rate <= 5%"
--
-- Parameters:
--   $1::int             — Trailing lookback window in days (default: 90)
--   $2::smallint        — Optional L1 category filter (pass NULL for all L1s)
--   $3::numeric(12,2)   — Minimum gross USD revenue threshold (e.g., 5000.00)
--   $4::double precision— Maximum return rate ratio in [0, 1] (e.g., 0.05 = 5%)
--   $5::int             — Output row limit (default: 25)
-- -----------------------------------------------------------------------------
WITH
iceberg_window AS (
    SELECT
        oh.product_id,
        COUNT(*)                                                          AS order_count,
        SUM(oh.qty)::bigint                                               AS units_sold,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2)                AS gross_revenue_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint    AS returned_units,
        (
            SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::double precision
            / NULLIF(SUM(oh.qty)::double precision, 0.0)
        )                                                                 AS return_rate_ratio
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - $1::int)
    GROUP BY oh.product_id
),
top_return_reasons AS (
    SELECT DISTINCT ON (oh.product_id)
        oh.product_id,
        oh.return_reason AS primary_return_reason
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - $1::int)
      AND oh.returned_flag = TRUE
      AND NULLIF(btrim(oh.return_reason), '') IS NOT NULL
    GROUP BY oh.product_id, oh.return_reason
    ORDER BY oh.product_id, COUNT(*) DESC, oh.return_reason ASC
)
SELECT
    pc.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic')                        AS brand_name,
    pc.l1_category_id,
    pc.image_gcs_uri,
    -- Live OLTP merchandising state
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.promo_badge,
    pls.flash_sale_flag,
    -- Zero-ETL Iceberg historical metrics (0 B local DB disk)
    iw.order_count,
    iw.units_sold,
    iw.gross_revenue_usd,
    iw.returned_units,
    ROUND((COALESCE(iw.return_rate_ratio, 0.0) * 100.0)::numeric, 2) AS return_rate_pct,
    trr.primary_return_reason
FROM iceberg_window AS iw
JOIN product_catalog AS pc
    ON pc.product_id = iw.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = iw.product_id
LEFT JOIN top_return_reasons AS trr
    ON trr.product_id = iw.product_id
WHERE ($2::smallint IS NULL OR pc.l1_category_id = $2::smallint)
  AND iw.gross_revenue_usd >= $3::numeric(12,2)
  AND COALESCE(iw.return_rate_ratio, 0.0) <= $4::double precision
ORDER BY iw.gross_revenue_usd DESC, iw.units_sold DESC
LIMIT $5::int;


-- -----------------------------------------------------------------------------
-- QUERY 2: Single-SKU 12-Month Iceberg Monthly Sales & Return Trend (PDP Drawer)
-- -----------------------------------------------------------------------------
-- Joins live OLTP price/stock with monthly Iceberg Parquet aggregations for
-- a single product detail page analytics chart.
--
-- Parameters:
--   $1::bigint — Target product_id
-- -----------------------------------------------------------------------------
WITH monthly_orders AS (
    SELECT
        date_trunc('month', oh.order_date)::date                       AS order_month,
        oh.region,
        COUNT(*)                                                       AS order_count,
        SUM(oh.qty)::bigint                                            AS units_sold,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2)             AS gross_revenue_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint AS returned_units
    FROM iceberg_order_history AS oh
    WHERE oh.product_id = $1::bigint
      AND oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY date_trunc('month', oh.order_date)::date, oh.region
)
SELECT
    mo.order_month,
    pc.sku_code,
    pc.title,
    pls.price_usd                                                      AS current_price_usd,
    pls.stock_qty                                                      AS current_stock_qty,
    pls.stock_status                                                   AS current_stock_status,
    SUM(mo.order_count)::bigint                                        AS order_count,
    SUM(mo.units_sold)::bigint                                         AS units_sold,
    SUM(mo.gross_revenue_usd)                                          AS gross_revenue_usd,
    SUM(mo.returned_units)::bigint                                     AS returned_units,
    ROUND(
        (
            SUM(mo.returned_units)::numeric
            / NULLIF(SUM(mo.units_sold)::numeric, 0)
        ) * 100.0,
        2
    )                                                                  AS return_rate_pct
FROM monthly_orders AS mo
JOIN product_catalog AS pc
    ON pc.product_id = $1::bigint
JOIN product_live_signals AS pls
    ON pls.product_id = $1::bigint
GROUP BY
    mo.order_month,
    pc.sku_code,
    pc.title,
    pls.price_usd,
    pls.stock_qty,
    pls.stock_status
ORDER BY mo.order_month ASC;
