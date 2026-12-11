-- =============================================================================
-- NovaCart | Phase 2A — Direct Iceberg Merchandising Radar & Demand Forecast
--                       Probe (UC-07, UC-09, UC-11)
-- =============================================================================
-- Contains 3 SQL queries combining real-time OLTP stock/promo signals in
-- `product_live_signals` with 250,000 historical GCS Apache Iceberg v2 orders
-- in `iceberg_order_history` (0 B AlloyDB local storage):
--
--   Query 1: Low-Stock & Flash-Sale Merchandising Risk Radar (HTAP Join)
--   Query 2: UC-09 Demand Forecasting Probe — Native `ai.forecast()`
--   Query 3: UC-09 Deterministic In-SQL Seasonal Moving-Average Fallback
-- =============================================================================


-- -----------------------------------------------------------------------------
-- QUERY 1: Low-Stock & Flash-Sale Merchandising Risk Radar (UC-07, UC-11)
-- -----------------------------------------------------------------------------
-- Joins volatile OLTP stock/flash-sale flags (`product_live_signals`) with
-- trailing 30-day and 12-month GCS Iceberg velocity & return rates to flag
-- high-velocity SKUs approaching stockout or suffering elevated returns.
--
-- Parameters:
--   $1::smallint — Optional L1 category filter (NULL for all categories)
--   $2::int      — Low-stock threshold units (default: 25)
--   $3::int      — Output row limit (default: 25)
-- -----------------------------------------------------------------------------
WITH
iceberg_velocity AS (
    SELECT
        oh.product_id,
        SUM(oh.qty)::bigint                                                AS units_sold_12m,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2)                 AS gross_revenue_12m_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint     AS returned_units_12m,
        SUM(
            CASE
                WHEN oh.order_date >= (CURRENT_DATE - 30)
                THEN oh.qty
                ELSE 0
            END
        )::bigint                                                          AS units_sold_30d,
        ROUND(
            SUM(
                CASE
                    WHEN oh.order_date >= (CURRENT_DATE - 30)
                    THEN oh.qty * oh.unit_price_usd
                    ELSE 0
                END
            )::numeric,
            2
        )                                                                  AS gross_revenue_30d_usd
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY oh.product_id
)
SELECT
    pc.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic')                                     AS brand_name,
    pc.l1_category_id,
    -- Live OLTP flash-sale & stock status
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.promo_badge,
    pls.flash_sale_flag,
    -- 12-month & 30-day Iceberg velocity & quality metrics
    COALESCE(iv.units_sold_30d, 0)                                         AS units_sold_30d,
    COALESCE(iv.gross_revenue_30d_usd, 0.00)                               AS gross_revenue_30d_usd,
    COALESCE(iv.units_sold_12m, 0)                                         AS units_sold_12m,
    COALESCE(iv.gross_revenue_12m_usd, 0.00)                               AS gross_revenue_12m_usd,
    ROUND(
        (
            COALESCE(iv.returned_units_12m, 0)::numeric
            / NULLIF(COALESCE(iv.units_sold_12m, 0)::numeric, 0)
        ) * 100.0,
        2
    )                                                                      AS return_rate_12m_pct,
    -- Estimated days of supply at trailing 30-day run rate
    CASE
        WHEN COALESCE(iv.units_sold_30d, 0) > 0
        THEN ROUND((pls.stock_qty::numeric / (iv.units_sold_30d::numeric / 30.0)), 1)
        ELSE NULL
    END                                                                    AS days_of_supply_est,
    -- Estimated 30-day revenue at risk if stockout occurs
    CASE
        WHEN COALESCE(iv.units_sold_30d, 0) > pls.stock_qty
        THEN ROUND(((iv.units_sold_30d - pls.stock_qty) * pls.price_usd)::numeric, 2)
        ELSE 0.00
    END                                                                    AS stockout_risk_usd
FROM product_live_signals AS pls
JOIN product_catalog AS pc
    ON pc.product_id = pls.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
LEFT JOIN iceberg_velocity AS iv
    ON iv.product_id = pls.product_id
WHERE ($1::smallint IS NULL OR pc.l1_category_id = $1::smallint)
  AND (
      pls.stock_status IN ('LOW_STOCK', 'OUT_OF_STOCK')
      OR pls.stock_qty <= $2::int
      OR pls.flash_sale_flag = TRUE
  )
ORDER BY
    stockout_risk_usd DESC,
    COALESCE(iv.gross_revenue_30d_usd, 0.00) DESC,
    pls.stock_qty ASC
LIMIT $3::int;


