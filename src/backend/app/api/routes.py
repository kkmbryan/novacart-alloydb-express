"""All versioned FastAPI REST endpoints for NovaCart AlloyDB Express (UC-01 through UC-12).

100% English & USD ($). Zero hardcoded project IDs, bucket names, or domain vocabularies.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.models.schemas import (
    BrandFacetMeta,
    CatalogFacetsResponse,
    CatalogStudioRequest,
    CatalogStudioResponse,
    CategoryFacetMeta,
    ChaosConfigRequest,
    ChaosConfigResponse,
    ColorFacetMeta,
    ComboSearchRequest,
    ComboSearchResponse,
    ComponentHealth,
    DemoScenario,
    DemoScenariosResponse,
    ExplainRequest,
    ExplainResponse,
    ExpressTelemetryResponse,
    FlashSaleRequest,
    FlashSaleResponse,
    FulfillmentFacetMeta,
    HealthResponse,
    IcebergRadarResponse,
    ImageCirSearchResponse,
    IntentRouterReloadResponse,
    L2CategoryMeta,
    PresetPhotoMeta,
    PresetQueryPhotosResponse,
    ProductDetailResponse,
    ProductIcebergAnalyticsResponse,
    ProductReviewPulseResponse,
    RecallRequest,
    RecallResponse,
    SmartBatchBenchmarkRequest,
    SmartBatchBenchmarkResponse,
    SmartCompareRequest,
    SmartCompareResponse,
    TextSearchRequest,
    TextSearchResponse,
)
from app.services.search_engine import gcs_uri_to_image_key
from app.services.text_normalizer import color_meta_for

logger = logging.getLogger(__name__)

router = APIRouter()


async def _ensure_router_loaded(request: Request) -> None:
    """Guarantee DB-driven IntentRouter is initialized (lazy recovery if Express was paused at boot)."""
    state = request.app.state
    if not state.intent_router.is_initialized:
        from app.main import load_intent_router_from_db

        await asyncio.to_thread(load_intent_router_from_db, state.db, state.intent_router)


def _build_preset_query_photos(bucket_name: str) -> list[PresetPhotoMeta]:
    prefix = f"gs://{bucket_name}/demo-query-photos" if bucket_name else "demo-query-photos"
    specs = [
        (
            "preset_01_messy_vacuum_room.jpg",
            "Cordless Vacuum in Messy Living Room (Tier 1 Inline Filter)",
            "UC-02",
            "TIER_1_INLINE_FILTER",
            "",
        ),
        (
            "preset_02_messy_sneaker_floor.jpg",
            "Blue Running Sneaker on Floor (Dual-Track CIR: Red under $120)",
            "UC-02",
            "TIER_1_INLINE_FILTER",
            "red under $120",
        ),
        (
            "preset_03_ambiguous_tumbler_camp.jpg",
            "Insulated Tumbler on Camp Table (Tier 2 Soft Boost + Chips)",
            "UC-02",
            "TIER_2_SOFT_BOOST_1.20X",
            "matte black stainless steel under $40",
        ),
        (
            "preset_04_flatlay_gift_ambiguous.jpg",
            "Multi-Item Lifestyle Flat-Lay (Tier 3 Dynamic Facets)",
            "UC-02",
            "TIER_3_DYNAMIC_FACETS",
            "",
        ),
        (
            "preset_05_black_backpack_desk.jpg",
            "Black Commuter Backpack on Desk (Dual-Track CIR: Beige Waterproof)",
            "UC-02",
            "TIER_1_INLINE_FILTER",
            "beige waterproof under $150",
        ),
        (
            "preset_06_silver_luggage_hallway.jpg",
            "Silver 20-Inch Carry-On in Hallway (Dual-Track CIR: Black under $200)",
            "UC-02",
            "TIER_1_INLINE_FILTER",
            "black under $200",
        ),
    ]
    return [
        PresetPhotoMeta(
            key=fname,
            filename=fname,
            gcs_uri=f"{prefix}/{fname}",
            image_proxy_path=f"/api/images/demo-query-photos/{fname}",
            label=label,
            target_uc=uc,
            expected_tier=tier,
            suggested_modifier=modifier,
        )
        for fname, label, uc, tier, modifier in specs
    ]


def _build_demo_scenarios() -> DemoScenariosResponse:
    best_combo = [
        DemoScenario(
            id="uc10_ultimate_combo",
            uc_id="UC-10",
            category="best_combo",
            title="Flagship Best Combo: Single-SQL Search + OLTP + Iceberg + AI Functions",
            subtitle="ScaNN+BM25 RRF, live stock <= $400, 30d GCS Iceberg velocity, Smart-Batched ai.if(), ai.rank() & ai.agg_summarize() in one query.",
            endpoint="/api/v1/search/combo",
            method="POST",
            query="quiet espresso machine under $400 with strong durability reviews and trending 30-day sales",
            payload={
                "query": "quiet espresso machine under $400 with strong durability reviews and trending 30-day sales",
                "ai_filter_prompt": "quiet operation, durable construction, and suitable for home espresso or coffee brewing",
                "max_price_usd": 400.0,
                "top_k": 5,
                "smart_batching": True,
                "lexical_mode": "bm25",
            },
            highlight_badges=["Single Composite SQL", "0 B Iceberg Disk", "Smart-Batched ai.if()", "ai.agg_summarize()"],
        ),
        DemoScenario(
            id="uc11_flash_sale_hot",
            uc_id="UC-11",
            category="best_combo",
            title="Flash-Sale HOT-Update Isolation (Zero Vector Churn)",
            subtitle="Run live PK-only updates on product_live_signals proving 100% HOT updates & zero product_vectors writes.",
            endpoint="/api/v1/demo/flash-sale",
            method="POST",
            query="cordless vacuum",
            payload={
                "product_id": 9843211,
                "action": "flash_sale_burst",
                "price_usd": 599.00,
                "stock_qty": 25,
                "burst_updates": 25,
            },
            highlight_badges=["HOT Updates", "0 Vector Writes", "fillfactor=80"],
        ),
        DemoScenario(
            id="uc12_express_recall_audit",
            uc_id="UC-12",
            category="best_combo",
            title="AlloyDB Express Lifecycle & ScaNN Recall@50 Audit",
            subtitle="Verify <400 MB footprint vs 2 GB Free Tier, 400 MB Columnar Engine, STORAGE EXTERNAL, and >= 95% Recall@50.",
            endpoint="/api/v1/diagnostics/recall",
            method="POST",
            query="lightweight waterproof hiking backpack under $150",
            payload={
                "vector_column": "multimodal_embedding",
                "top_k": 50,
                "num_leaves_to_search": 25,
                "pre_reordering_num_neighbors": 250,
            },
            highlight_badges=["Scale-to-Zero $0/hr", "Recall@50 >= 95%", "STORAGE EXTERNAL"],
        ),
    ]

    ai_search = [
        DemoScenario(
            id="uc01_hybrid_bm25_inline",
            uc_id="UC-01",
            category="ai_search",
            title="Hybrid ScaNN + PG18 BM25 Search with USD Budget Filter",
            subtitle="Unified gemini-embedding-2 (768-d) + pg_textsearch BM25 ('english') + ScaNN Inline Filtering.",
            endpoint="/api/v1/search/text",
            method="POST",
            query="noise cancelling wireless headphones for long flights under $200",
            payload={
                "query": "noise cancelling wireless headphones for long flights under $200",
                "lexical_mode": "bm25",
                "max_price_usd": 200.0,
                "alpha": 0.20,
                "gate_enabled": True,
            },
            highlight_badges=["ScaNN SQ8", "pg_textsearch BM25", "Unified GE2 768-d"],
        ),
        DemoScenario(
            id="uc02_dual_track_cir",
            uc_id="UC-02",
            category="ai_search",
            title="Visual & Dual-Track CIR Search (Zero Color Bleed)",
            subtitle="Blue running sneaker photo + 'red under $120' using gemini-embedding-2 + <2ms Centroid Router + ScaNN Inline Color Filter.",
            endpoint="/api/v1/search/image-cir",
            method="POST",
            query="red under $120",
            payload={
                "preset_photo_key": "preset_02_messy_sneaker_floor.jpg",
                "modifier_text": "red under $120",
                "cir_mode": "dual_track",
            },
            highlight_badges=["Dual-Track CIR", "<2ms Centroids", "USD Budget Parser"],
        ),
        DemoScenario(
            id="uc03_exact_sku_selective_gating",
            uc_id="UC-03",
            category="ai_search",
            title="Exact SKU / Model Selective Gating (Skip ai.rank())",
            subtitle="Deterministic <1ms Aho-Corasick Router identifies exact model codes and bypasses ai.rank() to save latency & API spend.",
            endpoint="/api/v1/search/text",
            method="POST",
            query="Dyson V15",
            payload={
                "query": "Dyson V15",
                "lexical_mode": "ga",
                "selective_gating": True,
            },
            highlight_badges=["<1ms Aho-Corasick", "Selective Gating", "pg_trgm"],
        ),
        DemoScenario(
            id="uc03_anti_hijack_floor_gate",
            uc_id="UC-03",
            category="ai_search",
            title="Anti-Hijack Relevance Floor Gate (Bounded Fusion vs Naive Additive)",
            subtitle="Proves high-velocity consumables cannot hijack niche queries when Floor Gate is ON vs OFF.",
            endpoint="/api/v1/search/text",
            method="POST",
            query="bone conduction sports headphones",
            payload={
                "query": "bone conduction sports headphones",
                "lexical_mode": "bm25",
                "alpha": 0.20,
                "gate_enabled": True,
            },
            highlight_badges=["Floor Gate ON/OFF", "Bounded Alpha"],
        ),
    ]

    ai_functions = [
        DemoScenario(
            id="uc04_smart_batch_benchmark",
            uc_id="UC-04",
            category="ai_functions",
            title="Smart-Batched ai.if() Head-to-Head Benchmark (ON vs OFF)",
            subtitle="Evaluates college dorm safety predicate over identical Top-12 candidates with Smart Batching OFF vs ON.",
            endpoint="/api/v1/ai/smart-batch-benchmark",
            method="POST",
            query="compact kitchen gadgets safe for college dorm rooms under $75",
            payload={
                "query": "compact kitchen gadgets safe for college dorm rooms under $75",
                "criterion": "compact, low-risk, and appropriate for a college dorm room with no open flames or exposed heating coils",
                "max_price_usd": 75.0,
                "candidate_count": 12,
            },
            highlight_badges=["ai.if() Smart Batching", "A/B Speedup Ratio"],
        ),
        DemoScenario(
            id="uc05_rank_chaos_circuit_breaker",
            uc_id="UC-05",
            category="ai_functions",
            title="In-SQL ai.rank() + <200ms HTTP 429 Chaos Circuit Breaker",
            subtitle="Injects Ranking API HTTP 429 exhaustion; backend degrades seamlessly to live RRF in <200ms with 0% 5xx.",
            endpoint="/api/v1/search/text",
            method="POST",
            query="ergonomic lumbar support office chair for tall people under $350",
            payload={
                "query": "ergonomic lumbar support office chair for tall people under $350",
                "lexical_mode": "bm25",
                "max_price_usd": 350.0,
                "chaos_mode": "429",
            },
            highlight_badges=["ai.rank()", "<200ms Circuit Breaker", "0% 5xx"],
        ),
        DemoScenario(
            id="uc06_ai_catalog_studio",
            uc_id="UC-06",
            category="ai_functions",
            title="AI Catalog Studio: ai.classify() + ai.extract() + ai.generate()",
            subtitle="Enriches a raw vendor product blurb directly in PostgreSQL 18 SQL with optional atomic 3-table live SKU onboarding.",
            endpoint="/api/v1/ai/catalog-studio",
            method="POST",
            query="HydroPeak 20oz Vacuum Insulated Stainless Steel Travel Mug",
            payload={
                "raw_blurb": "HydroPeak 20oz Vacuum Insulated Stainless Steel Travel Mug with leakproof flip lid, keeps drinks hot 8 hours and cold 24 hours, BPA-free, top-rack dishwasher safe, fits standard car cup holders.",
                "title": "HydroPeak 20oz Insulated Travel Mug",
                "price_usd": 29.95,
                "publish_live_sku": False,
            },
            highlight_badges=["ai.classify()", "ai.extract()", "ai.generate()"],
        ),
        DemoScenario(
            id="uc06_smart_compare",
            uc_id="UC-06",
            category="ai_functions",
            title="In-SQL Smart Compare (OLTP + Iceberg Return Rate + ai.generate())",
            subtitle="Compares selected SKUs strictly grounded in live USD price, stock, and 12-month GCS Iceberg return rates.",
            endpoint="/api/v1/ai/compare",
            method="POST",
            query="Compare top Dyson cordless vacuums",
            payload={
                "product_ids": [9843211, 9843212, 9843213],
                "shopper_priority": "best overall quality, lowest return rate, and USD value",
            },
            highlight_badges=["ai.generate()", "Iceberg Return Rate"],
        ),
    ]

    direct_iceberg = [
        DemoScenario(
            id="uc07_iceberg_product_analytics",
            uc_id="UC-07",
            category="direct_iceberg",
            title="Product Iceberg Analytics & 30d Demand Forecast (250k Orders, 0 B Disk)",
            subtitle="Joins live OLTP price/stock with GCS Apache Iceberg v2 orders, Columnar scan proof & 30-day stockout forecast.",
            endpoint="/api/v1/products/9843211/iceberg-analytics",
            method="GET",
            query="Product 9843211 12m Revenue, Return Reasons & 30d Forecast",
            payload={"horizon_days": 30, "include_explain": True},
            highlight_badges=["USING iceberg", "0 B Local Disk", "400 MB Columnar", "UC-09 Forecast"],
        ),
        DemoScenario(
            id="uc08_iceberg_review_pulse",
            uc_id="UC-08",
            category="direct_iceberg",
            title="Iceberg Verified Review AI Pulse (50k Reviews in GCS)",
            subtitle="Executes ai.analyze_sentiment() + ai.agg_summarize() directly on GCS iceberg_customer_reviews.",
            endpoint="/api/v1/products/9843211/review-pulse",
            method="GET",
            query="Product 9843211 Sentiment & Buyer Consensus",
            payload={"max_reviews": 12},
            highlight_badges=["ai.analyze_sentiment()", "ai.agg_summarize()", "0 B Local Disk"],
        ),
        DemoScenario(
            id="uc07_lakehouse_radar",
            uc_id="UC-07",
            category="direct_iceberg",
            title="Lakehouse Merchandising Radar (Live Stock x 250k Iceberg Orders)",
            subtitle="Real-time HTAP join surfacing low-stock & flash-sale revenue at risk alongside top-selling low-return SKUs.",
            endpoint="/api/v1/iceberg/radar",
            method="GET",
            query="Zero-ETL HTAP Merchandising Risk & Revenue Radar",
            payload={"lookback_days": 90, "low_stock_threshold": 25, "limit": 20},
            highlight_badges=["Zero-ETL HTAP", "Stockout Risk USD", "Columnar Engine"],
        ),
    ]

    all_scenarios = best_combo + ai_search + ai_functions + direct_iceberg
    return DemoScenariosResponse(
        best_combo=best_combo,
        ai_search=ai_search,
        ai_functions=ai_functions,
        direct_iceberg=direct_iceberg,
        all_scenarios=all_scenarios,
    )


# ---------------------------------------------------------------------------
# 1. Health Probes (/healthz & /api/v1/health — Express Auto-Pause Safe!)
# ---------------------------------------------------------------------------


@router.get("/healthz", response_model=HealthResponse, tags=["health"])
@router.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
async def health_check(
    request: Request,
    deep: bool = Query(
        default=False,
        description="Set deep=true to probe AlloyDB Express live (default false preserves 15m auto-pause to $0/hr).",
    ),
) -> HealthResponse:
    state = request.app.state
    cache_health = await asyncio.to_thread(state.cache.ping)
    chaos_mode = await asyncio.to_thread(state.cache.get_chaos_mode)
    express_info = state.db.get_express_telemetry()

    if deep:
        try:
            db_health = await asyncio.to_thread(state.db.health_check)
        except Exception as exc:
            logger.exception("Deep AlloyDB Express health check failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail={"error": "ALLOYDB_UNAVAILABLE", "message": str(exc)},
            ) from exc
    else:
        db_health = {
            "status": "IDLE_READY",
            "latency_ms": 0.0,
            "details": {
                "auto_pause_safe": True,
                "note": "Zero-DB readiness probe (pass ?deep=true to wake/probe AlloyDB Express).",
                "ip_type": state.settings.alloydb_ip_type,
                "database": state.settings.alloydb_db_name,
                "last_wake_ms": state.db.last_wake_ms,
                "wake_count": state.db.wake_count,
            },
        }

    overall = "OK" if cache_health["status"] == "OK" and db_health["status"] in ("OK", "IDLE_READY") else "DEGRADED"
    return HealthResponse(
        status=overall,  # type: ignore[arg-type]
        region=state.settings.gcp_region,
        cache_backend=state.cache.backend_name,
        alloydb=ComponentHealth(**db_health),
        cache=ComponentHealth(**cache_health),
        active_embedding_profile=state.embedder.describe(),
        ai_functions_model_id=state.settings.ai_functions_model_id,
        ranker_model=state.settings.ranker_model,
        chaos_mode=chaos_mode,  # type: ignore[arg-type]
        intent_router=state.intent_router.describe(),
        express_telemetry=express_info,
    )


# ---------------------------------------------------------------------------
# 2. Catalog Facets & Curated Presets
# ---------------------------------------------------------------------------


@router.get("/api/v1/catalog/facets", response_model=CatalogFacetsResponse, tags=["catalog"])
async def get_catalog_facets(request: Request) -> CatalogFacetsResponse:
    state = request.app.state

    def _fetch_facets() -> dict[str, Any]:
        with state.db.read_transaction(statement_timeout_ms=10000) as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*)::int AS total_skus,
                    COUNT(*) FILTER (WHERE pls.stock_qty > 0)::int AS in_stock_skus,
                    COALESCE(MIN(pls.price_usd), 0.00) AS min_usd,
                    COALESCE(MAX(pls.price_usd), 0.00) AS max_usd
                FROM product_catalog AS pc
                JOIN product_live_signals AS pls ON pls.product_id = pc.product_id
                """
            )
            totals = dict(cur.fetchone() or {"total_skus": 0, "in_stock_skus": 0, "min_usd": 0.0, "max_usd": 0.0})

            cur.execute(
                """
                SELECT
                    pc.l1_category_id,
                    COALESCE(cc.category_name, 'Category ' || pc.l1_category_id::text) AS category_name,
                    COUNT(*)::int AS sku_count,
                    cc.empirical_sim_floor
                FROM product_catalog AS pc
                LEFT JOIN category_centroids AS cc
                  ON cc.category_id = pc.l1_category_id AND cc.category_level = 1
                GROUP BY pc.l1_category_id, cc.category_name, cc.empirical_sim_floor
                ORDER BY pc.l1_category_id ASC
                """
            )
            l1_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    pc.l2_category_id,
                    pc.l1_category_id,
                    COALESCE(cc.category_name, 'Subcategory ' || pc.l2_category_id::text) AS category_name,
                    COUNT(*)::int AS sku_count
                FROM product_catalog AS pc
                LEFT JOIN category_centroids AS cc
                  ON cc.category_id = pc.l2_category_id AND cc.category_level = 2
                GROUP BY pc.l2_category_id, pc.l1_category_id, cc.category_name
                ORDER BY pc.l2_category_id ASC
                """
            )
            l2_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    bd.brand_id,
                    bd.brand_name,
                    bd.aliases,
                    COUNT(pc.product_id)::int AS sku_count
                FROM brand_dictionary AS bd
                JOIN product_catalog AS pc ON pc.brand_id = bd.brand_id
                JOIN product_live_signals AS pls ON pls.product_id = pc.product_id
                WHERE bd.is_active = TRUE
                GROUP BY bd.brand_id, bd.brand_name, bd.aliases
                ORDER BY SUM(pls.sales_30d * pls.price_usd) DESC, COUNT(pc.product_id) DESC, bd.brand_name ASC
                LIMIT 45
                """
            )
            brand_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT color_group, COUNT(*)::int AS sku_count
                FROM product_catalog
                WHERE color_group IS NOT NULL
                GROUP BY color_group
                ORDER BY sku_count DESC, color_group ASC
                """
            )
            color_rows = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT fulfillment_badge, COUNT(*)::int AS sku_count
                FROM product_catalog
                WHERE fulfillment_badge IS NOT NULL AND btrim(fulfillment_badge) <> ''
                GROUP BY fulfillment_badge
                ORDER BY sku_count DESC, fulfillment_badge ASC
                LIMIT 15
                """
            )
            fulfillment_rows = [dict(r) for r in cur.fetchall()]

            return {
                "totals": totals,
                "l1_rows": l1_rows,
                "l2_rows": l2_rows,
                "brand_rows": brand_rows,
                "color_rows": color_rows,
                "fulfillment_rows": fulfillment_rows,
            }

    try:
        data = await asyncio.to_thread(_fetch_facets)
    except Exception as exc:
        logger.exception("Failed to load catalog facets: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "CATALOG_FACETS_FAILED", "message": str(exc)}
        ) from exc

    l2_by_l1: dict[int, list[L2CategoryMeta]] = {}
    for row in data["l2_rows"]:
        l1 = int(row["l1_category_id"])
        l2_by_l1.setdefault(l1, []).append(
            L2CategoryMeta(
                category_id=int(row["l2_category_id"]),
                name=str(row["category_name"]),
                sku_count=int(row["sku_count"]),
            )
        )

    categories = [
        CategoryFacetMeta(
            category_id=int(r["l1_category_id"]),
            name=str(r["category_name"]),
            sku_count=int(r["sku_count"]),
            empirical_sim_floor=(
                round(float(r["empirical_sim_floor"]), 4)
                if r.get("empirical_sim_floor") is not None
                else None
            ),
            l2_categories=l2_by_l1.get(int(r["l1_category_id"]), []),
        )
        for r in data["l1_rows"]
    ]

    top_brands = [
        BrandFacetMeta(
            brand_id=int(r["brand_id"]),
            brand_name=str(r["brand_name"]),
            aliases=list(r.get("aliases") or []),
            sku_count=int(r["sku_count"]),
        )
        for r in data["brand_rows"]
    ]

    colors = []
    for r in data["color_rows"]:
        cg = str(r["color_group"])
        label, swatch = color_meta_for(cg)
        colors.append(
            ColorFacetMeta(
                color_group=cg,
                label=label,
                hex_swatch=swatch,
                sku_count=int(r["sku_count"]),
            )
        )

    fulfillment_badges = [
        FulfillmentFacetMeta(badge=str(r["fulfillment_badge"]), sku_count=int(r["sku_count"]))
        for r in data["fulfillment_rows"]
    ]

    t = data["totals"]
    return CatalogFacetsResponse(
        total_skus=int(t["total_skus"]),
        in_stock_skus=int(t["in_stock_skus"]),
        categories=categories,
        top_brands=top_brands,
        colors=colors,
        fulfillment_badges=fulfillment_badges,
        price_range_usd={
            "min_usd": round(float(t["min_usd"] or 0.0), 2),
            "max_usd": round(float(t["max_usd"] or 0.0), 2),
        },
    )


