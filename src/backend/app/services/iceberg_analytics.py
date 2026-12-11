"""Zero-ETL Direct Iceberg Access Analytics, AI Review Pulse & Lakehouse Merchandising Radar.

Directly implements:
  - UC-07 & UC-09: `GET /api/v1/products/{product_id}/iceberg-analytics`
      * Live OLTP `product_catalog` + `product_live_signals` JOIN GCS `iceberg_order_history`
      * 12m/30d revenue & units, return rate %, top return reasons, monthly trend, regional mix
      * `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` Columnar Engine / Iceberg scan proof
      * 30d demand/stockout forecast with `ai.forecast()` probe & SQL moving-average fallback
  - UC-08: `GET /api/v1/products/{product_id}/review-pulse`
      * In-SQL `ai.analyze_sentiment()` + `ai.agg_summarize()` over GCS `iceberg_customer_reviews`
  - UC-07 & UC-11: `GET /api/v1/iceberg/radar`
      * Lakehouse Merchandising Radar joining live OLTP `product_live_signals` x 250k GCS orders
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any

from app.cache.base import CacheStore
from app.config import Settings
from app.db.alloydb import AlloyDBPool
from app.models.schemas import (
    DemandForecastPoint,
    DemandForecastSummary,
    IcebergExplainProof,
    IcebergRadarResponse,
    MonthlySalesPoint,
    ProductIcebergAnalyticsResponse,
    ProductReviewPulseResponse,
    RadarLeaderboardItem,
    RadarRiskItem,
    RegionalSalesPoint,
    ReturnReasonStat,
    VerifiedReviewSample,
)
from app.services.search_engine import gcs_uri_to_image_key

logger = logging.getLogger(__name__)

# Aligned with db/queries/iceberg_product_analytics.sql (Single-SKU Monthly Trend)
PRODUCT_ICEBERG_MONTHLY_SQL = """
WITH monthly_orders AS (
    SELECT
        date_trunc('month', oh.order_date)::date AS order_month,
        COUNT(*) AS order_count,
        SUM(oh.qty)::bigint AS units_sold,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2) AS gross_revenue_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint AS returned_units
    FROM iceberg_order_history AS oh
    WHERE oh.product_id = %s::bigint
      AND oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY date_trunc('month', oh.order_date)::date
)
SELECT
    mo.order_month,
    mo.order_count,
    mo.units_sold,
    mo.gross_revenue_usd,
    mo.returned_units,
    ROUND((mo.returned_units::numeric / NULLIF(mo.units_sold::numeric, 0)) * 100.0, 2) AS return_rate_pct