-- -----------------------------------------------------------------------------
-- QUERY 2: UC-09 Demand Forecasting Probe — Native `ai.forecast()`
-- -----------------------------------------------------------------------------
-- Prerequisites (AlloyDB AI Time-Series Forecasting):
--   1. `google_ml_integration.enable_forecasting = on`
--   2. A registered `ts_forecasting` model endpoint (e.g., TimesFM via Vertex
--      AI Model Garden registered with `google_ml.create_model(...)`).
--
-- Friction Log Protocol (UC-09):
--   Execute this probe inside a short transaction (`SET LOCAL` only). If
--   AlloyDB Express Preview returns an unsupported-flag, missing-function, or
--   unregistered-model error, capture the exact SQLSTATE & message into X-Ray
--   and `docs/novacart_alloydb_express_friction_log.md`, then seamlessly fall
--   back to Query 3 below so the merchandising planner remains operational.
--
-- Parameters:
--   $1::text   — Registered ts_forecasting model_id (e.g., 'timesfm_v2')
--   $2::bigint — Target product_id (embedded cleanly via format() in backend
--                after strict integer validation)
--   $3::int    — Forecast horizon in days (default: 30)
-- -----------------------------------------------------------------------------
-- Example direct SQL invocation (replace <PRODUCT_ID> with validated BIGINT):
SELECT *
FROM ai.forecast(
    model_id      => $1::text,
    source_query  => format(
        'SELECT order_date::timestamp AS order_date, SUM(qty)::double precision AS daily_units
         FROM iceberg_order_history
         WHERE product_id = %s
           AND order_date >= (CURRENT_DATE - 180)
         GROUP BY order_date
         ORDER BY order_date ASC',
        $2::bigint
    ),
    data_col      => 'daily_units',
    timestamp_col => 'order_date',
    horizon       => $3::int
);


-- -----------------------------------------------------------------------------
-- QUERY 3: UC-09 Deterministic In-SQL Seasonal Moving-Average Fallback
-- -----------------------------------------------------------------------------
-- Pure PostgreSQL 18 SQL demand forecast over trailing 180-day GCS Iceberg
-- daily order actuals with day-of-week seasonality, 90% prediction interval
-- bounds, and cumulative stockout detection against live `stock_qty`.
--
-- Parameters:
--   $1::bigint — Target product_id
--   $2::int    — Forecast horizon in days (default: 30)
-- -----------------------------------------------------------------------------
WITH
calendar_180d AS (
    SELECT gs::date AS order_date
    FROM generate_series(
        (CURRENT_DATE - 180)::timestamp,
        (CURRENT_DATE - 1)::timestamp,
        INTERVAL '1 day'
    ) AS gs
),
daily_actuals AS (
    SELECT
        c.order_date,
        EXTRACT(DOW FROM c.order_date)::int AS dow,
        COALESCE(SUM(oh.qty), 0)::double precision AS daily_units
    FROM calendar_180d AS c
    LEFT JOIN iceberg_order_history AS oh
        ON oh.order_date = c.order_date
       AND oh.product_id = $1::bigint
    GROUP BY c.order_date
),
baseline_stats AS (
    SELECT
        AVG(daily_units) AS overall_mean,
        COALESCE(STDDEV_SAMP(daily_units), 0.0) AS overall_stddev,
        AVG(daily_units) FILTER (WHERE order_date >= (CURRENT_DATE - 30)) AS recent_30d_mean
    FROM daily_actuals
),
dow_factors AS (
    SELECT
        da.dow,
        CASE
            WHEN bs.overall_mean > 0
            THEN AVG(da.daily_units) / bs.overall_mean
            ELSE 1.0
        END AS seasonal_index
    FROM daily_actuals AS da
    CROSS JOIN baseline_stats AS bs
    GROUP BY da.dow, bs.overall_mean
),
future_dates AS (
    SELECT gs::date AS forecast_date
    FROM generate_series(
        CURRENT_DATE::timestamp,
        (CURRENT_DATE + ($2::int - 1))::timestamp,
        INTERVAL '1 day'
    ) AS gs
),
projected AS (
    SELECT
        fd.forecast_date,
        -- Blend 65% recent 30-day run rate + 35% 180-day baseline, scaled by DOW seasonality
        GREATEST(
            0.0,
            (0.65 * COALESCE(bs.recent_30d_mean, bs.overall_mean) + 0.35 * bs.overall_mean)
            * COALESCE(df.seasonal_index, 1.0)
        ) AS predicted_units,
        bs.overall_stddev
    FROM future_dates AS fd
    CROSS JOIN baseline_stats AS bs
    LEFT JOIN dow_factors AS df
        ON df.dow = EXTRACT(DOW FROM fd.forecast_date)::int
)
SELECT
    p.forecast_date,
    ROUND(p.predicted_units::numeric, 2)                                   AS predicted_units,
    ROUND(GREATEST(0.0, p.predicted_units - 1.645 * p.overall_stddev)::numeric, 2) AS lower_bound_90,
    ROUND((p.predicted_units + 1.645 * p.overall_stddev)::numeric, 2)      AS upper_bound_90,
    ROUND(SUM(p.predicted_units) OVER (ORDER BY p.forecast_date)::numeric, 2) AS cumulative_demand,
    pls.stock_qty                                                          AS current_stock_qty,
    pls.price_usd                                                          AS current_price_usd,
    (
        SUM(p.predicted_units) OVER (ORDER BY p.forecast_date) > pls.stock_qty
    )                                                                      AS projected_stockout_flag,
    ROUND(
        GREATEST(
            0.0,
            (SUM(p.predicted_units) OVER (ORDER BY p.forecast_date) - pls.stock_qty)
        )::numeric * pls.price_usd,
        2
    )                                                                      AS cumulative_restock_value_usd
FROM projected AS p
JOIN product_live_signals AS pls
    ON pls.product_id = $1::bigint
ORDER BY p.forecast_date ASC;