@router.get(
    "/api/v1/presets/query-photos",
    response_model=PresetQueryPhotosResponse,
    tags=["presets"],
)
async def get_preset_query_photos(request: Request) -> PresetQueryPhotosResponse:
    return PresetQueryPhotosResponse(
        photos=_build_preset_query_photos(request.app.state.settings.gcs_bucket_name)
    )


@router.get(
    "/api/v1/presets/demo-scenarios",
    response_model=DemoScenariosResponse,
    tags=["presets"],
)
async def get_demo_scenarios() -> DemoScenariosResponse:
    return _build_demo_scenarios()


# ---------------------------------------------------------------------------
# 3. Search Endpoints: Text Hybrid, Pagination, Image/CIR, Ultimate Combo
# ---------------------------------------------------------------------------


@router.post("/api/v1/search/text", response_model=TextSearchResponse, tags=["search"])
async def search_text(payload: TextSearchRequest, request: Request) -> TextSearchResponse:
    try:
        await _ensure_router_loaded(request)
        return await request.app.state.search_engine.search_text(payload)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "INVALID_REQUEST", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Hybrid text search failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "SEARCH_EXECUTION_FAILED", "message": str(exc)}
        ) from exc


@router.get("/api/v1/search/page", response_model=TextSearchResponse, tags=["search"])
async def search_page(
    request: Request,
    pool_key: str = Query(..., min_length=4, max_length=64),
    page: int = Query(default=2, ge=1, le=15),
    page_size: int = Query(default=20, ge=1, le=50),
) -> TextSearchResponse:
    try:
        return await request.app.state.search_engine.search_page(
            pool_key=pool_key, page=page, page_size=page_size
        )
    except KeyError as exc:
        raise HTTPException(status_code=410, detail={"error": "POOL_EXPIRED", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Cached pagination failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "PAGINATION_FAILED", "message": str(exc)}
        ) from exc


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes", "on")


