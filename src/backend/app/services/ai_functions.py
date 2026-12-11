"""In-SQL AlloyDB AI Functions Workbench: Smart Batch Benchmark, Catalog Studio & Smart Compare.

Directly implements:
  - UC-04: `POST /api/v1/ai/smart-batch-benchmark` (head-to-head `ai.if()` with
           `SET LOCAL google_ml_integration.enable_ai_function_acceleration = off` vs `on`)
  - UC-06: `POST /api/v1/ai/catalog-studio` (`ai.classify()`, `ai.extract()`, `ai.generate()`
           directly inside PostgreSQL 18 SQL + optional live 3-table SKU onboarding)
  - UC-06/07: `POST /api/v1/ai/compare` (`ai.generate()` comparing 2-4 SKUs grounded in live
           OLTP USD price/stock + 12-month GCS Iceberg return rate)
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
import uuid
from typing import Any

from app.cache.base import CacheStore
from app.config import Settings
from app.db.alloydb import AlloyDBPool
from app.models.schemas import (
    CatalogStudioRequest,
    CatalogStudioResponse,
    ComparedSkuMetric,
    PublishedSkuSummary,
    SmartBatchBenchmarkRequest,
    SmartBatchBenchmarkResponse,
    SmartBatchCandidateComparison,
    SmartCompareRequest,
    SmartCompareResponse,
)
from app.services.embedding.base import EmbeddingProvider
from app.services.intent_router import IntentRouter
from app.services.search_engine import (
    build_ai_if_batch_sql,
    build_hybrid_search_sql,
    vector_to_pg_literal,
)
from app.services.text_normalizer import (
    build_catalog_search_text_nfkc,
    normalize_search_query,
    parse_usd_budget,
    sha256_hex,
)

logger = logging.getLogger(__name__)

# Query 1A from db/queries/ai_catalog_studio.sql
CATALOG_STUDIO_EXISTING_SQL = """
WITH target_sku AS (
    SELECT
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pc.description,
        pls.price_usd,
        CONCAT_WS(
            E'\\n',
            'Title: ' || pc.title,
            'Brand: ' || COALESCE(bd.brand_name, 'Generic'),
            'Price: $' || pls.price_usd::text,
            'Specs: ' || pc.specs_short,
            'Description: ' || pc.description
        ) AS enrichment_input
    FROM product_catalog AS pc
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = pc.product_id
    WHERE pc.product_id = %s::bigint
)
SELECT
    t.product_id,
    t.sku_code,
    t.title,
    t.brand_name,
    t.price_usd,
    ai.classify(
        input       => t.enrichment_input,
        categories  => ARRAY[
            'Commute', 'Outdoor', 'Home Office', 'Kitchen',
            'Fitness', 'Giftable', 'Travel', 'Dorm Safe', 'Eco-Friendly'
        ],
        output_mode => 'multi'
    ) AS occasion_tags,
    ai.extract(
        input         => t.enrichment_input,
        output_schema => '{"material": {"type": "string"}, "capacity_or_size": {"type": "string"}, "key_feature": {"type": "string"}, "care_instructions": {"type": "string"}, "bpa_free_or_eco": {"type": "string"}}'
    ) AS extracted_specs_json,
    ai.generate(
        prompt => format(
            'Write one crisp, factual e-commerce value sentence (max 28 words) explaining why shoppers love this product, grounded strictly in the provided facts without inventing specs: %%s',
            t.enrichment_input
        )
    ) AS buyer_pitch
FROM target_sku AS t
""".strip()

# Query 1B from db/queries/ai_catalog_studio.sql
CATALOG_STUDIO_BLURB_SQL = """
WITH vendor_input AS (
    SELECT
        %s::text AS raw_blurb,
        %s::numeric(10,2) AS price_usd,
        format('Price: $%%s | Vendor Copy: %%s', %s::numeric(10,2), %s::text) AS full_text
)
SELECT
    v.price_usd,
    ai.classify(
        input       => v.full_text,
        categories  => ARRAY[
            'Electronics & Appliances',
            'Home & Living',
            'Footwear & Bags',
            'Kitchen & Dining',
            'Health & Personal Care',
            'Apparel & Accessories',
            'Beauty & Grooming',
            'Sports & Outdoors'
        ],
        output_mode => 'single'
    ) AS predicted_category,
    ai.classify(
        input       => v.full_text,
        categories  => ARRAY[
            'Commute', 'Outdoor', 'Home Office', 'Kitchen',
            'Fitness', 'Giftable', 'Travel', 'Dorm Safe'
        ],
        output_mode => 'multi'
    ) AS occasion_tags,
    ai.extract(
        input         => v.full_text,
        output_schema => '{"brand": {"type": "string"}, "color": {"type": "string"}, "material": {"type": "string"}, "dimensions_or_capacity": {"type": "string"}, "key_features": {"type": "array", "items": {"type": "string"}}}'
    ) AS extracted_specs_json,
    ai.generate(
        prompt => format(
            'Rewrite this vendor copy into a clean, concise 1-sentence NovaCart storefront tagline (max 25 words, strictly factual): %%s',
            v.full_text
        )
    ) AS buyer_pitch