FROM monthly_orders AS mo
ORDER BY mo.order_month ASC
""".strip()

# Aligned with db/queries/iceberg_merchandising_radar.sql Query 3 (SQL Seasonal Moving Average)
SQL_MOVING_AVG_FORECAST_SQL = """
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
       AND oh.product_id = %s::bigint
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
            WHEN bs.overall_mean > 0 THEN AVG(da.daily_units) / bs.overall_mean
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
        (CURRENT_DATE + (%s::int - 1))::timestamp,
        INTERVAL '1 day'
    ) AS gs
),
projected AS (
    SELECT
        fd.forecast_date,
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
    ROUND(p.predicted_units::numeric, 2) AS predicted_units,
    ROUND(GREATEST(0.0, p.predicted_units - 1.645 * p.overall_stddev)::numeric, 2) AS lower_bound_90,
    ROUND((p.predicted_units + 1.645 * p.overall_stddev)::numeric, 2) AS upper_bound_90,
    ROUND(SUM(p.predicted_units) OVER (ORDER BY p.forecast_date)::numeric, 2) AS cumulative_demand,
    pls.stock_qty AS current_stock_qty,
    pls.price_usd AS current_price_usd,
    (SUM(p.predicted_units) OVER (ORDER BY p.forecast_date) > pls.stock_qty) AS projected_stockout_flag,
    ROUND(
        GREATEST(0.0, (SUM(p.predicted_units) OVER (ORDER BY p.forecast_date) - pls.stock_qty))::numeric
        * pls.price_usd,
        2
    ) AS cumulative_restock_value_usd
FROM projected AS p
JOIN product_live_signals AS pls
    ON pls.product_id = %s::bigint
ORDER BY p.forecast_date ASC
""".strip()

# Aligned with db/queries/iceberg_review_ai_pulse.sql — tuned for AlloyDB Express PG18:
#   - ai.analyze_sentiment() capped to top 8 verified reviews (keeps latency crisp)
#   - ai.agg_summarize() synthesizes top 12 verified reviews in a single pass
REVIEW_AI_PULSE_SQL = """
WITH
recent_reviews AS (
    SELECT
        r.review_id,
        r.product_id,
        r.rating,
        r.verified_purchase,
        r.review_date,
        r.review_title,
        r.review_text,
        TRIM(CONCAT_WS(' - ', NULLIF(r.review_title, ''), r.review_text)) AS review_body,
        ROW_NUMBER() OVER (ORDER BY r.review_date DESC, r.review_id DESC) AS rn
    FROM iceberg_customer_reviews AS r
    WHERE r.product_id = %s::bigint
      AND r.verified_purchase = TRUE
    ORDER BY r.review_date DESC, r.review_id DESC
    LIMIT %s::int
),
scored_reviews AS (
    SELECT
        rr.product_id,
        lower(btrim(ai.analyze_sentiment(input => rr.review_body)::text)) AS sentiment_label
    FROM recent_reviews AS rr
    WHERE rr.rn <= %s::int
),
sentiment_stats AS (
    SELECT
        sr.product_id,
        COUNT(*)::int AS analyzed_review_count,
        COUNT(*) FILTER (WHERE sr.sentiment_label LIKE '%%positive%%')::int AS positive_count,
        COUNT(*) FILTER (WHERE sr.sentiment_label LIKE '%%negative%%')::int AS negative_count,
        COUNT(*) FILTER (
            WHERE sr.sentiment_label NOT LIKE '%%positive%%'
              AND sr.sentiment_label NOT LIKE '%%negative%%'
        )::int AS neutral_count
    FROM scored_reviews AS sr
    GROUP BY sr.product_id
),
summary_stats AS (
    SELECT
        rr.product_id,
        COUNT(*)::int AS summary_review_count,
        ROUND(AVG(rr.rating)::numeric, 2) AS avg_verified_rating,
        ai.agg_summarize(rr.review_body) AS buyer_consensus_summary
    FROM recent_reviews AS rr
    GROUP BY rr.product_id
)
SELECT
    ss.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pls.price_usd,
    pls.stock_status,
    COALESCE(st.analyzed_review_count, 0)::int AS analyzed_review_count,
    ss.summary_review_count,
    ss.avg_verified_rating,
    COALESCE(st.positive_count, 0)::int AS positive_count,
    COALESCE(st.neutral_count, 0)::int AS neutral_count,
    COALESCE(st.negative_count, 0)::int AS negative_count,
    ROUND((COALESCE(st.positive_count, 0)::numeric / NULLIF(st.analyzed_review_count, 0)) * 100.0, 1) AS positive_pct,
    ROUND((COALESCE(st.negative_count, 0)::numeric / NULLIF(st.analyzed_review_count, 0)) * 100.0, 1) AS negative_pct,
    GREATEST(
        0.0,
        ROUND(
            100.0
            - ROUND((COALESCE(st.positive_count, 0)::numeric / NULLIF(st.analyzed_review_count, 0)) * 100.0, 1)
            - ROUND((COALESCE(st.negative_count, 0)::numeric / NULLIF(st.analyzed_review_count, 0)) * 100.0, 1),
            1
        )
    ) AS neutral_pct,
    ss.buyer_consensus_summary
FROM summary_stats AS ss
LEFT JOIN sentiment_stats AS st
    ON st.product_id = ss.product_id
JOIN product_catalog AS pc
    ON pc.product_id = ss.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
JOIN product_live_signals AS pls
    ON pls.product_id = ss.product_id
""".strip()

# Aligned strictly with db/queries/iceberg_merchandising_radar.sql Query 1
RADAR_RISK_SQL = """
WITH
iceberg_velocity AS (
    SELECT
        oh.product_id,
        SUM(oh.qty)::bigint AS units_sold_12m,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2) AS gross_revenue_12m_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint AS returned_units_12m,
        SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty ELSE 0 END)::bigint AS units_sold_30d,
        ROUND(
            SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty * oh.unit_price_usd ELSE 0 END)::numeric,
            2
        ) AS gross_revenue_30d_usd
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY oh.product_id
)
SELECT
    pc.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pls.price_usd,
    pls.original_price_usd,
    pls.stock_qty,
    pls.stock_status,
    pls.promo_badge,
    pls.flash_sale_flag,
    COALESCE(iv.units_sold_30d, 0) AS units_sold_30d,
    COALESCE(iv.gross_revenue_30d_usd, 0.00) AS gross_revenue_30d_usd,
    COALESCE(iv.units_sold_12m, 0) AS units_sold_12m,
    COALESCE(iv.gross_revenue_12m_usd, 0.00) AS gross_revenue_12m_usd,
    COALESCE(
        ROUND(
            (COALESCE(iv.returned_units_12m, 0)::numeric / NULLIF(COALESCE(iv.units_sold_12m, 0)::numeric, 0)) * 100.0,
            2
        ),
        0.00
    ) AS return_rate_12m_pct,
    CASE
        WHEN COALESCE(iv.units_sold_30d, 0) > 0
        THEN ROUND((pls.stock_qty::numeric / (iv.units_sold_30d::numeric / 30.0)), 1)
        ELSE NULL
    END AS days_of_supply_est,
    CASE
        WHEN COALESCE(iv.units_sold_30d, 0) > pls.stock_qty
        THEN ROUND(((iv.units_sold_30d - pls.stock_qty) * pls.price_usd)::numeric, 2)
        ELSE 0.00
    END AS stockout_risk_usd
FROM product_live_signals AS pls
JOIN product_catalog AS pc
    ON pc.product_id = pls.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
LEFT JOIN category_centroids AS l1c
    ON l1c.category_id = pc.l1_category_id
   AND l1c.category_level = 1
LEFT JOIN iceberg_velocity AS iv
    ON iv.product_id = pls.product_id
WHERE (%s::smallint IS NULL OR pc.l1_category_id = %s::smallint)
  AND (
      pls.stock_status IN ('LOW_STOCK', 'OUT_OF_STOCK')
      OR pls.stock_qty <= %s::int
      OR pls.flash_sale_flag = TRUE
  )