@router.post("/api/v1/search/image-cir", response_model=ImageCirSearchResponse, tags=["search"])
async def search_image_cir(request: Request) -> ImageCirSearchResponse:
    await _ensure_router_loaded(request)
    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes: bytes | None = None
    preset_photo_key: str | None = None
    modifier_text = ""
    cir_mode = "dual_track"
    l1_override: int | None = None
    alpha = 0.20
    in_stock_only = False

    if "application/json" in content_type:
        body = await request.json()
        preset_photo_key = body.get("preset_photo_key")
        modifier_text = str(body.get("modifier_text") or "")
        cir_mode = str(body.get("cir_mode") or "dual_track")
        if body.get("l1_category_override") is not None:
            l1_override = int(body["l1_category_override"])
        alpha = float(body.get("alpha", 0.20))
        in_stock_only = _parse_bool(body.get("in_stock_only"), False)
    else:
        form = await request.form()
        upload = form.get("file") or form.get("image")
        if upload is not None and hasattr(upload, "read"):
            raw_bytes = await upload.read()  # type: ignore[union-attr]
            if not raw_bytes:
                raw_bytes = None
        preset_val = form.get("preset_photo_key")
        preset_photo_key = str(preset_val).strip() if preset_val else None
        modifier_text = str(form.get("modifier_text") or "")
        cir_mode = str(form.get("cir_mode") or "dual_track")
        l1_raw = form.get("l1_category_override")
        if l1_raw is not None and str(l1_raw).strip() != "":
            l1_override = int(str(l1_raw).strip())
        alpha_raw = form.get("alpha")
        if alpha_raw is not None and str(alpha_raw).strip() != "":
            alpha = float(str(alpha_raw).strip())
        in_stock_only = _parse_bool(form.get("in_stock_only"), False)

    if raw_bytes is None and not preset_photo_key:
        raise HTTPException(
            status_code=422,
            detail={"error": "MISSING_IMAGE", "message": "Provide multipart 'file' or 'preset_photo_key'."},
        )

    try:
        return await request.app.state.search_engine.search_image_cir(
            raw_image_bytes=raw_bytes,
            preset_photo_key=preset_photo_key,
            modifier_text=modifier_text,
            cir_mode=cir_mode,
            l1_category_override=l1_override,
            alpha=max(0.0, min(0.30, alpha)),
            in_stock_only=in_stock_only,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "INVALID_REQUEST", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Visual / CIR search failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "VISUAL_CIR_FAILED", "message": str(exc)}
        ) from exc