FROM vendor_input AS v
""".strip()

# Query 2 from db/queries/ai_catalog_studio.sql — Atomic 3-Table Onboarding INSERT
CATALOG_STUDIO_INSERT_SQL = """
WITH ins_catalog AS (
    INSERT INTO product_catalog (
        product_id,
        sku_code,
        title,
        description,
        specs_short,
        specs_json,
        image_gcs_uri,
        l1_category_id,
        l2_category_id,
        brand_id,
        color_group,
        fulfillment_badge,
        search_text_nfkc,
        content_hash
    )
    VALUES (
        %s::bigint, %s::text, %s::text, %s::text, %s::text, %s::jsonb,
        %s::text, %s::smallint, %s::int, %s::int, %s::text, %s::text,
        %s::text, %s::text
    )
    RETURNING product_id, sku_code, title
),
ins_vectors AS (
    INSERT INTO product_vectors (
        product_id,
        l1_category_id,
        l2_category_id,
        brand_id,
        color_group,
        is_active,
        multimodal_embedding,
        image_embedding,
        vector_hash
    )
    SELECT
        ic.product_id,
        %s::smallint, %s::int, %s::int, %s::text, TRUE,
        %s::vector(768), %s::vector(768), %s::text
    FROM ins_catalog AS ic
    RETURNING product_id
),
ins_signals AS (
    INSERT INTO product_live_signals (
        product_id,
        price_usd,
        original_price_usd,
        stock_qty,
        stock_status,
        stock_factor,
        promo_badge,
        flash_sale_flag
    )
    SELECT
        iv.product_id,
        %s::numeric(10,2),
        %s::numeric(10,2),
        %s::int,
        CASE
            WHEN %s::int = 0  THEN 'OUT_OF_STOCK'
            WHEN %s::int <= 10 THEN 'LOW_STOCK'
            ELSE 'IN_STOCK'
        END,
        CASE
            WHEN %s::int = 0  THEN 0.20::real
            WHEN %s::int <= 10 THEN 0.85::real
            ELSE 1.00::real
        END,
        'New Arrival',
        FALSE
    FROM ins_vectors AS iv
    RETURNING product_id, price_usd, stock_qty, stock_status
)
SELECT
    ic.product_id,
    ic.sku_code,
    ic.title,
    isig.price_usd,
    isig.stock_qty,
    isig.stock_status
FROM ins_catalog AS ic
JOIN ins_signals AS isig
    ON isig.product_id = ic.product_id