ORDER BY stockout_risk_usd DESC, COALESCE(iv.gross_revenue_30d_usd, 0.00) DESC, pls.stock_qty ASC
LIMIT %s::int
""".strip()

# Aligned strictly with db/queries/iceberg_product_analytics.sql Query 1
RADAR_LEADERBOARD_SQL = """
WITH
iceberg_window AS (
    SELECT
        oh.product_id,
        COUNT(*) AS order_count,
        SUM(oh.qty)::bigint AS units_sold,
        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2) AS gross_revenue_usd,
        SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::bigint AS returned_units,
        (
            SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::double precision
            / NULLIF(SUM(oh.qty)::double precision, 0.0)
        ) AS return_rate_ratio
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - %s::int)
    GROUP BY oh.product_id
),
top_return_reasons AS (
    SELECT DISTINCT ON (oh.product_id)
        oh.product_id,
        oh.return_reason AS primary_return_reason
    FROM iceberg_order_history AS oh
    WHERE oh.order_date >= (CURRENT_DATE - %s::int)
      AND oh.returned_flag = TRUE
      AND NULLIF(btrim(oh.return_reason), '') IS NOT NULL
    GROUP BY oh.product_id, oh.return_reason
    ORDER BY oh.product_id, COUNT(*) DESC, oh.return_reason ASC
)
SELECT
    pc.product_id,
    pc.sku_code,
    pc.title,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pc.image_gcs_uri,
    pls.price_usd,
    pls.stock_qty,
    pls.stock_status,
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
LEFT JOIN category_centroids AS l1c
    ON l1c.category_id = pc.l1_category_id
   AND l1c.category_level = 1
JOIN product_live_signals AS pls
    ON pls.product_id = iw.product_id
LEFT JOIN top_return_reasons AS trr
    ON trr.product_id = iw.product_id
WHERE (%s::smallint IS NULL OR pc.l1_category_id = %s::smallint)
  AND iw.gross_revenue_usd >= %s::numeric(12,2)
  AND COALESCE(iw.return_rate_ratio, 0.0) <= %s::double precision