@router.post("/api/v1/search/combo", response_model=ComboSearchResponse, tags=["search"])
async def search_combo(payload: ComboSearchRequest, request: Request) -> ComboSearchResponse:
    try:
        await _ensure_router_loaded(request)
        return await request.app.state.search_engine.search_combo(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "INVALID_REQUEST", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Ultimate Best Combo search failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "COMBO_SEARCH_FAILED", "message": str(exc)}
        ) from exc


# ---------------------------------------------------------------------------
# 4. In-SQL AI Functions Workbench (UC-04, UC-06)
# ---------------------------------------------------------------------------


@router.post(
    "/api/v1/ai/smart-batch-benchmark",
    response_model=SmartBatchBenchmarkResponse,
    tags=["ai-functions"],
)
async def ai_smart_batch_benchmark(
    payload: SmartBatchBenchmarkRequest, request: Request
) -> SmartBatchBenchmarkResponse:
    try:
        await _ensure_router_loaded(request)
        return await request.app.state.ai_functions.run_smart_batch_benchmark(payload)
    except Exception as exc:
        logger.exception("Smart-batch ai.if() benchmark failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "SMART_BATCH_BENCHMARK_FAILED", "message": str(exc)}
        ) from exc


@router.post(
    "/api/v1/ai/catalog-studio",
    response_model=CatalogStudioResponse,
    tags=["ai-functions"],
)
async def ai_catalog_studio(
    payload: CatalogStudioRequest, request: Request
) -> CatalogStudioResponse:
    try:
        return await request.app.state.ai_functions.run_catalog_studio(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "INVALID_REQUEST", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("AI Catalog Studio failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "CATALOG_STUDIO_FAILED", "message": str(exc)}
        ) from exc


@router.post("/api/v1/ai/compare", response_model=SmartCompareResponse, tags=["ai-functions"])
async def ai_smart_compare(
    payload: SmartCompareRequest, request: Request
) -> SmartCompareResponse:
    try:
        return await request.app.state.ai_functions.run_smart_compare(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Smart Compare failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "SMART_COMPARE_FAILED", "message": str(exc)}
        ) from exc