""".strip()

# Aligned strictly with db/queries/ai_smart_compare.sql
SMART_COMPARE_SQL = """
WITH
selected_skus AS (
    SELECT
        u.ord::int AS slot_idx,
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pls.price_usd,
        pls.original_price_usd,
        pls.stock_qty,
        pls.stock_status,
        pls.rating_avg,
        pls.rating_count
    FROM UNNEST(%s::bigint[]) WITH ORDINALITY AS u(product_id, ord)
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
        SUM(oh.qty)::bigint AS units_sold_12m,
        ROUND(
            (
                SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                / NULLIF(SUM(oh.qty)::numeric, 0)
            ) * 100.0,
            2
        ) AS return_rate_12m_pct
    FROM iceberg_order_history AS oh
    WHERE oh.product_id = ANY(%s::bigint[])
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
        COALESCE(iq.units_sold_12m, 0) AS units_sold_12m,
        COALESCE(iq.return_rate_12m_pct, 0.00) AS return_rate_12m_pct,
        format(
            'Option %%s [%%s]: %%s by %%s | Price: $%%s (List: $%%s) | Stock: %%s (%%s units) | Rating: %%s/5 (%%s ratings) | 12m Sold: %%s units | 12m Return Rate: %%s%%%% | Specs: %%s',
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
        STRING_AGG(cr.grounded_dossier, E'\\n' ORDER BY cr.slot_idx) AS dossier_text
    FROM comparison_rows AS cr
)
SELECT
    cb.compared_count,
    cb.sku_metrics_json,
    ai.generate(
        prompt => format(
            'You are a concise e-commerce shopping advisor. Compare these products using ONLY the provided prices, stock statuses, specs, and 12-month Iceberg return rates. Shopper priority: %%s. Provide (1) Best Overall Pick, (2) Best Value Pick, and (3) Key Trade-offs in 4 concise bullet points.\\n\\nProducts:\\n%%s',
            COALESCE(NULLIF(btrim(%s::text), ''), 'best overall quality, durability, and USD value'),
            cb.dossier_text
        )
    ) AS ai_comparison_verdict
FROM comparison_bundle AS cb
WHERE cb.compared_count >= 2
""".strip()


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"raw_text": raw.strip()}
    return {}


def _parse_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except json.JSONDecodeError:
                pass
        return [part.strip() for part in s.split(",") if part.strip()]
    return [str(raw)]


class AIFunctionsService:
    """Executes AlloyDB Express in-SQL AI Functions workbenches (UC-04, UC-06)."""

    def __init__(
        self,
        settings: Settings,
        db: AlloyDBPool,
        cache: CacheStore,
        embedder: EmbeddingProvider,
        router: IntentRouter,
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._embedder = embedder
        self._router = router

    # ------------------------------------------------------------------
    # POST /api/v1/ai/smart-batch-benchmark (UC-04 Head-to-Head A/B)
    # ------------------------------------------------------------------
    async def run_smart_batch_benchmark(
        self, req: SmartBatchBenchmarkRequest
    ) -> SmartBatchBenchmarkResponse:
        # 1. Resolve deterministic candidate product_id[] array
        product_ids: list[int] = list(dict.fromkeys(int(x) for x in (req.product_ids or [])))
        if not product_ids:
            _, parsed_max = parse_usd_budget(req.query)
            eff_max = req.max_price_usd if req.max_price_usd is not None else parsed_max
            nq = normalize_search_query(req.query)
            decision = self._router.classify(req.query, normalized=nq)
            emb = await asyncio.to_thread(self._embedder.embed_text, req.query)
            hyb = build_hybrid_search_sql(
                lexical_mode="bm25",
                vec_literal=vector_to_pg_literal(emb.vector),
                query_tsv=nq.query_tsv,
                query_trgm=nq.query_trgm,
                w_kw=decision.w_kw,
                w_vec=decision.w_vec,
                vector_column="multimodal_embedding",
                rrf_k=decision.rrf_k or self._settings.rrf_k,
                pool_limit=req.candidate_count,
                max_price_usd=eff_max,
                in_stock_only=True,
            )

            def _fetch_ids() -> list[int]:
                with self._db.read_transaction(
                    scann_num_leaves=self._settings.scann_num_leaves_to_search,
                    scann_pre_reordering=self._settings.scann_pre_reordering_num_neighbors,
                    statement_timeout_ms=15000,
                ) as cur:
                    cur.execute(hyb.sql, hyb.params)
                    return [int(r["product_id"]) for r in cur.fetchall()]

            product_ids = await asyncio.to_thread(_fetch_ids)

        product_ids = product_ids[: req.candidate_count]
        if not product_ids:
            return SmartBatchBenchmarkResponse(
                status="DEGRADED_PREVIEW_ERROR",
                query=req.query,
                criterion=req.criterion,
                ai_functions_model_id=self._settings.ai_functions_model_id,
                candidate_count=0,
                unbatched_ms=0.0,
                batched_ms=0.0,
                estimated_rpc_calls_unbatched=0,
                estimated_rpc_calls_batched=0,
                error_detail="No candidate products found matching the query/budget constraints.",
                sql_executed=build_ai_if_batch_sql(),
            )

        sql = build_ai_if_batch_sql()
        guc_warnings: list[str] = []
        ai_timeout_ms = self._settings.ai_functions_sql_timeout_ms

        def _set_local_accel(cur: Any, accelerate: bool) -> None:
            flag = "on" if accelerate else "off"
            cur.execute("SAVEPOINT sp_sb_accel")
            try:
                cur.execute(
                    f"SET LOCAL google_ml_integration.enable_ai_function_acceleration = {flag}"
                )
                cur.execute("RELEASE SAVEPOINT sp_sb_accel")
            except Exception as exc_guc:
                cur.execute("ROLLBACK TO SAVEPOINT sp_sb_accel")
                cur.execute("RELEASE SAVEPOINT sp_sb_accel")
                msg = (
                    f"Optional GUC google_ml_integration.enable_ai_function_acceleration={flag} "
                    f"unavailable: {exc_guc}"
                )
                logger.warning(msg)
                guc_warnings.append(msg)

        def _run_ab_on_same_session() -> tuple[float, list[dict[str, Any]], float, list[dict[str, Any]], float]:
            """Run 1-row warm-up, OFF (row-by-row), and ON (Smart Batching) on the SAME warm DB session."""
            with self._db.read_transaction(statement_timeout_ms=ai_timeout_ms) as cur:
                # 1. 1-row warm-up (eliminates ~21s first-session Vertex AI init penalty; excluded from A/B timing)
                t_warm = time.perf_counter()
                cur.execute("SAVEPOINT sp_sb_warmup")
                try:
                    cur.execute("SELECT ai.generate(prompt => 'ok') AS warmup_ok")
                    cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT sp_sb_warmup")
                except Exception as exc_warm:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_sb_warmup")
                    cur.execute("RELEASE SAVEPOINT sp_sb_warmup")
                    logger.info("Smart-batch warm-up probe skipped cleanly: %s", exc_warm)
                w_ms = round((time.perf_counter() - t_warm) * 1000.0, 2)

                # 2. Execute OFF (row-by-row) FIRST on the warmed session
                _set_local_accel(cur, False)
                t_off = time.perf_counter()
                cur.execute(sql, (product_ids, req.criterion))
                off_rows = [dict(r) for r in cur.fetchall()]
                off_ms = round((time.perf_counter() - t_off) * 1000.0, 2)

                # 3. Execute ON (Smart Batching) SECOND on the exact same warmed session
                _set_local_accel(cur, True)
                t_on = time.perf_counter()
                cur.execute(sql, (product_ids, req.criterion))
                on_rows = [dict(r) for r in cur.fetchall()]
                on_ms = round((time.perf_counter() - t_on) * 1000.0, 2)

                return w_ms, off_rows, off_ms, on_rows, on_ms

        warmup_ms = 0.0
        try:
            warmup_ms, unbatched_rows, unbatched_ms, batched_rows, batched_ms = (
                await asyncio.to_thread(_run_ab_on_same_session)
            )
        except Exception as exc:
            logger.warning("Smart-batch ai.if() benchmark error: %s", exc)
            return SmartBatchBenchmarkResponse(
                status="DEGRADED_PREVIEW_ERROR",
                query=req.query,
                criterion=req.criterion,
                ai_functions_model_id=self._settings.ai_functions_model_id,
                candidate_count=len(product_ids),
                warmup_ms=warmup_ms,
                unbatched_ms=0.0,
                batched_ms=0.0,
                smart_batch_off_ms=0.0,
                smart_batch_on_ms=0.0,
                estimated_rpc_calls_unbatched=len(product_ids),
                estimated_rpc_calls_batched=max(1, math.ceil(len(product_ids) / 10)),
                guc_warnings=guc_warnings,
                error_detail=str(exc),
                sql_executed=sql,
            )

        batched_by_pid = {int(r["product_id"]): bool(r["ai_if_passed"]) for r in batched_rows}
        comparisons: list[SmartBatchCandidateComparison] = []
        consistent_count = 0
        passed_unbatched = 0
        passed_batched = 0

        for r in unbatched_rows:
            pid = int(r["product_id"])
            p_off = bool(r["ai_if_passed"])
            p_on = batched_by_pid.get(pid, p_off)
            if p_off:
                passed_unbatched += 1
            if p_on:
                passed_batched += 1
            same = p_off == p_on
            if same:
                consistent_count += 1
            comparisons.append(
                SmartBatchCandidateComparison(
                    input_pos=int(r["input_pos"]),
                    product_id=pid,
                    sku_code=str(r["sku_code"]),
                    title=str(r["title"]),
                    price_usd=round(float(r["price_usd"]), 2),
                    passed_unbatched=p_off,
                    passed_batched=p_on,
                    verdict_consistent=same,
                )
            )

        total_eval = len(comparisons)
        speedup = round(unbatched_ms / batched_ms, 2) if batched_ms > 0 else None
        consistency_pct = round((consistent_count / total_eval) * 100.0, 1) if total_eval > 0 else 100.0

        return SmartBatchBenchmarkResponse(
            status="OK",
            query=req.query,
            criterion=req.criterion,
            ai_functions_model_id=self._settings.ai_functions_model_id,
            candidate_count=total_eval,
            warmup_ms=warmup_ms,
            unbatched_ms=unbatched_ms,
            batched_ms=batched_ms,
            smart_batch_off_ms=unbatched_ms,
            smart_batch_on_ms=batched_ms,
            speedup_ratio=speedup,
            time_saved_ms=round(max(0.0, unbatched_ms - batched_ms), 2),
            passed_count_unbatched=passed_unbatched,
            passed_count_batched=passed_batched,
            consistency_pct=consistency_pct,
            estimated_rpc_calls_unbatched=total_eval,
            estimated_rpc_calls_batched=max(1, math.ceil(total_eval / 10)),
            candidates=comparisons,
            guc_warnings=guc_warnings,
            sql_executed=sql,
        )

    # ------------------------------------------------------------------
    # POST /api/v1/ai/catalog-studio (UC-06: classify / extract / generate + insert)
    # ------------------------------------------------------------------
    async def run_catalog_studio(self, req: CatalogStudioRequest) -> CatalogStudioResponse:
        guc_warnings: list[str] = []
        errors: list[str] = []
        fn_statuses: dict[str, str] = {}

        if req.product_id is not None:
            mode = "existing_sku"
            sql_used = CATALOG_STUDIO_EXISTING_SQL

            def _enrich_existing() -> tuple[dict[str, Any] | None, float]:
                t0 = time.perf_counter()
                with self._db.read_transaction(
                    statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
                    ai_function_acceleration=True,
                    preview_ai_functions=True,
                    guc_warnings=guc_warnings,
                ) as cur:
                    cur.execute(CATALOG_STUDIO_EXISTING_SQL, (int(req.product_id),))
                    row = cur.fetchone()
                return (dict(row) if row else None), round((time.perf_counter() - t0) * 1000.0, 2)

            try:
                row, latency_ms = await asyncio.to_thread(_enrich_existing)
                if row is None:
                    raise KeyError(f"product_id {req.product_id} not found in product_catalog.")
                fn_statuses = {"ai.classify": "OK", "ai.extract": "OK", "ai.generate": "OK"}
                return CatalogStudioResponse(
                    status="OK",
                    mode="existing_sku",
                    ai_functions_model_id=self._settings.ai_functions_model_id,
                    product_id=int(row["product_id"]),
                    sku_code=str(row["sku_code"]),
                    title=str(row["title"]),
                    price_usd=round(float(row["price_usd"]), 2),
                    occasion_tags=_parse_str_list(row.get("occasion_tags")),
                    extracted_specs=_parse_json_obj(row.get("extracted_specs_json")),
                    buyer_pitch=str(row.get("buyer_pitch") or "").strip() or None,
                    sql_latency_ms=latency_ms,
                    function_statuses=fn_statuses,
                    guc_warnings=guc_warnings,
                    sql_executed=sql_used,
                )
            except KeyError:
                raise
            except Exception as exc:
                errors.append(f"Unified enrichment failed ({exc}); running per-function fallback.")
                return await self._enrich_existing_fallback(
                    int(req.product_id), guc_warnings, errors, sql_used
                )

        # Mode B: Raw Vendor Blurb Enrichment + optional live 3-table SKU onboarding
        mode = "raw_vendor_blurb"
        blurb = (req.raw_blurb or "").strip()
        sql_used = CATALOG_STUDIO_BLURB_SQL
        predicted_cat: str | None = None
        occasion_tags: list[str] = []
        extracted_specs: dict[str, Any] = {}
        buyer_pitch: str | None = None
        latency_ms = 0.0
        status = "OK"

        def _enrich_blurb() -> tuple[dict[str, Any] | None, float]:
            t0 = time.perf_counter()
            with self._db.read_transaction(
                statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
                ai_function_acceleration=True,
                preview_ai_functions=True,
                guc_warnings=guc_warnings,
            ) as cur:
                p = round(float(req.price_usd), 2)
                cur.execute(CATALOG_STUDIO_BLURB_SQL, (blurb, p, p, blurb))
                row = cur.fetchone()
            return (dict(row) if row else None), round((time.perf_counter() - t0) * 1000.0, 2)

        try:
            row, latency_ms = await asyncio.to_thread(_enrich_blurb)
            if row:
                predicted_cat = str(row.get("predicted_category") or "").strip() or None
                occasion_tags = _parse_str_list(row.get("occasion_tags"))
                extracted_specs = _parse_json_obj(row.get("extracted_specs_json"))
                buyer_pitch = str(row.get("buyer_pitch") or "").strip() or None
                fn_statuses = {"ai.classify": "OK", "ai.extract": "OK", "ai.generate": "OK"}
        except Exception as exc:
            status = "PARTIAL_FALLBACK"
            errors.append(f"Unified blurb enrichment degraded: {exc}")
            # Try individual ai.generate fallback so buyer_pitch still works when preview classify/extract is gated
            try:
                def _gen_only() -> tuple[str | None, float]:
                    t0 = time.perf_counter()
                    with self._db.read_transaction(
                        statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms
                    ) as cur:
                        cur.execute(
                            """
                            SELECT ai.generate(
                                prompt => format(
                                    'Rewrite this vendor copy into a clean, concise 1-sentence NovaCart storefront tagline (max 25 words, strictly factual): Price $%%s | %%s',
                                    %s::numeric(10,2),
                                    %s::text
                                )
                            ) AS buyer_pitch
                            """,
                            (round(float(req.price_usd), 2), blurb),
                        )
                        r = cur.fetchone()
                    return (str(r["buyer_pitch"]).strip() if r and r.get("buyer_pitch") else None), round(
                        (time.perf_counter() - t0) * 1000.0, 2
                    )

                buyer_pitch, latency_ms = await asyncio.to_thread(_gen_only)
                fn_statuses = {"ai.classify": "DEGRADED", "ai.extract": "DEGRADED", "ai.generate": "OK"}
            except Exception as exc2:
                errors.append(f"ai.generate fallback also failed: {exc2}")
                fn_statuses = {"ai.classify": "DEGRADED", "ai.extract": "DEGRADED", "ai.generate": "DEGRADED"}

        derived_title = (req.title or "").strip() or blurb.splitlines()[0][:120].strip()
        published_sku: PublishedSkuSummary | None = None
        if req.publish_live_sku:
            published_sku = await self._publish_live_sku(
                req=req,
                title=derived_title,
                description=blurb,
                buyer_pitch=buyer_pitch,
                extracted_specs=extracted_specs,
                occasion_tags=occasion_tags,
            )

        return CatalogStudioResponse(
            status=status,  # type: ignore[arg-type]
            mode=mode,  # type: ignore[arg-type]
            ai_functions_model_id=self._settings.ai_functions_model_id,
            product_id=published_sku.product_id if published_sku else None,
            sku_code=published_sku.sku_code if published_sku else req.sku_code,
            title=derived_title,
            price_usd=round(float(req.price_usd), 2),
            predicted_category=predicted_cat,
            occasion_tags=occasion_tags,
            extracted_specs=extracted_specs,
            buyer_pitch=buyer_pitch,
            published_sku=published_sku,
            sql_latency_ms=latency_ms,
            function_statuses=fn_statuses,
            guc_warnings=guc_warnings,
            errors=errors,
            sql_executed=sql_used,
        )

    async def _enrich_existing_fallback(
        self,
        product_id: int,
        guc_warnings: list[str],
        errors: list[str],
        sql_used: str,
    ) -> CatalogStudioResponse:
        def _fetch_base_and_generate() -> tuple[dict[str, Any] | None, str | None, float]:
            t0 = time.perf_counter()
            with self._db.read_transaction(
                statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms
            ) as cur:
                cur.execute(
                    """
                    SELECT pc.product_id, pc.sku_code, pc.title, pc.specs_short, pc.description,
                           pc.specs_json, COALESCE(bd.brand_name, 'Generic') AS brand_name, pls.price_usd
                    FROM product_catalog pc
                    LEFT JOIN brand_dictionary bd ON bd.brand_id = pc.brand_id
                    JOIN product_live_signals pls ON pls.product_id = pc.product_id
                    WHERE pc.product_id = %s::bigint
                    """,
                    (product_id,),
                )
                base = cur.fetchone()
                if not base:
                    return None, None, 0.0
                pitch: str | None = None
                cur.execute("SAVEPOINT sp_gen")
                try:
                    cur.execute(
                        """
                        SELECT ai.generate(
                            prompt => format(
                                'Write one crisp factual e-commerce value sentence (max 28 words): %%s | Price: $%%s | %%s',
                                %s::text, %s::numeric(10,2), %s::text
                            )
                        ) AS buyer_pitch
                        """,
                        (base["title"], base["price_usd"], base["specs_short"]),
                    )
                    gr = cur.fetchone()
                    pitch = str(gr["buyer_pitch"]).strip() if gr and gr.get("buyer_pitch") else None
                    cur.execute("RELEASE SAVEPOINT sp_gen")
                except Exception as exc_g:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_gen")
                    errors.append(f"ai.generate fallback error: {exc_g}")
                return dict(base), pitch, round((time.perf_counter() - t0) * 1000.0, 2)

        base, pitch, latency_ms = await asyncio.to_thread(_fetch_base_and_generate)
        if base is None:
            raise KeyError(f"product_id {product_id} not found in product_catalog.")
        return CatalogStudioResponse(
            status="PARTIAL_FALLBACK",
            mode="existing_sku",
            ai_functions_model_id=self._settings.ai_functions_model_id,
            product_id=int(base["product_id"]),
            sku_code=str(base["sku_code"]),
            title=str(base["title"]),
            price_usd=round(float(base["price_usd"]), 2),
            occasion_tags=[],
            extracted_specs=dict(base.get("specs_json") or {}),
            buyer_pitch=pitch,
            sql_latency_ms=latency_ms,
            function_statuses={
                "ai.classify": "DEGRADED",
                "ai.extract": "DEGRADED",
                "ai.generate": "OK" if pitch else "DEGRADED",
            },
            guc_warnings=guc_warnings,
            errors=errors,
            sql_executed=sql_used,
        )

    async def _publish_live_sku(
        self,
        *,
        req: CatalogStudioRequest,
        title: str,
        description: str,
        buyer_pitch: str | None,
        extracted_specs: dict[str, Any],
        occasion_tags: list[str],
    ) -> PublishedSkuSummary:
        """Atomically insert a newly enriched SKU across all 3 vertically isolated tables."""
        specs_short = (buyer_pitch or f"{req.brand_name} {title} | {description[:140]}")[:240]
        mm_emb = await asyncio.to_thread(
            self._embedder.embed_text,
            f"title: {title} | brand: {req.brand_name} | text: {specs_short}",
        )
        mm_vec_lit = vector_to_pg_literal(mm_emb.vector)
        merged_specs = dict(extracted_specs)
        if occasion_tags:
            merged_specs["occasion_tags"] = occasion_tags

        def _insert_tx() -> dict[str, Any]:
            with self._db.write_transaction(statement_timeout_ms=15000) as cur:
                cur.execute(
                    "SELECT GREATEST(COALESCE(MAX(product_id), 9900000), 9900000) + 1 AS next_id FROM product_catalog"
                )
                next_id = int((cur.fetchone() or {"next_id": 9900001})["next_id"])

                brand_id = req.brand_id
                if brand_id is None:
                    cur.execute("SELECT brand_id FROM brand_dictionary ORDER BY brand_id ASC LIMIT 1")
                    b_row = cur.fetchone()
                    brand_id = int(b_row["brand_id"]) if b_row else 1

                sku_code = (req.sku_code or "").strip() or f"NC-STUDIO-{uuid.uuid4().hex[:6].upper()}"
                search_nfkc = build_catalog_search_text_nfkc(
                    product_id=next_id,
                    sku_code=sku_code,
                    title=title,
                    brand_name=req.brand_name,
                    specs_short=specs_short,
                    color_group=req.color_group,
                )
                content_hash = sha256_hex(f"{sku_code}|{title}|{description}|{specs_short}")
                vector_hash = sha256_hex(f"{title}|{specs_short}|v1")
                img_uri = (
                    f"gs://{self._settings.gcs_bucket_name}/catalog-images/{next_id}.jpg"
                    if self._settings.gcs_bucket_name
                    else f"catalog-images/{next_id}.jpg"
                )
                price_val = round(float(req.price_usd), 2)
                qty_val = int(req.stock_qty)

                cur.execute(
                    CATALOG_STUDIO_INSERT_SQL,
                    (
                        next_id,
                        sku_code,
                        title,
                        description,
                        specs_short,
                        json.dumps(merged_specs),
                        img_uri,
                        int(req.l1_category_id),
                        int(req.l2_category_id),
                        int(brand_id),
                        req.color_group.strip().lower() if req.color_group else None,
                        req.fulfillment_badge,
                        search_nfkc,
                        content_hash,
                        int(req.l1_category_id),
                        int(req.l2_category_id),
                        int(brand_id),
                        req.color_group.strip().lower() if req.color_group else None,
                        mm_vec_lit,
                        mm_vec_lit,
                        vector_hash,
                        price_val,
                        price_val,
                        qty_val,
                        qty_val,
                        qty_val,
                        qty_val,
                        qty_val,
                    ),
                )
                inserted = cur.fetchone()
                if not inserted:
                    raise RuntimeError("Atomic 3-table SKU onboarding insert returned zero rows.")
                return dict(inserted)

        row = await asyncio.to_thread(_insert_tx)
        epoch = await asyncio.to_thread(self._cache.bump_signals_epoch)
        return PublishedSkuSummary(
            product_id=int(row["product_id"]),
            sku_code=str(row["sku_code"]),
            title=str(row["title"]),
            price_usd=round(float(row["price_usd"]), 2),
            stock_qty=int(row["stock_qty"]),
            stock_status=str(row["stock_status"]),
            signals_epoch=epoch,
        )

    # ------------------------------------------------------------------
    # POST /api/v1/ai/compare (In-SQL ai.generate() + Iceberg Return Rate)
    # ------------------------------------------------------------------
    async def run_smart_compare(self, req: SmartCompareRequest) -> SmartCompareResponse:
        priority = (req.shopper_priority or "").strip() or "best overall quality, durability, and USD value"

        def _exec_compare() -> tuple[dict[str, Any] | None, float]:
            t0 = time.perf_counter()
            with self._db.read_transaction(
                statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms
            ) as cur:
                cur.execute(SMART_COMPARE_SQL, (req.product_ids, req.product_ids, priority))
                row = cur.fetchone()
            return (dict(row) if row else None), round((time.perf_counter() - t0) * 1000.0, 2)

        try:
            row, latency_ms = await asyncio.to_thread(_exec_compare)
            if row is None:
                raise KeyError("Fewer than 2 requested product_ids exist in product_catalog.")
            raw_metrics = row.get("sku_metrics_json") or []
            if isinstance(raw_metrics, str):
                raw_metrics = json.loads(raw_metrics)
            skus = [
                ComparedSkuMetric(
                    product_id=int(m["product_id"]),
                    sku_code=str(m["sku_code"]),
                    title=str(m["title"]),
                    brand_name=str(m.get("brand_name") or "Generic"),
                    price_usd=round(float(m["price_usd"]), 2),
                    original_price_usd=round(float(m["original_price_usd"]), 2),
                    stock_qty=int(m["stock_qty"]),
                    stock_status=str(m["stock_status"]),
                    rating_avg=round(float(m["rating_avg"]), 2),
                    units_sold_12m=int(m.get("units_sold_12m") or 0),
                    return_rate_12m_pct=round(float(m.get("return_rate_12m_pct") or 0.0), 2),
                )
                for m in raw_metrics
            ]
            return SmartCompareResponse(
                status="OK",
                compared_count=int(row["compared_count"]),
                shopper_priority=priority,
                ai_functions_model_id=self._settings.ai_functions_model_id,
                skus=skus,
                ai_comparison_verdict=str(row.get("ai_comparison_verdict") or "").strip(),
                sql_latency_ms=latency_ms,
                iceberg_grounded=True,
                sql_executed=SMART_COMPARE_SQL,
            )
        except KeyError:
            raise
        except Exception as exc:
            logger.warning("Smart Compare SQL degraded (%s); returning deterministic OLTP comparison.", exc)
            return await self._compare_fallback(req.product_ids, priority, str(exc))

    async def _compare_fallback(
        self, product_ids: list[int], priority: str, error_msg: str
    ) -> SmartCompareResponse:
        def _fetch_oltp() -> tuple[list[dict[str, Any]], float]:
            t0 = time.perf_counter()
            with self._db.read_transaction(statement_timeout_ms=10000) as cur:
                cur.execute(
                    """
                    SELECT
                        pc.product_id, pc.sku_code, pc.title,
                        COALESCE(bd.brand_name, 'Generic') AS brand_name,
                        pls.price_usd, pls.original_price_usd,
                        pls.stock_qty, pls.stock_status, pls.rating_avg
                    FROM UNNEST(%s::bigint[]) WITH ORDINALITY AS u(product_id, ord)
                    JOIN product_catalog pc ON pc.product_id = u.product_id
                    LEFT JOIN brand_dictionary bd ON bd.brand_id = pc.brand_id
                    JOIN product_live_signals pls ON pls.product_id = u.product_id
                    ORDER BY u.ord ASC
                    """,
                    (product_ids,),
                )
                rows = [dict(r) for r in cur.fetchall()]
            return rows, round((time.perf_counter() - t0) * 1000.0, 2)

        rows, latency_ms = await asyncio.to_thread(_fetch_oltp)
        if len(rows) < 2:
            raise KeyError("Fewer than 2 requested product_ids exist in product_catalog.")
        skus = [
            ComparedSkuMetric(
                product_id=int(r["product_id"]),
                sku_code=str(r["sku_code"]),
                title=str(r["title"]),
                brand_name=str(r["brand_name"]),
                price_usd=round(float(r["price_usd"]), 2),
                original_price_usd=round(float(r["original_price_usd"]), 2),
                stock_qty=int(r["stock_qty"]),
                stock_status=str(r["stock_status"]),
                rating_avg=round(float(r["rating_avg"]), 2),
            )
            for r in rows
        ]
        cheapest = min(skus, key=lambda s: s.price_usd)
        highest_rated = max(skus, key=lambda s: (s.rating_avg, -s.price_usd))
        verdict = (
            f"Deterministic comparison fallback (in-SQL ai.generate() unavailable): "
            f"Best Overall Rating is {highest_rated.title} ({highest_rated.rating_avg}/5 at ${highest_rated.price_usd:,.2f}); "
            f"Best Value Pick is {cheapest.title} (${cheapest.price_usd:,.2f}, {cheapest.stock_status})."
        )
        return SmartCompareResponse(
            status="DEGRADED_FALLBACK",
            compared_count=len(skus),
            shopper_priority=priority,
            ai_functions_model_id=self._settings.ai_functions_model_id,
            skus=skus,
            ai_comparison_verdict=verdict,
            sql_latency_ms=latency_ms,
            iceberg_grounded=False,
            error_detail=error_msg,
            sql_executed=SMART_COMPARE_SQL,
        )
