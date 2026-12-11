"""Strongly typed Pydantic v2 schemas for NovaCart Storefront & Architect X-Ray APIs.

100% English & USD ($). Covers all locked endpoints across:
  - Health, Facets & Curated Demo Presets
  - Hybrid Search (GA tsvector+pg_trgm vs Preview pg_textsearch BM25, Unified GE2,
    optional Smart-Batched ai.if(), Selective ai.rank() + <200ms 429 Circuit Breaker)
  - Top-300 Cached Pagination + Fresh PK Hydration
  - Visual & Dual-Track CIR Search (USD budget + English color inline filter)
  - Ultimate Best Combo Single-SQL Hero Query (UC-10)
  - Smart Batching A/B Benchmark (UC-04), AI Catalog Studio (UC-06), Smart Compare
  - Product Iceberg Analytics + 30d Demand Forecast (UC-07, UC-09)
  - Product Iceberg Verified Review AI Pulse (UC-08)
  - Lakehouse Merchandising Radar (UC-07, UC-11)
  - Flash-Sale HOT-Update Isolation (UC-11), EXPLAIN ANALYZE, Recall@50 & Express Telemetry (UC-12)
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# 1. Health, Admin & Express Lifecycle
# ---------------------------------------------------------------------------


class ComponentHealth(BaseModel):
    status: Literal["OK", "IDLE_READY", "DEGRADED", "ERROR"]
    latency_ms: float = 0.0
    details: dict[str, Any] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: Literal["OK", "DEGRADED", "ERROR"]
    service: str = "novacart-backend"
    region: str
    cache_backend: Literal["memory", "valkey"]
    alloydb: ComponentHealth
    cache: ComponentHealth
    active_embedding_profile: dict[str, Any]
    ai_functions_model_id: str
    ranker_model: str
    chaos_mode: Literal["normal", "429", "timeout_500ms"] = "normal"
    intent_router: dict[str, Any] | None = None
    express_telemetry: dict[str, Any] = Field(default_factory=dict)


class IntentRouterReloadResponse(BaseModel):
    status: Literal["OK"] = "OK"
    stats: dict[str, Any]


# ---------------------------------------------------------------------------
# 2. Catalog Facets, Presets & Product Detail (100% English + USD)
# ---------------------------------------------------------------------------


class L2CategoryMeta(BaseModel):
    category_id: int
    name: str
    sku_count: int


class CategoryFacetMeta(BaseModel):
    category_id: int
    name: str
    sku_count: int
    empirical_sim_floor: float | None = None
    l2_categories: list[L2CategoryMeta] = Field(default_factory=list)


class BrandFacetMeta(BaseModel):
    brand_id: int
    brand_name: str
    aliases: list[str] = Field(default_factory=list)
    sku_count: int = 0


class ColorFacetMeta(BaseModel):
    color_group: str
    label: str
    hex_swatch: str
    sku_count: int = 0


class FulfillmentFacetMeta(BaseModel):
    badge: str
    sku_count: int = 0


class CatalogFacetsResponse(BaseModel):
    total_skus: int
    in_stock_skus: int
    categories: list[CategoryFacetMeta]
    top_brands: list[BrandFacetMeta]
    colors: list[ColorFacetMeta]
    fulfillment_badges: list[FulfillmentFacetMeta] = Field(default_factory=list)
    price_range_usd: dict[str, float]


class PresetPhotoMeta(BaseModel):
    key: str
    filename: str
    gcs_uri: str
    image_proxy_path: str
    label: str
    target_uc: str
    expected_tier: str
    suggested_modifier: str = ""


class PresetQueryPhotosResponse(BaseModel):
    photos: list[PresetPhotoMeta]


class DemoScenario(BaseModel):
    id: str
    uc_id: str
    category: Literal["best_combo", "ai_search", "ai_functions", "direct_iceberg"]
    title: str
    subtitle: str
    endpoint: str
    method: Literal["GET", "POST"] = "POST"
    query: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    highlight_badges: list[str] = Field(default_factory=list)


class DemoScenariosResponse(BaseModel):
    best_combo: list[DemoScenario]
    ai_search: list[DemoScenario]
    ai_functions: list[DemoScenario]
    direct_iceberg: list[DemoScenario]
    all_scenarios: list[DemoScenario]


class ProductDetailResponse(BaseModel):
    product_id: int
    sku_code: str
    title: str
    description: str
    specs_short: str
    specs_json: dict[str, Any] = Field(default_factory=dict)
    image_gcs_uri: str
    image_key: str
    l1_category_id: int
    l1_category_name: str
    l2_category_id: int
    l2_category_name: str
    brand_id: int
    brand_name: str
    color_group: str | None = None
    fulfillment_badge: str | None = None
    # Live USD commercial signals
    price_usd: float
    original_price_usd: float
    promo_badge: str | None = None
    stock_qty: int
    stock_status: str
    stock_factor: float
    sales_30d: int
    sales_norm: float
    rating_avg: float
    rating_count: int
    rating_norm: float
    cvr_norm: float
    biz_score: float
    flash_sale_flag: bool
    # Vector provenance
    embedding_model_id: str
    embedding_dim: int
    is_active: bool


# ---------------------------------------------------------------------------
# 3. Hybrid Text Search & Top-300 Cached Pagination
# ---------------------------------------------------------------------------


class TextSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=300)
    page: int = Field(default=1, ge=1, le=15)
    page_size: int = Field(default=20, ge=1, le=50)
    lexical_mode: Literal["ga", "bm25"] = "bm25"
    # Structured filters (USD)
    l1_category_id: int | None = None
    l2_category_id: int | None = None
    brand_id: int | None = None
    color_group: str | None = None
    colors: list[str] | None = None
    min_price_usd: float | None = Field(default=None, ge=0.0)
    max_price_usd: float | None = Field(default=None, ge=0.0)
    in_stock_only: bool = False
    auto_parse_budget: bool = True
    # Ranking & X-Ray interactive controls
    alpha: float = Field(default=0.20, ge=0.0, le=0.30)
    gate_enabled: bool = True
    selective_gating: bool = True
    chaos_mode: Literal["normal", "429", "timeout_500ms"] | None = None
    bypass_cache: bool = False
    enable_zero_result_rewrite: bool = True
    # Optional in-SQL Smart-Batched ai.if() semantic filter (UC-04)
    ai_filter_prompt: str | None = Field(default=None, max_length=400)
    smart_batching: bool = True
    ai_filter_pool_size: int = Field(default=25, ge=5, le=40)
    # ScaNN per-transaction SET LOCAL overrides
    scann_num_leaves_to_search: int = Field(default=25, ge=1, le=100)
    scann_pre_reordering_num_neighbors: int = Field(default=250, ge=20, le=1000)

    @field_validator("query")
    @classmethod
    def _strip_query(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("query must not be empty")
        return s


class ScoreBreakdown(BaseModel):
    tier: Literal["1_RERANKED", "2_RRF", "VISUAL_CIR"]
    rel_score: float
    vec_sim: float | None = None
    vec_rank: int | None = None
    lex_score: float | None = None
    lex_rank: int | None = None
    lex_hit: bool = False
    rrf_score: float | None = None
    ai_rank_score: float | None = None
    rrf_pos: int | None = None
    rerank_pos: int | None = None
    rank_delta: int | None = None
    gate_passed: bool = True
    gate_reason: str = ""
    naive_additive_mode: bool = False
    sales_norm: float = 0.0
    rating_norm: float = 0.0
    cvr_norm: float = 0.0
    biz_score: float = 0.0
    alpha_applied: float = 0.0
    biz_multiplier: float = 1.0
    soft_category_boost: float = 1.0
    stock_factor: float = 1.0
    final_score: float = 0.0
    formula_display: str = ""


class ProductSearchItem(BaseModel):
    rank: int
    product_id: int
    sku_code: str
    title: str
    description: str = ""
    specs_short: str
    image_gcs_uri: str
    image_key: str
    l1_category_id: int
    l1_category_name: str
    l2_category_id: int
    brand_id: int
    brand_name: str
    color_group: str | None = None
    fulfillment_badge: str | None = None
    # Live USD signals
    price_usd: float
    original_price_usd: float
    promo_badge: str | None = None
    stock_qty: int
    stock_status: str
    stock_factor: float
    sales_30d: int
    rating_avg: float
    rating_count: int
    flash_sale_flag: bool
    ai_if_passed: bool | None = None
    score_breakdown: ScoreBreakdown


class PaginationMeta(BaseModel):
    pool_key: str
    page: int
    page_size: int
    total_pool_size: int
    max_semantic_pages: int
    capped_count: int
    count_is_capped: bool
    count_source: Literal["lexical_capped", "semantic_fallback", "visual_cir", "ai_filtered"]
    count_banner: str
    is_last_semantic_page: bool = False
    boundary_nudge: str | None = None


class RewriteNotice(BaseModel):
    triggered: bool = True
    original_query: str
    rewritten_query: str
    model_id: str
    latency_ms: float
    initial_lexical_hits: int = 0
    banner: str


class AiFilterTelemetry(BaseModel):
    enabled: bool = False
    criterion: str | None = None
    smart_batching: bool = True
    status: Literal["NOT_REQUESTED", "APPLIED", "FALLBACK_UNFILTERED"] = "NOT_REQUESTED"
    candidates_evaluated: int = 0
    candidates_passed: int = 0
    latency_ms: float = 0.0
    guc_warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None


class LatencyWaterfall(BaseModel):
    intent_router_ms: float = 0.0
    vision_crop_ms: float = 0.0
    embedding_wan_rtt_ms: float = 0.0
    centroid_routing_ms: float = 0.0
    track_b_parser_ms: float = 0.0
    alloydb_hybrid_sql_ms: float = 0.0
    alloydb_capped_count_ms: float = 0.0
    ai_if_ms: float = 0.0
    ai_rank_ms: float = 0.0
    business_fusion_ms: float = 0.0
    cache_ms: float = 0.0
    alloydb_pk_hydrate_ms: float = 0.0
    flash_lite_rewrite_ms: float = 0.0
    total_backend_ms: float = 0.0
    pure_db_and_cache_ms: float = 0.0
    external_ai_wan_ms: float = 0.0


class XRayTelemetry(BaseModel):
    query_session_id: str
    waterfall_ms: LatencyWaterfall
    intent: str
    intent_reason: str = ""
    weights: dict[str, float] = Field(default_factory=dict)
    lexical_mode: Literal["ga", "bm25", "visual_only", "cir_multimodal"] = "bm25"
    lexical_badge: str = "[PG18] pg_textsearch BM25 ('english')"
    ai_rank_status: Literal[
        "TRIGGERED", "SKIPPED_SELECTIVE_GATING", "FALLBACK_RRF", "NOT_APPLICABLE"
    ] = "SKIPPED_SELECTIVE_GATING"
    ai_rank_model: str = "semantic-ranker-fast-005"
    ai_rank_candidates: int = 0
    ai_rank_estimated_cost_usd: float = 0.0
    ai_filter: AiFilterTelemetry = Field(default_factory=AiFilterTelemetry)
    circuit_breaker_state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
    fault_injected: str | None = None
    governance_alert: str | None = None
    cache_backend: Literal["memory", "valkey"] = "memory"
    cache_status: Literal["L1_HIT", "L1_MISS_POPULATED", "POOL_HIT", "POOL_RECOVERED", "BYPASSED"] = (
        "L1_MISS_POPULATED"
    )
    cache_pool_ttl_s: int = 0
    ai_calls: int = 0
    scann_calls: int = 0
    cross_page_duplicates: int = 0
    active_filters: dict[str, Any] = Field(default_factory=dict)
    gate_enabled: bool = True
    alpha: float = 0.20
    embedding_mode: Literal["unified_ge2", "visual_ge2"] | None = None
    active_embedding_model: str | None = None
    active_embedding_region: str | None = None
    active_vector_column: str | None = None
    embedding_profile: dict[str, Any] = Field(default_factory=dict)
    express_last_wake_ms: float | None = None
    sql_summary: str = ""
    capped_count_sql: str = ""


class TextSearchResponse(BaseModel):
    query: str
    effective_query: str
    items: list[ProductSearchItem]
    pagination: PaginationMeta
    rewrite_notice: RewriteNotice | None = None
    xray: XRayTelemetry


# ---------------------------------------------------------------------------
# 4. Visual & Dual-Track CIR Search (UC-02 — 100% English + USD)
# ---------------------------------------------------------------------------


class VisionCropTelemetry(BaseModel):
    crop_applied: bool
    detected_objects: list[dict[str, Any]] = Field(default_factory=list)
    ignored_background_objects: list[str] = Field(default_factory=list)
    selected_label: str | None = None
    selected_score: float | None = None
    normalized_bbox: list[dict[str, float]] = Field(default_factory=list)
    cropped_image_b64: str = ""
    vision_latency_ms: float = 0.0


class CentroidCandidate(BaseModel):
    category_id: int
    category_name: str
    best_l2_id: int | None = None
    best_l2_name: str | None = None
    cos_sim: float
    confidence_prob: float
    empirical_sim_floor: float
    sample_count: int = 0


class CentroidRoutingTelemetry(BaseModel):
    tier: Literal["TIER_1_INLINE_FILTER", "TIER_2_SOFT_BOOST_1.20X", "TIER_3_DYNAMIC_FACETS"]
    p_top1: float
    softmax_temperature: float
    routing_method: str = "L2_max -> L1 (category_level=2)"
    centroid_query_ms: float
    inline_filter_l1_id: int | None = None
    inline_fallback_triggered: bool = False
    top3_categories: list[CentroidCandidate] = Field(default_factory=list)
    category_chips: list[dict[str, Any]] = Field(default_factory=list)
    dynamic_facets: list[dict[str, Any]] = Field(default_factory=list)


class TrackBExtraction(BaseModel):
    raw_modifier_text: str
    target_color: str | None = None
    target_color_label: str | None = None
    min_price_usd: float | None = None
    max_price_usd: float | None = None
    attributes: list[str] = Field(default_factory=list)
    extractor: str = "none"
    extractor_ms: float = 0.0
    applied_inline_filters: dict[str, Any] = Field(default_factory=dict)
    null_color_fallback_note: str = (
        "Non-color SKUs (color_group IS NULL) supported cleanly when strict filter yields < min_k."
    )


class CutoffTelemetry(BaseModel):
    top1_sim: float
    tau_l1_min: float
    relative_gap_cutoff: float
    effective_cutoff: float
    pre_cutoff_count: int
    post_cutoff_count: int
    tail_trimmed_count: int
    score_curve: list[dict[str, Any]] = Field(default_factory=list)


class ColorPriceAccuracy(BaseModel):
    evaluated_top_n: int
    target_color: str | None = None
    max_price_usd: float | None = None
    color_match_count: int = 0
    color_accuracy_pct: float | None = None
    price_compliant_count: int = 0
    price_compliance_pct: float | None = None
    combined_pass_pct: float | None = None


class ImageCirSearchResponse(BaseModel):
    mode: Literal["visual", "dual_track_cir", "pure_vector_cir"]
    cir_mode: Literal["dual_track", "pure_vector"]
    modifier_text: str = ""
    preset_photo_key: str | None = None
    items: list[ProductSearchItem]
    active_filter_pills: list[dict[str, str]] = Field(default_factory=list)
    vision_crop: VisionCropTelemetry
    centroid_routing: CentroidRoutingTelemetry
    track_b_extraction: TrackBExtraction
    cutoff_telemetry: CutoffTelemetry
    color_price_accuracy: ColorPriceAccuracy
    xray: XRayTelemetry


# ---------------------------------------------------------------------------
# 5. Ultimate Best Combo Hero Query (UC-10)
# ---------------------------------------------------------------------------


class ComboSearchRequest(BaseModel):
    query: str = Field(
        default="quiet espresso machine under $400 with strong durability reviews and trending 30-day sales",
        min_length=1,
        max_length=400,
    )
    ai_filter_prompt: str | None = Field(default=None, max_length=400)
    max_price_usd: float | None = Field(default=None, gt=0.0)
    min_price_usd: float | None = Field(default=None, ge=0.0)
    l1_category_id: int | None = None
    top_k: int = Field(default=5, ge=1, le=10)
    candidate_pool_size: int = Field(default=25, ge=5, le=40)
    smart_batching: bool = True
    lexical_mode: Literal["bm25", "ga"] = "bm25"
    scann_num_leaves_to_search: int = Field(default=25, ge=1, le=100)
    scann_pre_reordering_num_neighbors: int = Field(default=250, ge=20, le=1000)
    include_explain: bool = False

    @field_validator("query")
    @classmethod
    def _strip_query(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("query must not be empty")
        return s


class ComboProductItem(BaseModel):
    rank: int
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    specs_short: str
    image_gcs_uri: str
    image_key: str
    l1_category_id: int
    l1_category_name: str
    color_group: str | None = None
    fulfillment_badge: str | None = None
    # Live OLTP USD price & inventory
    price_usd: float
    original_price_usd: float
    stock_qty: int
    stock_status: str
    promo_badge: str | None = None
    flash_sale_flag: bool = False
    # Hybrid Search + AI Functions
    vec_sim: float | None = None
    bm25_score: float | None = None
    rrf_score: float = 0.0
    ai_if_passed: bool = True
    ai_rank_score: float | None = None
    # Zero-ETL GCS Iceberg 30-day velocity & 12-month quality
    iceberg_units_30d: int = 0
    iceberg_revenue_30d_usd: float = 0.0
    iceberg_return_rate_12m_pct: float = 0.0
    # In-SQL ai.agg_summarize() over GCS Iceberg verified reviews
    verified_review_sample_count: int = 0
    verified_review_avg_rating: float = 0.0
    ai_review_consensus: str | None = None


class ComboPillarTelemetry(BaseModel):
    ai_search_status: str = "OK"
    oltp_live_stock_status: str = "OK"
    direct_iceberg_status: str = "OK"
    ai_if_smart_batch_status: str = "OK"
    ai_rank_status: str = "OK"
    ai_agg_summarize_status: str = "OK"
    smart_batching_enabled: bool = True
    ai_functions_model_id: str = "gemini-2.5-flash"
    ranker_model: str = "semantic-ranker-fast-005"
    iceberg_local_disk_bytes: int = 0
    guc_warnings: list[str] = Field(default_factory=list)


class ComboSearchResponse(BaseModel):
    query: str
    ai_filter_prompt: str
    max_price_usd: float | None = None
    smart_batching: bool
    execution_mode: Literal["SINGLE_COMPOSITE_SQL", "DEGRADED_FALLBACK"]
    degraded_stages: list[dict[str, Any]] = Field(default_factory=list)
    items: list[ComboProductItem]
    pillar_telemetry: ComboPillarTelemetry
    query_session_id: str
    intent: str
    weights: dict[str, float] = Field(default_factory=dict)
    intent_router_ms: float = 0.0
    embedding_wan_rtt_ms: float = 0.0
    composite_sql_ms: float = 0.0
    total_backend_ms: float = 0.0
    express_last_wake_ms: float | None = None
    sql_executed: str = ""
    explain_summary: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# 6. AI Functions Workbench: Smart Batch Benchmark, Catalog Studio, Smart Compare
# ---------------------------------------------------------------------------


class SmartBatchBenchmarkRequest(BaseModel):
    query: str = Field(
        default="compact kitchen gadgets safe for college dorm rooms under $75",
        min_length=1,
        max_length=300,
    )
    criterion: str = Field(
        default="compact, low-risk, and appropriate for a college dorm room with no open flames or exposed heating coils",
        min_length=3,
        max_length=400,
    )
    product_ids: list[int] | None = Field(default=None, max_length=30)
    max_price_usd: float | None = Field(default=None, gt=0.0)
    candidate_count: int = Field(default=12, ge=3, le=30)


class SmartBatchCandidateComparison(BaseModel):
    input_pos: int
    product_id: int
    sku_code: str
    title: str
    price_usd: float
    passed_unbatched: bool | None = None
    passed_batched: bool | None = None
    verdict_consistent: bool = True


class SmartBatchBenchmarkResponse(BaseModel):
    status: Literal["OK", "DEGRADED_PREVIEW_ERROR"]
    query: str
    criterion: str
    ai_functions_model_id: str
    candidate_count: int
    warmup_ms: float = 0.0
    unbatched_ms: float
    batched_ms: float
    smart_batch_off_ms: float = 0.0
    smart_batch_on_ms: float = 0.0
    speedup_ratio: float | None = None
    time_saved_ms: float = 0.0
    passed_count_unbatched: int = 0
    passed_count_batched: int = 0
    consistency_pct: float = 100.0
    estimated_rpc_calls_unbatched: int
    estimated_rpc_calls_batched: int
    candidates: list[SmartBatchCandidateComparison] = Field(default_factory=list)
    guc_warnings: list[str] = Field(default_factory=list)
    error_detail: str | None = None
    sql_executed: str = ""


class CatalogStudioRequest(BaseModel):
    product_id: int | None = None
    raw_blurb: str | None = Field(default=None, max_length=2000)
    title: str | None = Field(default=None, max_length=240)
    price_usd: float = Field(default=29.95, ge=0.0, le=100000.0)
    # Optional live 3-table onboarding (product_catalog + product_vectors + product_live_signals)
    publish_live_sku: bool = False
    sku_code: str | None = Field(default=None, max_length=64)
    l1_category_id: int = Field(default=40, ge=10, le=80)
    l2_category_id: int = Field(default=4001, ge=1001, le=9999)
    brand_id: int | None = None
    brand_name: str = Field(default="NovaCart Studio", max_length=120)
    color_group: str | None = Field(default=None, max_length=32)
    stock_qty: int = Field(default=25, ge=0, le=100000)
    fulfillment_badge: str = Field(default="Express 24h", max_length=64)

    @model_validator(mode="after")
    def _require_input(self) -> "CatalogStudioRequest":
        if self.product_id is None and not (self.raw_blurb and self.raw_blurb.strip()):
            raise ValueError("Provide either 'product_id' or non-empty 'raw_blurb'.")
        return self


class PublishedSkuSummary(BaseModel):
    product_id: int
    sku_code: str
    title: str
    price_usd: float
    stock_qty: int
    stock_status: str
    tables_written: list[str] = Field(
        default_factory=lambda: ["product_catalog", "product_vectors", "product_live_signals"]
    )
    signals_epoch: int


class CatalogStudioResponse(BaseModel):
    status: Literal["OK", "PARTIAL_FALLBACK"]
    mode: Literal["existing_sku", "raw_vendor_blurb"]
    ai_functions_model_id: str
    product_id: int | None = None
    sku_code: str | None = None
    title: str | None = None
    price_usd: float
    predicted_category: str | None = None
    occasion_tags: list[str] = Field(default_factory=list)
    extracted_specs: dict[str, Any] = Field(default_factory=dict)
    buyer_pitch: str | None = None
    published_sku: PublishedSkuSummary | None = None
    sql_latency_ms: float = 0.0
    function_statuses: dict[str, str] = Field(default_factory=dict)
    guc_warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    sql_executed: str = ""


class SmartCompareRequest(BaseModel):
    product_ids: list[int] = Field(..., min_length=2, max_length=4)
    shopper_priority: str | None = Field(
        default="best overall quality, durability, and USD value", max_length=300
    )

    @field_validator("product_ids")
    @classmethod
    def _dedupe_ids(cls, v: list[int]) -> list[int]:
        deduped = list(dict.fromkeys(int(pid) for pid in v))
        if len(deduped) < 2:
            raise ValueError("Provide at least 2 distinct product_ids to compare.")
        return deduped[:4]


class ComparedSkuMetric(BaseModel):
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    price_usd: float
    original_price_usd: float
    stock_qty: int
    stock_status: str
    rating_avg: float
    units_sold_12m: int = 0
    return_rate_12m_pct: float = 0.0


class SmartCompareResponse(BaseModel):
    status: Literal["OK", "DEGRADED_FALLBACK"]
    compared_count: int
    shopper_priority: str
    ai_functions_model_id: str
    skus: list[ComparedSkuMetric]
    ai_comparison_verdict: str
    sql_latency_ms: float = 0.0
    iceberg_grounded: bool = True
    error_detail: str | None = None
    sql_executed: str = ""


# ---------------------------------------------------------------------------
# 7. Direct Iceberg Analytics, Review AI Pulse & Lakehouse Radar (UC-07/08/09)
# ---------------------------------------------------------------------------


class ReturnReasonStat(BaseModel):
    return_reason: str
    returned_orders: int
    returned_units: int
    share_pct: float


class MonthlySalesPoint(BaseModel):
    order_month: str
    order_count: int
    units_sold: int
    gross_revenue_usd: float
    returned_units: int
    return_rate_pct: float


class RegionalSalesPoint(BaseModel):
    region: str
    order_count: int
    units_sold: int
    gross_revenue_usd: float
    return_rate_pct: float


class DemandForecastPoint(BaseModel):
    forecast_date: str
    predicted_units: float
    lower_bound_90: float
    upper_bound_90: float
    cumulative_demand: float
    projected_stockout_flag: bool
    cumulative_restock_value_usd: float


class DemandForecastSummary(BaseModel):
    horizon_days: int
    method: Literal["NATIVE_AI_FORECAST", "SQL_SEASONAL_MOVING_AVERAGE"]
    probe_status: str
    friction_note: str | None = None
    total_predicted_units: float = 0.0
    projected_stockout_date: str | None = None
    recommended_restock_units: int = 0
    recommended_restock_value_usd: float = 0.0
    points: list[DemandForecastPoint] = Field(default_factory=list)


class IcebergExplainProof(BaseModel):
    columnar_engine_used: bool = False
    iceberg_scan_used: bool = False
    execution_time_ms: float = 0.0
    planning_time_ms: float = 0.0
    scan_nodes: list[str] = Field(default_factory=list)
    iceberg_local_disk_bytes: int = 0


class ProductIcebergAnalyticsResponse(BaseModel):
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    current_price_usd: float
    current_stock_qty: int
    current_stock_status: str
    # 12m & 30d GCS Iceberg KPIs
    total_orders_12m: int
    units_sold_12m: int
    gross_revenue_12m_usd: float
    returned_units_12m: int
    return_rate_12m_pct: float
    units_sold_30d: int
    gross_revenue_30d_usd: float
    top_return_reasons: list[ReturnReasonStat] = Field(default_factory=list)
    monthly_trend: list[MonthlySalesPoint] = Field(default_factory=list)
    regional_breakdown: list[RegionalSalesPoint] = Field(default_factory=list)
    explain_proof: IcebergExplainProof
    demand_forecast: DemandForecastSummary
    cache_hit: bool = False
    sql_latency_ms: float = 0.0


class VerifiedReviewSample(BaseModel):
    review_id: int
    rating: int
    review_date: str
    review_title: str
    review_text: str
    verified_purchase: bool = True


class ProductReviewPulseResponse(BaseModel):
    status: Literal["OK", "NO_REVIEWS", "DEGRADED_FALLBACK"]
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    price_usd: float
    stock_status: str
    ai_functions_model_id: str
    analyzed_review_count: int
    summary_review_count: int = 0
    avg_verified_rating: float
    positive_count: int
    neutral_count: int
    negative_count: int
    positive_pct: float
    neutral_pct: float
    negative_pct: float
    buyer_consensus_summary: str
    sample_reviews: list[VerifiedReviewSample] = Field(default_factory=list)
    iceberg_reviews_local_disk_bytes: int = 0
    cache_hit: bool = False
    sql_latency_ms: float = 0.0
    error_detail: str | None = None
    sql_executed: str = ""


class RadarRiskItem(BaseModel):
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    l1_category_id: int
    l1_category_name: str
    price_usd: float
    original_price_usd: float
    stock_qty: int
    stock_status: str
    promo_badge: str | None = None
    flash_sale_flag: bool
    units_sold_30d: int
    gross_revenue_30d_usd: float
    units_sold_12m: int
    gross_revenue_12m_usd: float
    return_rate_12m_pct: float
    days_of_supply_est: float | None = None
    stockout_risk_usd: float


class RadarLeaderboardItem(BaseModel):
    product_id: int
    sku_code: str
    title: str
    brand_name: str
    l1_category_id: int
    l1_category_name: str
    image_key: str
    price_usd: float
    stock_qty: int
    stock_status: str
    order_count: int
    units_sold: int
    gross_revenue_usd: float
    returned_units: int
    return_rate_pct: float
    primary_return_reason: str | None = None


class IcebergRadarResponse(BaseModel):
    lookback_days: int
    low_stock_threshold: int
    l1_category_id: int | None = None
    flagged_sku_count: int
    total_stockout_risk_usd: float
    iceberg_orders_local_disk_bytes: int = 0
    risk_items: list[RadarRiskItem] = Field(default_factory=list)
    revenue_leaderboard: list[RadarLeaderboardItem] = Field(default_factory=list)
    cache_hit: bool = False
    sql_latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# 8. Flash-Sale HOT Isolation, Chaos & X-Ray Diagnostics (UC-05, UC-11, UC-12)
# ---------------------------------------------------------------------------


class FlashSaleRequest(BaseModel):
    product_id: int = 9843211
    action: Literal["stockout", "restock_flash_sale", "flash_sale_burst", "custom"] = "stockout"
    price_usd: float | None = Field(default=None, ge=0.0)
    stock_qty: int | None = Field(default=None, ge=0)
    stock_status: Literal["IN_STOCK", "LOW_STOCK", "PREORDER", "OUT_OF_STOCK"] | None = None
    stock_factor: float | None = Field(default=None, gt=0.0, le=1.0)
    promo_badge: str | None = None
    flash_sale_flag: bool | None = None
    burst_updates: int = Field(default=1, ge=1, le=500)


class TableStatDelta(BaseModel):
    table_name: str
    before_tup_upd: int
    after_tup_upd: int
    delta_tup_upd: int
    before_hot_upd: int
    after_hot_upd: int
    delta_hot_upd: int
    hot_ratio_pct: float | None = None


class FlashSaleResponse(BaseModel):
    status: str = "OK"
    action: str
    product_id: int
    updates_executed: int = 1
    update_latency_ms: float
    hot_update_verified: bool
    zero_vector_churn_verified: bool
    product_live_signals_stats: TableStatDelta
    product_vectors_stats: TableStatDelta
    updated_signal: dict[str, Any]
    signals_epoch: int


class ChaosConfigRequest(BaseModel):
    chaos_mode: Literal["normal", "429", "timeout_500ms"] = "normal"


class ChaosConfigResponse(BaseModel):
    chaos_mode: Literal["normal", "429", "timeout_500ms"]
    circuit_breaker_state: Literal["CLOSED", "OPEN", "HALF_OPEN"]
    message: str


class ExplainRequest(BaseModel):
    target: Literal["search", "iceberg_analytics", "iceberg_radar"] = "search"
    query_session_id: str | None = None
    query: str | None = None
    product_id: int | None = None
    lexical_mode: Literal["ga", "bm25"] | None = None
    l1_category_id: int | None = None
    brand_id: int | None = None
    color_group: str | None = None
    colors: list[str] | None = None
    min_price_usd: float | None = None
    max_price_usd: float | None = None
    in_stock_only: bool = False
    scann_num_leaves_to_search: int = Field(default=25, ge=1, le=100)
    scann_pre_reordering_num_neighbors: int = Field(default=250, ge=20, le=1000)


class ExplainResponse(BaseModel):
    query_session_id: str | None = None
    sql_variant: str
    planning_time_ms: float
    execution_time_ms: float
    shared_hit_blocks: int
    shared_read_blocks: int
    buffer_hit_ratio_pct: float
    scann_used: bool
    inline_filter_verified: bool
    bitmap_assisted_vector_scan: bool = False
    bm25_index_used: bool = False
    trgm_index_used: bool = False
    columnar_engine_used: bool = False
    iceberg_scan_used: bool = False
    vector_scan_node: str | None = None
    rows_removed_by_vector_filter: int = 0
    scan_nodes: list[str] = Field(default_factory=list)
    vector_storage_modes: dict[str, str] = Field(default_factory=dict)
    sql_text: str
    raw_plan_json: list[dict[str, Any]]


class RecallRequest(BaseModel):
    query_session_id: str | None = None
    vector_column: Literal["multimodal_embedding", "image_embedding"] = "multimodal_embedding"
    top_k: int = Field(default=50, ge=10, le=100)
    num_leaves_to_search: int = Field(default=25, ge=1, le=100)
    pre_reordering_num_neighbors: int = Field(default=250, ge=20, le=1000)


class RecallResponse(BaseModel):
    query_session_id: str | None = None
    vector_column: str
    top_k: int
    recall: float
    recall_pct: float
    target_met: bool
    ann_execution_time_ms: float
    ground_truth_execution_time_ms: float
    speedup_x: float | None = None
    index_type: str
    query_time_configurations: dict[str, Any]
    dba_best_practice_notice: str


class StorageTableBreakdown(BaseModel):
    relation_name: str
    access_method: str | None = None
    total_bytes: int
    total_mb: float
    total_pretty: str
    heap_pretty: str
    indexes_pretty: str
    est_rows: int


class VectorStorageAuditItem(BaseModel):
    table_name: str
    column_name: str
    attstorage: str
    storage_status: str


class HotUpdateAuditItem(BaseModel):
    table_name: str
    storage_options: list[str] = Field(default_factory=list)
    index_count: int
    n_live_tup: int
    n_dead_tup: int
    n_tup_ins: int
    n_tup_upd: int
    n_tup_hot_upd: int
    hot_update_ratio_pct: float | None = None


class ColumnarRelationItem(BaseModel):
    database_name: str
    schema_name: str
    relation_name: str
    status: str
    total_block_count: int = 0
    invalid_block_count: int = 0
    invalid_percentage: float = 0.0


class ExpressTelemetryResponse(BaseModel):
    database_name: str
    db_size_bytes: int
    db_size_mb: float
    db_size_pretty: str
    free_tier_limit_gb: float = 2.0
    express_cap_gb: float = 20.0
    pct_of_2gb_free_tier: float
    pct_of_20gb_express_cap: float
    storage_budget_status: str
    table_storage: list[StorageTableBreakdown] = Field(default_factory=list)
    columnar_engine_cap_mb: int = 400
    columnar_memory_available: Any = None
    columnar_relations: list[ColumnarRelationItem] = Field(default_factory=list)
    active_flags: dict[str, str] = Field(default_factory=dict)
    active_extensions: dict[str, str] = Field(default_factory=dict)
    vector_index_label: str = "ScaNN SQ8 (Multimodal + Visual)"
    vector_storage_audit: list[VectorStorageAuditItem] = Field(default_factory=list)
    all_vectors_external: bool = False
    hot_update_audit: list[HotUpdateAuditItem] = Field(default_factory=list)
    connections: dict[str, Any] = Field(default_factory=dict)
    express_lifecycle: dict[str, Any] = Field(default_factory=dict)
    cache_backend: str = "memory"
    sql_latency_ms: float = 0.0