# ---------------------------------------------------------------------------
# 5. Product Detail, Direct Iceberg Analytics, Review AI Pulse & Lakehouse Radar
# ---------------------------------------------------------------------------


@router.get("/api/v1/products/{product_id}", response_model=ProductDetailResponse, tags=["products"])
async def get_product_detail(product_id: int, request: Request) -> ProductDetailResponse:
    state = request.app.state

    def _fetch_product() -> dict[str, Any] | None:
        with state.db.read_transaction(statement_timeout_ms=5000) as cur:
            cur.execute(
                """
                SELECT
                    pc.product_id, pc.sku_code, pc.title, pc.description,
                    pc.specs_short, pc.specs_json, pc.image_gcs_uri,
                    pc.l1_category_id,
                    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
                    pc.l2_category_id,
                    COALESCE(l2c.category_name, 'Subcategory ' || pc.l2_category_id::text) AS l2_category_name,
                    pc.brand_id,
                    COALESCE(bd.brand_name, 'Generic') AS brand_name,
                    pc.color_group, pc.fulfillment_badge,
                    pls.price_usd, pls.original_price_usd, pls.promo_badge,
                    pls.stock_qty, pls.stock_status, pls.stock_factor,
                    pls.sales_30d, pls.sales_norm, pls.rating_avg, pls.rating_count,
                    pls.rating_norm, pls.cvr_norm, pls.biz_score, pls.flash_sale_flag,
                    pv.embedding_model_id, pv.embedding_dim, pv.is_active
                FROM product_catalog AS pc
                LEFT JOIN brand_dictionary AS bd ON bd.brand_id = pc.brand_id
                LEFT JOIN category_centroids AS l1c ON l1c.category_id = pc.l1_category_id AND l1c.category_level = 1
                LEFT JOIN category_centroids AS l2c ON l2c.category_id = pc.l2_category_id AND l2c.category_level = 2
                JOIN product_live_signals AS pls ON pls.product_id = pc.product_id
                JOIN product_vectors AS pv ON pv.product_id = pc.product_id
                WHERE pc.product_id = %s::bigint
                """,
                (product_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    try:
        row = await asyncio.to_thread(_fetch_product)
    except Exception as exc:
        logger.exception("AlloyDB product detail lookup failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "PRODUCT_LOOKUP_FAILED", "message": str(exc)}
        ) from exc

    if row is None:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "product_id": product_id})

    return ProductDetailResponse(
        product_id=int(row["product_id"]),
        sku_code=str(row["sku_code"]),
        title=str(row["title"]),
        description=str(row["description"]),
        specs_short=str(row["specs_short"]),
        specs_json=dict(row["specs_json"] or {}),
        image_gcs_uri=str(row["image_gcs_uri"]),
        image_key=gcs_uri_to_image_key(str(row["image_gcs_uri"])),
        l1_category_id=int(row["l1_category_id"]),
        l1_category_name=str(row["l1_category_name"]),
        l2_category_id=int(row["l2_category_id"]),
        l2_category_name=str(row["l2_category_name"]),
        brand_id=int(row["brand_id"]),
        brand_name=str(row["brand_name"]),
        color_group=row.get("color_group"),
        fulfillment_badge=row.get("fulfillment_badge"),
        price_usd=round(float(row["price_usd"]), 2),
        original_price_usd=round(float(row["original_price_usd"]), 2),
        promo_badge=row.get("promo_badge"),
        stock_qty=int(row["stock_qty"]),
        stock_status=str(row["stock_status"]),
        stock_factor=round(float(row["stock_factor"]), 2),
        sales_30d=int(row["sales_30d"]),
        sales_norm=round(float(row["sales_norm"]), 4),
        rating_avg=round(float(row["rating_avg"]), 2),
        rating_count=int(row["rating_count"]),
        rating_norm=round(float(row["rating_norm"]), 4),
        cvr_norm=round(float(row["cvr_norm"]), 4),
        biz_score=round(float(row["biz_score"]), 4),
        flash_sale_flag=bool(row.get("flash_sale_flag", False)),
        embedding_model_id=str(row["embedding_model_id"]),
        embedding_dim=int(row["embedding_dim"]),
        is_active=bool(row["is_active"]),
    )


