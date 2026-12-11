-- =============================================================================
-- NovaCart | Phase 2A — In-SQL Smart Compare via ai.generate() + Direct Iceberg
--                       Return Telemetry (UC-06, UC-07)
-- =============================================================================
-- Purpose:
--   Compares 2 to 4 shopper-selected SKUs inside a single PostgreSQL 18 query
--   by joining live OLTP catalog + USD price/stock (`product_catalog`,
--   `product_live_signals`) with 12-month GCS Iceberg order velocity & return
--   rates (`iceberg_order_history`), then calling `ai.generate()` directly in
--   SQL to produce a strictly grounded buyer trade-off verdict.
--
-- Managed Connection Pooling Safety:
--   Read-only query; wrap in `BEGIN READ ONLY; ... COMMIT;`.
--
-- Parameters:
--   $1::bigint[] — 2 to 4 selected product_ids to compare
--   $2::text     — Optional shopper focus / priority (e.g., 'best value, low
--                  return rate, and quiet everyday performance'; pass NULL or
--                  empty string for a balanced general comparison)
-- =============================================================================

WITH
selected_skus AS (
    SELECT
        u.ord::int AS slot_idx,
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pc.color_group,
        pc.fulfillment_badge,
        pls.price_usd,
        pls.original_price_usd,
        pls.stock_qty,
        pls.stock_status,
        pls.rating_avg,
        pls.rating_count,
        pls.sales_30d,
        pls.promo_badge,
        pls.flash_sale_flag
    FROM UNNEST($1::bigint[]) WITH ORDINALITY AS u(product_id, ord)
    JOIN product_catalog AS pc
        ON pc.product_id = u.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = u.product_id
    WHERE u.ord <= 4
),
iceberg_quality AS (
    SELECT
        oh.product_id,
        SUM(oh.qty)::bigint                                            AS units_sold_12m,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint AS returned_units_12m,
        ROUND(
            (
                SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                / NULLIF(SUM(oh.qty)::numeric, 0)
            ) * 100.0,
            2
        )                                                              AS return_rate_12m_pct
    FROM iceberg_order_history AS oh
    WHERE oh.product_id = ANY($1::bigint[])
      AND oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY oh.product_id
),
comparison_rows AS (
    SELECT
        s.slot_idx,
        s.product_id,
        s.sku_code,
        s.title,
        s.brand_name,
        s.specs_short,
        s.price_usd,
        s.original_price_usd,
        s.stock_qty,
        s.stock_status,
        s.rating_avg,
        s.rating_count,
        s.sales_30d,
        s.promo_badge,
        COALESCE(iq.units_sold_12m, 0)         AS units_sold_12m,
        COALESCE(iq.return_rate_12m_pct, 0.00) AS return_rate_12m_pct,
        format(
            'Option %s [%s]: %s by %s | Price: $%s (List: $%s) | Stock: %s (%s units) | Rating: %s/5 (%s ratings) | 12m Sold: %s units | 12m Return Rate: %s%% | Specs: %s',
            s.slot_idx,
            s.sku_code,
            s.title,
            s.brand_name,
            s.price_usd,
            s.original_price_usd,
            s.stock_status,
            s.stock_qty,
            ROUND(s.rating_avg::numeric, 2),
            s.rating_count,
            COALESCE(iq.units_sold_12m, 0),
            COALESCE(iq.return_rate_12m_pct, 0.00),
            LEFT(s.specs_short, 200)
        ) AS grounded_dossier
    FROM selected_skus AS s
    LEFT JOIN iceberg_quality AS iq
        ON iq.product_id = s.product_id
),
comparison_bundle AS (
    SELECT
        COUNT(*)::int AS compared_count,
        JSONB_AGG(
            JSONB_BUILD_OBJECT(
                'product_id',          cr.product_id,
                'sku_code',            cr.sku_code,
                'title',               cr.title,
                'brand_name',          cr.brand_name,
                'price_usd',           cr.price_usd,
                'original_price_usd',  cr.original_price_usd,
                'stock_qty',           cr.stock_qty,
                'stock_status',        cr.stock_status,
                'rating_avg',          cr.rating_avg,
                'units_sold_12m',      cr.units_sold_12m,
                'return_rate_12m_pct', cr.return_rate_12m_pct
            )
            ORDER BY cr.slot_idx
        ) AS sku_metrics_json,
        STRING_AGG(cr.grounded_dossier, E'\n' ORDER BY cr.slot_idx) AS dossier_text
    FROM comparison_rows AS cr
)
SELECT
    cb.compared_count,
    cb.sku_metrics_json,
    ai.generate(
        prompt => format(
            'You are a concise e-commerce shopping advisor. Compare these products using ONLY the provided prices, stock statuses, specs, and 12-month Iceberg return rates. Shopper priority: %s. Provide (1) Best Overall Pick, (2) Best Value Pick, and (3) Key Trade-offs in 4 concise bullet points.\n\nProducts:\n%s',
            COALESCE(NULLIF(btrim($2::text), ''), 'best overall quality, durability, and USD value'),
            cb.dossier_text
        )
    ) AS ai_comparison_verdict
FROM comparison_bundle AS cb
WHERE cb.compared_count >= 2;