ORDER BY iw.gross_revenue_usd DESC, iw.units_sold DESC
LIMIT %s::int
""".strip()


def _walk_plan(node: dict[str, Any], acc: list[dict[str, Any]]) -> None:
    acc.append(node)
    for child in node.get("Plans", []) or []:
        _walk_plan(child, acc)


def _extract_iceberg_explain_proof(
    raw_plan: list[dict[str, Any]], local_disk_bytes: int
) -> IcebergExplainProof:
    top_entry = raw_plan[0] if raw_plan else {}
    root = top_entry.get("Plan", {})
    nodes: list[dict[str, Any]] = []
    if root:
        _walk_plan(root, nodes)

    scan_nodes: list[str] = []
    columnar_used = False
    iceberg_used = False

    for n in nodes:
        ntype = str(n.get("Node Type", ""))
        provider = str(n.get("Custom Plan Provider", ""))
        rel = str(n.get("Relation Name", ""))
        label = f"{ntype} ({provider})" if provider else ntype
        if rel:
            label = f"{label} on {rel}"
        blob = json.dumps(n).lower()
        if any(k in blob for k in ("scan", "columnar", "iceberg", "foreign")):
            scan_nodes.append(label)
        if "columnar" in blob:
            columnar_used = True
        if "iceberg" in blob or rel.startswith("iceberg_"):
            iceberg_used = True

    return IcebergExplainProof(
        columnar_engine_used=columnar_used,
        iceberg_scan_used=iceberg_used,
        execution_time_ms=round(float(top_entry.get("Execution Time", 0.0)), 3),
        planning_time_ms=round(float(top_entry.get("Planning Time", 0.0)), 3),
        scan_nodes=scan_nodes,
        iceberg_local_disk_bytes=local_disk_bytes,
    )


class IcebergAnalyticsService:
    """Direct Iceberg Access HTAP analytics, review AI pulse & lakehouse radar."""

    def __init__(
        self,
        settings: Settings,
        db: AlloyDBPool,
        cache: CacheStore | None = None,
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache

    # ------------------------------------------------------------------
    # GET /api/v1/products/{product_id}/iceberg-analytics (UC-07, UC-09)
    # ------------------------------------------------------------------
    async def get_product_iceberg_analytics(
        self,
        product_id: int,
        *,
        horizon_days: int = 30,
        include_explain: bool = True,
    ) -> ProductIcebergAnalyticsResponse:
        cache_key: str | None = None
        if self._cache is not None:
            epoch = await asyncio.to_thread(self._cache.get_signals_epoch)
            cache_key = (
                f"iceberg_analytics:{product_id}:h{horizon_days}:e{int(include_explain)}:ep{epoch}"
            )
            cached, cache_ms = await asyncio.to_thread(self._cache.get_l1_cache, cache_key)
            if cached is not None:
                resp = ProductIcebergAnalyticsResponse(**cached)
                resp.cache_hit = True
                resp.sql_latency_ms = round(cache_ms, 2)
                return resp
        def _run_analytics() -> dict[str, Any]:
            t0 = time.perf_counter()
            with self._db.read_transaction(statement_timeout_ms=30000) as cur:
                # 1. Live OLTP product record
                cur.execute(
                    """
                    SELECT
                        pc.product_id, pc.sku_code, pc.title,
                        COALESCE(bd.brand_name, 'Generic') AS brand_name,
                        pls.price_usd, pls.stock_qty, pls.stock_status
                    FROM product_catalog pc
                    LEFT JOIN brand_dictionary bd ON bd.brand_id = pc.brand_id
                    JOIN product_live_signals pls ON pls.product_id = pc.product_id
                    WHERE pc.product_id = %s::bigint
                    """,
                    (product_id,),
                )
                sku = cur.fetchone()
                if not sku:
                    raise KeyError(f"product_id {product_id} not found.")

                # 2. 0 B local disk proof for iceberg_order_history
                local_bytes = 0
                cur.execute("SAVEPOINT sp_disk")
                try:
                    cur.execute(
                        "SELECT COALESCE(pg_total_relation_size('iceberg_order_history'::regclass), 0)::bigint AS sz"
                    )
                    sz_row = cur.fetchone()
                    local_bytes = int(sz_row["sz"]) if sz_row else 0
                    cur.execute("RELEASE SAVEPOINT sp_disk")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_disk")

                # 3. 12m & 30d KPIs from GCS Iceberg
                cur.execute(
                    """
                    SELECT
                        COUNT(*)::int AS total_orders_12m,
                        COALESCE(SUM(oh.qty), 0)::bigint AS units_sold_12m,
                        COALESCE(ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2), 0.00) AS gross_revenue_12m_usd,
                        COALESCE(SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END), 0)::bigint AS returned_units_12m,
                        COALESCE(
                            ROUND(
                                (SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                                 / NULLIF(SUM(oh.qty)::numeric, 0)) * 100.0,
                                2
                            ),
                            0.00
                        ) AS return_rate_12m_pct,
                        COALESCE(SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty ELSE 0 END), 0)::bigint AS units_sold_30d,
                        COALESCE(
                            ROUND(SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty * oh.unit_price_usd ELSE 0 END)::numeric, 2),
                            0.00
                        ) AS gross_revenue_30d_usd
                    FROM iceberg_order_history AS oh
                    WHERE oh.product_id = %s::bigint
                      AND oh.order_date >= (CURRENT_DATE - 365)
                    """,
                    (product_id,),
                )
                kpis = dict(cur.fetchone() or {})

                # 4. Top return reasons
                cur.execute(
                    """
                    SELECT
                        COALESCE(NULLIF(btrim(oh.return_reason), ''), 'Unspecified') AS return_reason,
                        COUNT(*)::int AS returned_orders,
                        SUM(oh.qty)::bigint AS returned_units
                    FROM iceberg_order_history AS oh
                    WHERE oh.product_id = %s::bigint
                      AND oh.order_date >= (CURRENT_DATE - 365)
                      AND oh.returned_flag = TRUE
                    GROUP BY COALESCE(NULLIF(btrim(oh.return_reason), ''), 'Unspecified')
                    ORDER BY returned_units DESC, return_reason ASC
                    LIMIT 6
                    """,
                    (product_id,),
                )
                reasons = [dict(r) for r in cur.fetchall()]

                # 5. Monthly trend
                cur.execute(PRODUCT_ICEBERG_MONTHLY_SQL, (product_id,))
                monthly = [dict(r) for r in cur.fetchall()]

                # 6. Regional breakdown
                cur.execute(
                    """
                    SELECT
                        oh.region,
                        COUNT(*)::int AS order_count,
                        SUM(oh.qty)::bigint AS units_sold,
                        ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2) AS gross_revenue_usd,
                        COALESCE(
                            ROUND(
                                (SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                                 / NULLIF(SUM(oh.qty)::numeric, 0)) * 100.0,
                                2
                            ),
                            0.00
                        ) AS return_rate_pct
                    FROM iceberg_order_history AS oh
                    WHERE oh.product_id = %s::bigint
                      AND oh.order_date >= (CURRENT_DATE - 365)
                    GROUP BY oh.region
                    ORDER BY gross_revenue_usd DESC, oh.region ASC
                    """,
                    (product_id,),
                )
                regional = [dict(r) for r in cur.fetchall()]

                # 7. EXPLAIN ANALYZE Columnar / Iceberg scan proof
                explain_proof = IcebergExplainProof(iceberg_local_disk_bytes=local_bytes)
                if include_explain:
                    cur.execute("SAVEPOINT sp_explain")
                    try:
                        cur.execute(
                            f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)\n{PRODUCT_ICEBERG_MONTHLY_SQL}",
                            (product_id,),
                        )
                        raw_exp = cur.fetchone()
                        plan_json = list(raw_exp.values())[0] if raw_exp else []
                        if isinstance(plan_json, str):
                            plan_json = json.loads(plan_json)
                        explain_proof = _extract_iceberg_explain_proof(plan_json, local_bytes)
                        cur.execute("RELEASE SAVEPOINT sp_explain")
                    except Exception as exc_exp:
                        cur.execute("ROLLBACK TO SAVEPOINT sp_explain")
                        logger.warning("Iceberg EXPLAIN proof skipped: %s", exc_exp)

                # 8. UC-09 30-day Demand Forecast: probe native ai.forecast() -> SQL moving-avg fallback
                forecast_summary = self._compute_forecast_in_tx(
                    cur,
                    product_id=product_id,
                    horizon_days=horizon_days,
                    current_stock_qty=int(sku["stock_qty"]),
                    current_price_usd=float(sku["price_usd"]),
                )

                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return {
                    "sku": dict(sku),
                    "kpis": kpis,
                    "reasons": reasons,
                    "monthly": monthly,
                    "regional": regional,
                    "explain_proof": explain_proof,
                    "forecast": forecast_summary,
                    "elapsed_ms": elapsed_ms,
                }

        data = await asyncio.to_thread(_run_analytics)
        sku = data["sku"]
        kpis = data["kpis"]
        total_ret_units = sum(int(r["returned_units"]) for r in data["reasons"]) or 1

        resp = ProductIcebergAnalyticsResponse(
            product_id=int(sku["product_id"]),
            sku_code=str(sku["sku_code"]),
            title=str(sku["title"]),
            brand_name=str(sku["brand_name"]),
            current_price_usd=round(float(sku["price_usd"]), 2),
            current_stock_qty=int(sku["stock_qty"]),
            current_stock_status=str(sku["stock_status"]),
            total_orders_12m=int(kpis.get("total_orders_12m") or 0),
            units_sold_12m=int(kpis.get("units_sold_12m") or 0),
            gross_revenue_12m_usd=round(float(kpis.get("gross_revenue_12m_usd") or 0.0), 2),
            returned_units_12m=int(kpis.get("returned_units_12m") or 0),
            return_rate_12m_pct=round(float(kpis.get("return_rate_12m_pct") or 0.0), 2),
            units_sold_30d=int(kpis.get("units_sold_30d") or 0),
            gross_revenue_30d_usd=round(float(kpis.get("gross_revenue_30d_usd") or 0.0), 2),
            top_return_reasons=[
                ReturnReasonStat(
                    return_reason=str(r["return_reason"]),
                    returned_orders=int(r["returned_orders"]),
                    returned_units=int(r["returned_units"]),
                    share_pct=round((int(r["returned_units"]) / total_ret_units) * 100.0, 1),
                )
                for r in data["reasons"]
            ],
            monthly_trend=[
                MonthlySalesPoint(
                    order_month=str(m["order_month"])[:7],
                    order_count=int(m["order_count"]),
                    units_sold=int(m["units_sold"]),
                    gross_revenue_usd=round(float(m["gross_revenue_usd"]), 2),
                    returned_units=int(m["returned_units"]),
                    return_rate_pct=round(float(m["return_rate_pct"] or 0.0), 2),
                )
                for m in data["monthly"]
            ],
            regional_breakdown=[
                RegionalSalesPoint(
                    region=str(rg["region"]),
                    order_count=int(rg["order_count"]),
                    units_sold=int(rg["units_sold"]),
                    gross_revenue_usd=round(float(rg["gross_revenue_usd"]), 2),
                    return_rate_pct=round(float(rg["return_rate_pct"] or 0.0), 2),
                )
                for rg in data["regional"]
            ],
            explain_proof=data["explain_proof"],
            demand_forecast=data["forecast"],
            cache_hit=False,
            sql_latency_ms=data["elapsed_ms"],
        )
        if self._cache is not None and cache_key is not None:
            await asyncio.to_thread(
                self._cache.set_l1_cache,
                cache_key,
                resp.model_dump(),
                self._settings.cache_iceberg_ttl_seconds,
            )
        return resp

    def _compute_forecast_in_tx(
        self,
        cur,
        *,
        product_id: int,
        horizon_days: int,
        current_stock_qty: int,
        current_price_usd: float,
    ) -> DemandForecastSummary:
        """Probe AlloyDB native ai.forecast() inside SAVEPOINT; fall back to SQL seasonal MA."""
        friction_note: str | None = None
        probe_status = "PREVIEW_FALLBACK_LOGGED"

        # Probe native ai.forecast() safely inside SAVEPOINT (validated integer product_id only)
        if self._settings.forecast_model_id:
            cur.execute("SAVEPOINT sp_forecast_probe")
            try:
                cur.execute(
                    """
                    SELECT *
                    FROM ai.forecast(
                        model_id      => %s::text,
                        source_query  => format(
                            'SELECT order_date::timestamp AS order_date, SUM(qty)::double precision AS daily_units FROM iceberg_order_history WHERE product_id = %%s AND order_date >= (CURRENT_DATE - 180) GROUP BY order_date ORDER BY order_date ASC',
                            %s::bigint
                        ),
                        data_col      => 'daily_units',
                        timestamp_col => 'order_date',
                        horizon       => %s::int
                    )
                    """,
                    (self._settings.forecast_model_id, int(product_id), int(horizon_days)),
                )
                fc_rows = [dict(r) for r in cur.fetchall()]
                cur.execute("RELEASE SAVEPOINT sp_forecast_probe")
                if fc_rows:
                    points: list[DemandForecastPoint] = []
                    cum = 0.0
                    stockout_date: str | None = None
                    for r in fc_rows:
                        fdate = str(r.get("forecast_timestamp") or r.get("order_date") or "")[:10]
                        pred = max(0.0, float(r.get("forecast_value") or r.get("predicted_units") or 0.0))
                        lo = max(0.0, float(r.get("prediction_interval_lower_bound") or pred * 0.8))
                        hi = float(r.get("prediction_interval_upper_bound") or pred * 1.2)
                        cum += pred
                        so = cum > current_stock_qty
                        if so and stockout_date is None:
                            stockout_date = fdate
                        restock_val = round(max(0.0, cum - current_stock_qty) * current_price_usd, 2)
                        points.append(
                            DemandForecastPoint(
                                forecast_date=fdate,
                                predicted_units=round(pred, 2),
                                lower_bound_90=round(lo, 2),
                                upper_bound_90=round(hi, 2),
                                cumulative_demand=round(cum, 2),
                                projected_stockout_flag=so,
                                cumulative_restock_value_usd=restock_val,
                            )
                        )
                    restock_units = max(0, int(math.ceil(cum - current_stock_qty)))
                    return DemandForecastSummary(
                        horizon_days=horizon_days,
                        method="NATIVE_AI_FORECAST",
                        probe_status="NATIVE_AI_FORECAST_ACTIVE",
                        total_predicted_units=round(cum, 2),
                        projected_stockout_date=stockout_date,
                        recommended_restock_units=restock_units,
                        recommended_restock_value_usd=round(restock_units * current_price_usd, 2),
                        points=points,
                    )
            except Exception as exc:
                cur.execute("ROLLBACK TO SAVEPOINT sp_forecast_probe")
                cur.execute("RELEASE SAVEPOINT sp_forecast_probe")
                friction_note = f"Native ai.forecast() probe unavailable on this Express instance: {exc}"
                logger.info(friction_note)

        # Deterministic PostgreSQL 18 Seasonal Moving-Average Fallback over 180d Iceberg history
        cur.execute(SQL_MOVING_AVG_FORECAST_SQL, (int(product_id), int(horizon_days), int(product_id)))
        rows = [dict(r) for r in cur.fetchall()]
        points = []
        stockout_date = None
        total_pred = 0.0
        for r in rows:
            fdate = str(r["forecast_date"])[:10]
            pred = float(r["predicted_units"] or 0.0)
            total_pred = float(r["cumulative_demand"] or 0.0)
            so = bool(r["projected_stockout_flag"])
            if so and stockout_date is None:
                stockout_date = fdate
            points.append(
                DemandForecastPoint(
                    forecast_date=fdate,
                    predicted_units=round(pred, 2),
                    lower_bound_90=round(float(r["lower_bound_90"] or 0.0), 2),
                    upper_bound_90=round(float(r["upper_bound_90"] or 0.0), 2),
                    cumulative_demand=round(total_pred, 2),
                    projected_stockout_flag=so,
                    cumulative_restock_value_usd=round(float(r["cumulative_restock_value_usd"] or 0.0), 2),
                )
            )
        restock_units = max(0, int(math.ceil(total_pred - current_stock_qty)))
        return DemandForecastSummary(
            horizon_days=horizon_days,
            method="SQL_SEASONAL_MOVING_AVERAGE",
            probe_status=probe_status,
            friction_note=friction_note,
            total_predicted_units=round(total_pred, 2),
            projected_stockout_date=stockout_date,
            recommended_restock_units=restock_units,
            recommended_restock_value_usd=round(restock_units * current_price_usd, 2),
            points=points,
        )

    # ------------------------------------------------------------------
    # GET /api/v1/products/{product_id}/review-pulse (UC-08)
    # ------------------------------------------------------------------
    async def get_product_review_pulse(
        self, product_id: int, *, max_reviews: int = 12
    ) -> ProductReviewPulseResponse:
        summary_limit = max(1, min(int(max_reviews), 12))
        sentiment_limit = max(1, min(summary_limit, 8))

        cache_key: str | None = None
        if self._cache is not None:
            cache_key = (
                f"review_pulse:{product_id}"
                if summary_limit == 12 and sentiment_limit == 8
                else f"review_pulse:{product_id}:{sentiment_limit}:{summary_limit}"
            )
            cached, cache_ms = await asyncio.to_thread(self._cache.get_l1_cache, cache_key)
            if cached is not None:
                resp = ProductReviewPulseResponse(**cached)
                resp.cache_hit = True
                resp.sql_latency_ms = round(cache_ms, 2)
                return resp

        def _run_pulse() -> dict[str, Any]:
            t0 = time.perf_counter()
            with self._db.read_transaction(
                statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
                ai_function_acceleration=True,
            ) as cur:
                # Fetch SKU metadata & 0 B local disk proof
                cur.execute(
                    """
                    SELECT pc.product_id, pc.sku_code, pc.title,
                           COALESCE(bd.brand_name, 'Generic') AS brand_name,
                           pls.price_usd, pls.stock_status
                    FROM product_catalog pc
                    LEFT JOIN brand_dictionary bd ON bd.brand_id = pc.brand_id
                    JOIN product_live_signals pls ON pls.product_id = pc.product_id
                    WHERE pc.product_id = %s::bigint
                    """,
                    (product_id,),
                )
                sku = cur.fetchone()
                if not sku:
                    raise KeyError(f"product_id {product_id} not found.")

                local_bytes = 0
                cur.execute("SAVEPOINT sp_rev_disk")
                try:
                    cur.execute(
                        "SELECT COALESCE(pg_total_relation_size('iceberg_customer_reviews'::regclass), 0)::bigint AS sz"
                    )
                    szr = cur.fetchone()
                    local_bytes = int(szr["sz"]) if szr else 0
                    cur.execute("RELEASE SAVEPOINT sp_rev_disk")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_rev_disk")

                # Fetch up to 6 recent verified review snippets directly from GCS Iceberg
                cur.execute(
                    """
                    SELECT review_id, rating, review_date, review_title, review_text, verified_purchase
                    FROM iceberg_customer_reviews
                    WHERE product_id = %s::bigint
                      AND verified_purchase = TRUE
                    ORDER BY review_date DESC, review_id DESC
                    LIMIT 6
                    """,
                    (product_id,),
                )
                samples = [dict(r) for r in cur.fetchall()]

                # Execute UC-08 in-SQL ai.analyze_sentiment() (top 8) + ai.agg_summarize() (top 12)
                pulse_row: dict[str, Any] | None = None
                ai_err: str | None = None
                cur.execute("SAVEPOINT sp_pulse_ai")
                try:
                    cur.execute(
                        REVIEW_AI_PULSE_SQL,
                        (product_id, summary_limit, sentiment_limit),
                    )
                    pr = cur.fetchone()
                    pulse_row = dict(pr) if pr else None
                    cur.execute("RELEASE SAVEPOINT sp_pulse_ai")
                except Exception as exc:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_pulse_ai")
                    ai_err = str(exc)

                # If AI failed, compute rating-based sentiment proxy from GCS Iceberg reviews cleanly
                fallback_stats: dict[str, Any] | None = None
                if pulse_row is None and ai_err is not None:
                    cur.execute(
                        """
                        WITH bounded AS (
                            SELECT rating
                            FROM iceberg_customer_reviews
                            WHERE product_id = %s::bigint AND verified_purchase = TRUE
                            ORDER BY review_date DESC, review_id DESC
                            LIMIT %s::int
                        )
                        SELECT
                            COUNT(*)::int AS cnt,
                            COALESCE(ROUND(AVG(rating)::numeric, 2), 0.00) AS avg_rating,
                            COUNT(*) FILTER (WHERE rating >= 4)::int AS pos,
                            COUNT(*) FILTER (WHERE rating = 3)::int AS neu,
                            COUNT(*) FILTER (WHERE rating <= 2)::int AS neg
                        FROM bounded
                        """,
                        (product_id, summary_limit),
                    )
                    fallback_stats = dict(cur.fetchone() or {})

                return {
                    "sku": dict(sku),
                    "local_bytes": local_bytes,
                    "samples": samples,
                    "pulse": pulse_row,
                    "fallback_stats": fallback_stats,
                    "ai_err": ai_err,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        data = await asyncio.to_thread(_run_pulse)
        sku = data["sku"]
        sample_models = [
            VerifiedReviewSample(
                review_id=int(s["review_id"]),
                rating=int(s["rating"]),
                review_date=str(s["review_date"])[:10],
                review_title=str(s.get("review_title") or ""),
                review_text=str(s.get("review_text") or ""),
                verified_purchase=bool(s.get("verified_purchase", True)),
            )
            for s in data["samples"]
        ]

        if data["pulse"] is not None:
            pr = data["pulse"]
            resp = ProductReviewPulseResponse(
                status="OK",
                product_id=int(sku["product_id"]),
                sku_code=str(sku["sku_code"]),
                title=str(sku["title"]),
                brand_name=str(sku["brand_name"]),
                price_usd=round(float(sku["price_usd"]), 2),
                stock_status=str(sku["stock_status"]),
                ai_functions_model_id=self._settings.ai_functions_model_id,
                analyzed_review_count=int(pr["analyzed_review_count"]),
                summary_review_count=int(
                    pr.get("summary_review_count") or pr["analyzed_review_count"]
                ),
                avg_verified_rating=round(float(pr["avg_verified_rating"]), 2),
                positive_count=int(pr["positive_count"]),
                neutral_count=int(pr["neutral_count"]),
                negative_count=int(pr["negative_count"]),
                positive_pct=round(float(pr["positive_pct"] or 0.0), 1),
                neutral_pct=round(float(pr["neutral_pct"] or 0.0), 1),
                negative_pct=round(float(pr["negative_pct"] or 0.0), 1),
                buyer_consensus_summary=str(pr.get("buyer_consensus_summary") or "").strip(),
                sample_reviews=sample_models,
                iceberg_reviews_local_disk_bytes=int(data["local_bytes"]),
                cache_hit=False,
                sql_latency_ms=float(data["elapsed_ms"]),
                sql_executed=REVIEW_AI_PULSE_SQL,
            )
            if self._cache is not None and cache_key is not None:
                await asyncio.to_thread(
                    self._cache.set_l1_cache,
                    cache_key,
                    resp.model_dump(),
                    self._settings.cache_review_pulse_ttl_seconds,
                )
            return resp

        if data["ai_err"] is None:
            resp = ProductReviewPulseResponse(
                status="NO_REVIEWS",
                product_id=int(sku["product_id"]),
                sku_code=str(sku["sku_code"]),
                title=str(sku["title"]),
                brand_name=str(sku["brand_name"]),
                price_usd=round(float(sku["price_usd"]), 2),
                stock_status=str(sku["stock_status"]),
                ai_functions_model_id=self._settings.ai_functions_model_id,
                analyzed_review_count=0,
                summary_review_count=0,
                avg_verified_rating=0.0,
                positive_count=0,
                neutral_count=0,
                negative_count=0,
                positive_pct=0.0,
                neutral_pct=0.0,
                negative_pct=0.0,
                buyer_consensus_summary="No verified customer reviews recorded in GCS Iceberg for this SKU yet.",
                sample_reviews=[],
                iceberg_reviews_local_disk_bytes=int(data["local_bytes"]),
                cache_hit=False,
                sql_latency_ms=float(data["elapsed_ms"]),
                sql_executed=REVIEW_AI_PULSE_SQL,
            )
            if self._cache is not None and cache_key is not None:
                await asyncio.to_thread(
                    self._cache.set_l1_cache,
                    cache_key,
                    resp.model_dump(),
                    self._settings.cache_review_pulse_ttl_seconds,
                )
            return resp

        fs = data["fallback_stats"] or {}
        cnt = int(fs.get("cnt") or 0)
        pos = int(fs.get("pos") or 0)
        neg = int(fs.get("neg") or 0)
        neu = int(fs.get("neu") or 0)
        pos_pct = round((pos / cnt) * 100.0, 1) if cnt else 0.0
        neg_pct = round((neg / cnt) * 100.0, 1) if cnt else 0.0
        neu_pct = max(0.0, round(100.0 - pos_pct - neg_pct, 1)) if cnt else 0.0

        return ProductReviewPulseResponse(
            status="DEGRADED_FALLBACK",
            product_id=int(sku["product_id"]),
            sku_code=str(sku["sku_code"]),
            title=str(sku["title"]),
            brand_name=str(sku["brand_name"]),
            price_usd=round(float(sku["price_usd"]), 2),
            stock_status=str(sku["stock_status"]),
            ai_functions_model_id=self._settings.ai_functions_model_id,
            analyzed_review_count=cnt,
            summary_review_count=cnt,
            avg_verified_rating=round(float(fs.get("avg_rating") or 0.0), 2),
            positive_count=pos,
            neutral_count=neu,
            negative_count=neg,
            positive_pct=pos_pct,
            neutral_pct=neu_pct,
            negative_pct=neg_pct,
            buyer_consensus_summary=(
                f"Verified GCS Iceberg rating fallback ({cnt} reviews, avg {float(fs.get('avg_rating') or 0.0):.2f}/5); "
                f"in-SQL AI summarization encountered an error."
            ),
            sample_reviews=sample_models,
            iceberg_reviews_local_disk_bytes=int(data["local_bytes"]),
            cache_hit=False,
            sql_latency_ms=float(data["elapsed_ms"]),
            error_detail=str(data["ai_err"]),
            sql_executed=REVIEW_AI_PULSE_SQL,
        )

    # ------------------------------------------------------------------
    # GET /api/v1/iceberg/radar (Lakehouse Merchandising Radar — UC-07/11)
    # ------------------------------------------------------------------
    async def get_lakehouse_radar(
        self,
        *,
        l1_category_id: int | None = None,
        low_stock_threshold: int = 25,
        limit: int = 25,
        lookback_days: int = 90,
        min_revenue_usd: float = 0.0,
        max_return_rate_pct: float = 100.0,
    ) -> IcebergRadarResponse:
        cache_key: str | None = None
        if self._cache is not None:
            epoch = await asyncio.to_thread(self._cache.get_signals_epoch)
            cache_key = (
                f"iceberg_radar:l1{l1_category_id}:th{low_stock_threshold}:lim{limit}:"
                f"lb{lookback_days}:mr{round(float(min_revenue_usd), 2)}:"
                f"mrr{round(float(max_return_rate_pct), 2)}:ep{epoch}"
            )
            cached, cache_ms = await asyncio.to_thread(self._cache.get_l1_cache, cache_key)
            if cached is not None:
                resp = IcebergRadarResponse(**cached)
                resp.cache_hit = True
                resp.sql_latency_ms = round(cache_ms, 2)
                return resp

        def _exec_radar() -> dict[str, Any]:
            t0 = time.perf_counter()
            with self._db.read_transaction(statement_timeout_ms=30000) as cur:
                local_bytes = 0
                cur.execute("SAVEPOINT sp_radar_disk")
                try:
                    cur.execute(
                        "SELECT COALESCE(pg_total_relation_size('iceberg_order_history'::regclass), 0)::bigint AS sz"
                    )
                    szr = cur.fetchone()
                    local_bytes = int(szr["sz"]) if szr else 0
                    cur.execute("RELEASE SAVEPOINT sp_radar_disk")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_radar_disk")

                cur.execute(
                    RADAR_RISK_SQL,
                    (l1_category_id, l1_category_id, int(low_stock_threshold), int(limit)),
                )
                risk_rows = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    RADAR_LEADERBOARD_SQL,
                    (
                        int(lookback_days),
                        int(lookback_days),
                        l1_category_id,
                        l1_category_id,
                        round(float(min_revenue_usd), 2),
                        round(float(max_return_rate_pct) / 100.0, 4),
                        int(limit),
                    ),
                )
                lb_rows = [dict(r) for r in cur.fetchall()]

            return {
                "local_bytes": local_bytes,
                "risk_rows": risk_rows,
                "lb_rows": lb_rows,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        data = await asyncio.to_thread(_exec_radar)
        risk_items = [
            RadarRiskItem(
                product_id=int(r["product_id"]),
                sku_code=str(r["sku_code"]),
                title=str(r["title"]),
                brand_name=str(r["brand_name"]),
                l1_category_id=int(r["l1_category_id"]),
                l1_category_name=str(r["l1_category_name"]),
                price_usd=round(float(r["price_usd"]), 2),
                original_price_usd=round(float(r["original_price_usd"]), 2),
                stock_qty=int(r["stock_qty"]),
                stock_status=str(r["stock_status"]),
                promo_badge=r.get("promo_badge"),
                flash_sale_flag=bool(r.get("flash_sale_flag", False)),
                units_sold_30d=int(r["units_sold_30d"]),
                gross_revenue_30d_usd=round(float(r["gross_revenue_30d_usd"]), 2),
                units_sold_12m=int(r["units_sold_12m"]),
                gross_revenue_12m_usd=round(float(r["gross_revenue_12m_usd"]), 2),
                return_rate_12m_pct=round(float(r["return_rate_12m_pct"] or 0.0), 2),
                days_of_supply_est=(
                    round(float(r["days_of_supply_est"]), 1)
                    if r.get("days_of_supply_est") is not None
                    else None
                ),
                stockout_risk_usd=round(float(r["stockout_risk_usd"] or 0.0), 2),
            )
            for r in data["risk_rows"]
        ]
        leaderboard = [
            RadarLeaderboardItem(
                product_id=int(r["product_id"]),
                sku_code=str(r["sku_code"]),
                title=str(r["title"]),
                brand_name=str(r["brand_name"]),
                l1_category_id=int(r["l1_category_id"]),
                l1_category_name=str(r["l1_category_name"]),
                image_key=gcs_uri_to_image_key(str(r["image_gcs_uri"])),
                price_usd=round(float(r["price_usd"]), 2),
                stock_qty=int(r["stock_qty"]),
                stock_status=str(r["stock_status"]),
                order_count=int(r["order_count"]),
                units_sold=int(r["units_sold"]),
                gross_revenue_usd=round(float(r["gross_revenue_usd"]), 2),
                returned_units=int(r["returned_units"]),
                return_rate_pct=round(float(r["return_rate_pct"] or 0.0), 2),
                primary_return_reason=r.get("primary_return_reason"),
            )
            for r in data["lb_rows"]
        ]
        total_risk = round(sum(it.stockout_risk_usd for it in risk_items), 2)

        resp = IcebergRadarResponse(
            lookback_days=lookback_days,
            low_stock_threshold=low_stock_threshold,
            l1_category_id=l1_category_id,
            flagged_sku_count=len(risk_items),
            total_stockout_risk_usd=total_risk,
            iceberg_orders_local_disk_bytes=int(data["local_bytes"]),
            risk_items=risk_items,
            revenue_leaderboard=leaderboard,
            cache_hit=False,
            sql_latency_ms=float(data["elapsed_ms"]),
        )
        if self._cache is not None and cache_key is not None:
            await asyncio.to_thread(
                self._cache.set_l1_cache,
                cache_key,
                resp.model_dump(),
                self._settings.cache_iceberg_ttl_seconds,
            )
        return resp