@router.get(
    "/api/v1/products/{product_id}/iceberg-analytics",
    response_model=ProductIcebergAnalyticsResponse,
    tags=["iceberg"],
)
async def get_product_iceberg_analytics(
    product_id: int,
    request: Request,
    horizon_days: int = Query(default=30, ge=7, le=90),
    include_explain: bool = Query(default=True),
) -> ProductIcebergAnalyticsResponse:
    try:
        return await request.app.state.iceberg_analytics.get_product_iceberg_analytics(
            product_id, horizon_days=horizon_days, include_explain=include_explain
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Product Iceberg analytics failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "ICEBERG_ANALYTICS_FAILED", "message": str(exc)}
        ) from exc


@router.get(
    "/api/v1/products/{product_id}/review-pulse",
    response_model=ProductReviewPulseResponse,
    tags=["iceberg"],
)
async def get_product_review_pulse(
    product_id: int,
    request: Request,
    max_reviews: int = Query(default=12, ge=3, le=20),
) -> ProductReviewPulseResponse:
    try:
        return await request.app.state.iceberg_analytics.get_product_review_pulse(
            product_id, max_reviews=max_reviews
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Product Iceberg review pulse failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "REVIEW_PULSE_FAILED", "message": str(exc)}
        ) from exc


@router.get("/api/v1/iceberg/radar", response_model=IcebergRadarResponse, tags=["iceberg"])
async def get_iceberg_radar(
    request: Request,
    l1_category_id: int | None = Query(default=None),
    low_stock_threshold: int = Query(default=25, ge=1, le=500),
    limit: int = Query(default=25, ge=1, le=100),
    lookback_days: int = Query(default=90, ge=7, le=365),
    min_revenue_usd: float = Query(default=0.0, ge=0.0),
    max_return_rate_pct: float = Query(default=100.0, ge=0.0, le=100.0),
) -> IcebergRadarResponse:
    try:
        return await request.app.state.iceberg_analytics.get_lakehouse_radar(
            l1_category_id=l1_category_id,
            low_stock_threshold=low_stock_threshold,
            limit=limit,
            lookback_days=lookback_days,
            min_revenue_usd=min_revenue_usd,
            max_return_rate_pct=max_return_rate_pct,
        )
    except Exception as exc:
        logger.exception("Lakehouse Merchandising Radar failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "ICEBERG_RADAR_FAILED", "message": str(exc)}
        ) from exc


# ---------------------------------------------------------------------------
# 6. Demo Controls: Flash-Sale HOT Isolation & Chaos Mode (UC-05, UC-11)
# ---------------------------------------------------------------------------


@router.post("/api/v1/demo/flash-sale", response_model=FlashSaleResponse, tags=["demo"])
async def demo_flash_sale(payload: FlashSaleRequest, request: Request) -> FlashSaleResponse:
    try:
        return await request.app.state.diagnostics.mutate_flash_sale(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Flash-sale HOT update failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "FLASH_SALE_UPDATE_FAILED", "message": str(exc)}
        ) from exc


@router.post("/api/v1/demo/flash-sale/reset", response_model=FlashSaleResponse, tags=["demo"])
async def demo_flash_sale_reset(
    request: Request,
    product_id: int = Query(default=9843211),
) -> FlashSaleResponse:
    try:
        return await request.app.state.diagnostics.reset_flash_sale(product_id=product_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error": "PRODUCT_NOT_FOUND", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Flash-sale reset failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "FLASH_SALE_RESET_FAILED", "message": str(exc)}
        ) from exc


@router.get("/api/v1/demo/chaos", response_model=ChaosConfigResponse, tags=["demo"])
async def get_chaos_mode(request: Request) -> ChaosConfigResponse:
    mode = await asyncio.to_thread(request.app.state.cache.get_chaos_mode)
    return ChaosConfigResponse(
        chaos_mode=mode,  # type: ignore[arg-type]
        circuit_breaker_state=request.app.state.circuit_breaker.state,  # type: ignore[arg-type]
        message=f"Active Ranking API chaos mode: {mode}",
    )


@router.post("/api/v1/demo/chaos", response_model=ChaosConfigResponse, tags=["demo"])
async def set_chaos_mode(payload: ChaosConfigRequest, request: Request) -> ChaosConfigResponse:
    await asyncio.to_thread(request.app.state.cache.set_chaos_mode, payload.chaos_mode)
    if payload.chaos_mode == "normal":
        request.app.state.circuit_breaker.reset()
    return ChaosConfigResponse(
        chaos_mode=payload.chaos_mode,
        circuit_breaker_state=request.app.state.circuit_breaker.state,  # type: ignore[arg-type]
        message=f"Updated Ranking API chaos mode to '{payload.chaos_mode}'.",
    )


# ---------------------------------------------------------------------------
# 7. Architect X-Ray Diagnostics & Admin Hot-Reload (UC-11, UC-12)
# ---------------------------------------------------------------------------


@router.post("/api/v1/diagnostics/explain", response_model=ExplainResponse, tags=["diagnostics"])
async def diagnostics_explain(payload: ExplainRequest, request: Request) -> ExplainResponse:
    try:
        if payload.target == "search":
            await _ensure_router_loaded(request)
        return await request.app.state.diagnostics.run_explain(payload)
    except Exception as exc:
        logger.exception("EXPLAIN ANALYZE execution failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "EXPLAIN_FAILED", "message": str(exc)}
        ) from exc


@router.post("/api/v1/diagnostics/recall", response_model=RecallResponse, tags=["diagnostics"])
async def diagnostics_recall(payload: RecallRequest, request: Request) -> RecallResponse:
    try:
        return await request.app.state.diagnostics.run_recall(payload)
    except Exception as exc:
        logger.exception("evaluate_query_recall() execution failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "RECALL_EVAL_FAILED", "message": str(exc)}
        ) from exc


@router.get(
    "/api/v1/diagnostics/express-telemetry",
    response_model=ExpressTelemetryResponse,
    tags=["diagnostics"],
)
async def diagnostics_express_telemetry(request: Request) -> ExpressTelemetryResponse:
    try:
        return await request.app.state.diagnostics.get_express_telemetry()
    except Exception as exc:
        logger.exception("Express telemetry collection failed: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "EXPRESS_TELEMETRY_FAILED", "message": str(exc)}
        ) from exc


@router.post(
    "/api/v1/admin/intent-router/reload",
    response_model=IntentRouterReloadResponse,
    tags=["admin"],
)
async def reload_intent_router(request: Request) -> IntentRouterReloadResponse:
    from app.main import load_intent_router_from_db

    state = request.app.state
    try:
        stats = await asyncio.to_thread(load_intent_router_from_db, state.db, state.intent_router)
        logger.info("Hot-reloaded IntentRouter from AlloyDB: %s", stats)
        return IntentRouterReloadResponse(status="OK", stats=stats)
    except Exception as exc:
        logger.exception("Failed to hot-reload IntentRouter from AlloyDB: %s", exc)
        raise HTTPException(
            status_code=500, detail={"error": "INTENT_ROUTER_RELOAD_FAILED", "message": str(exc)}
        ) from exc
