/**
 * Strongly typed frontend contract matching src/backend/app/models/schemas.py 100% verbatim.
 * Strictly English-only & USD ($) pricing.
 */

export type WorkspaceTab = "storefront" | "radar" | "studio";
export type LexicalMode = "bm25" | "ga";
export type RecallVectorColumn = "multimodal_embedding" | "image_embedding";
export type ChaosMode = "normal" | "429" | "timeout_500ms";
export type CirMode = "dual_track" | "pure_vector";
export type SortMode = "relevance" | "price_asc" | "price_desc" | "sales_desc";

// ---------------------------------------------------------------------------
// 1. Health & Express Lifecycle
// ---------------------------------------------------------------------------

export interface ComponentHealth {
  status: "OK" | "IDLE_READY" | "DEGRADED" | "ERROR";
  latency_ms: number;
  details: Record<string, unknown>;
}

export interface HealthResponse {
  status: "OK" | "DEGRADED" | "ERROR";
  service: string;
  region: string;
  cache_backend: "memory" | "valkey";
  alloydb: ComponentHealth;
  cache: ComponentHealth;
  active_embedding_profile: Record<string, unknown>;
  ai_functions_model_id: string;
  ranker_model: string;
  chaos_mode: ChaosMode;
  intent_router?: Record<string, unknown> | null;
  express_telemetry?: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// 2. Catalog Facets, Presets & Product Detail (100% English + USD)
// ---------------------------------------------------------------------------

export interface L2CategoryMeta {
  category_id: number;
  name: string;
  sku_count: number;
}

export interface CategoryMeta {
  category_id: number;
  name: string;
  sku_count: number;
  empirical_sim_floor: number | null;
  l2_categories: L2CategoryMeta[];
}

export interface BrandMeta {
  brand_id: number;
  brand_name: string;
  aliases: string[];
  sku_count: number;
}

export interface ColorMeta {
  color_group: string;
  label: string;
  hex_swatch: string;
  sku_count: number;
}

export interface FulfillmentFacetMeta {
  badge: string;
  sku_count: number;
}

export interface CatalogFacetsResponse {
  total_skus: number;
  in_stock_skus: number;
  categories: CategoryMeta[];
  top_brands: BrandMeta[];
  colors: ColorMeta[];
  fulfillment_badges: FulfillmentFacetMeta[];
  price_range_usd: {
    min_usd: number;
    max_usd: number;
  };
}

export interface PresetPhotoMeta {
  key: string;
  filename: string;
  gcs_uri: string;
  image_proxy_path: string;
  label: string;
  target_uc: string;
  expected_tier: string;
  suggested_modifier: string;
}

export interface PresetQueryPhotosResponse {
  photos: PresetPhotoMeta[];
}

export interface DemoScenario {
  id: string;
  uc_id: string;
  category: "best_combo" | "ai_search" | "ai_functions" | "direct_iceberg";
  title: string;
  subtitle: string;
  endpoint: string;
  method: "GET" | "POST";
  query: string;
  payload: Record<string, unknown>;
  highlight_badges: string[];
}

export interface DemoScenariosResponse {
  best_combo: DemoScenario[];
  ai_search: DemoScenario[];
  ai_functions: DemoScenario[];
  direct_iceberg: DemoScenario[];
  all_scenarios: DemoScenario[];
}

export interface ProductDetailResponse {
  product_id: number;
  sku_code: string;
  title: string;
  description: string;
  specs_short: string;
  specs_json: Record<string, unknown>;
  image_gcs_uri: string;
  image_key: string;
  l1_category_id: number;
  l1_category_name: string;
  l2_category_id: number;
  l2_category_name: string;
  brand_id: number;
  brand_name: string;
  color_group: string | null;
  fulfillment_badge: string | null;
  price_usd: number;
  original_price_usd: number;
  promo_badge: string | null;
  stock_qty: number;
  stock_status: string;
  stock_factor: number;
  sales_30d: number;
  sales_norm: number;
  rating_avg: number;
  rating_count: number;
  rating_norm: number;
  cvr_norm: number;
  biz_score: number;
  flash_sale_flag: boolean;
  embedding_model_id: string;
  embedding_dim: number;
  is_active: boolean;
}

// ---------------------------------------------------------------------------
// 3. Hybrid Text Search & Top-300 Cached Pagination
// ---------------------------------------------------------------------------

export interface TextSearchRequest {
  query: string;
  page?: number;
  page_size?: number;
  lexical_mode?: LexicalMode;
  l1_category_id?: number | null;
  l2_category_id?: number | null;
  brand_id?: number | null;
  color_group?: string | null;
  colors?: string[] | null;
  min_price_usd?: number | null;
  max_price_usd?: number | null;
  in_stock_only?: boolean;
  auto_parse_budget?: boolean;
  alpha?: number;
  gate_enabled?: boolean;
  selective_gating?: boolean;
  chaos_mode?: ChaosMode | null;
  bypass_cache?: boolean;
  enable_zero_result_rewrite?: boolean;
  ai_filter_prompt?: string | null;
  smart_batching?: boolean;
  ai_filter_pool_size?: number;
  scann_num_leaves_to_search?: number;
  scann_pre_reordering_num_neighbors?: number;
}

export interface ScoreBreakdown {
  tier: "1_RERANKED" | "2_RRF" | "VISUAL_CIR";
  rel_score: number;
  vec_sim: number | null;
  vec_rank: number | null;
  lex_score: number | null;
  lex_rank: number | null;
  lex_hit: boolean;
  rrf_score: number | null;
  ai_rank_score: number | null;
  rrf_pos: number | null;
  rerank_pos: number | null;
  rank_delta: number | null;
  gate_passed: boolean;
  gate_reason: string;
  naive_additive_mode: boolean;
  sales_norm: number;
  rating_norm: number;
  cvr_norm: number;
  biz_score: number;
  alpha_applied: number;
  biz_multiplier: number;
  soft_category_boost: number;
  stock_factor: number;
  final_score: number;
  formula_display: string;
}

export interface ProductSearchItem {
  rank: number;
  product_id: number;
  sku_code: string;
  title: string;
  description?: string;
  specs_short: string;
  image_gcs_uri: string;
  image_key: string;
  l1_category_id: number;
  l1_category_name: string;
  l2_category_id: number;
  brand_id: number;
  brand_name: string;
  color_group: string | null;
  fulfillment_badge?: string | null;
  price_usd: number;
  original_price_usd: number;
  promo_badge: string | null;
  stock_qty: number;
  stock_status: string;
  stock_factor: number;
  sales_30d: number;
  rating_avg: number;
  rating_count: number;
  flash_sale_flag: boolean;
  ai_if_passed?: boolean | null;
  score_breakdown?: ScoreBreakdown;
  // Optional inline Combo / Iceberg enrichment fields mapped from ComboProductItem
  iceberg_units_30d?: number | null;
  iceberg_revenue_30d_usd?: number | null;
  iceberg_return_rate_12m_pct?: number | null;
  verified_review_sample_count?: number | null;
  ai_review_consensus?: string | null;
}

export interface PaginationMeta {
  pool_key: string;
  page: number;
  page_size: number;
  total_pool_size: number;
  max_semantic_pages: number;
  capped_count: number;
  count_is_capped: boolean;
  count_source:
    | "lexical_capped"
    | "semantic_fallback"
    | "visual_cir"
    | "ai_filtered";
  count_banner: string;
  is_last_semantic_page: boolean;
  boundary_nudge: string | null;
}

export interface RewriteNotice {
  triggered: boolean;
  original_query: string;
  rewritten_query: string;
  model_id: string;
  latency_ms: number;
  initial_lexical_hits: number;
  banner: string;
}

export interface AiFilterTelemetry {
  enabled: boolean;
  criterion: string | null;
  smart_batching: boolean;
  status: "NOT_REQUESTED" | "APPLIED" | "FALLBACK_UNFILTERED";
  candidates_evaluated: number;
  candidates_passed: number;
  latency_ms: number;
  guc_warnings: string[];
  error_message: string | null;
}

export interface LatencyWaterfall {
  intent_router_ms: number;
  vision_crop_ms: number;
  embedding_wan_rtt_ms: number;
  centroid_routing_ms: number;
  track_b_parser_ms: number;
  alloydb_hybrid_sql_ms: number;
  alloydb_capped_count_ms: number;
  ai_if_ms: number;
  ai_rank_ms: number;
  business_fusion_ms: number;
  cache_ms: number;
  alloydb_pk_hydrate_ms: number;
  flash_lite_rewrite_ms: number;
  total_backend_ms: number;
  pure_db_and_cache_ms: number;
  external_ai_wan_ms: number;
}

export interface XRayTelemetry {
  query_session_id: string;
  waterfall_ms: LatencyWaterfall;
  intent: string;
  intent_reason: string;
  weights: Record<string, number>;
  lexical_mode: "ga" | "bm25" | "visual_only" | "cir_multimodal";
  lexical_badge: string;
  ai_rank_status:
    | "TRIGGERED"
    | "SKIPPED_SELECTIVE_GATING"
    | "FALLBACK_RRF"
    | "NOT_APPLICABLE";
  ai_rank_model: string;
  ai_rank_candidates: number;
  ai_rank_estimated_cost_usd: number;
  ai_filter?: AiFilterTelemetry;
  circuit_breaker_state: "CLOSED" | "OPEN" | "HALF_OPEN";
  fault_injected: string | null;
  governance_alert: string | null;
  cache_backend: "memory" | "valkey";
  cache_status:
    | "L1_HIT"
    | "L1_MISS_POPULATED"
    | "POOL_HIT"
    | "POOL_RECOVERED"
    | "BYPASSED";
  cache_pool_ttl_s: number;
  ai_calls: number;
  scann_calls: number;
  cross_page_duplicates: number;
  active_filters: Record<string, unknown>;
  gate_enabled: boolean;
  alpha: number;
  active_embedding_model?: string | null;
  active_embedding_region?: string | null;
  active_vector_column?: string | null;
  embedding_profile?: Record<string, unknown>;
  express_last_wake_ms?: number | null;
  sql_summary: string;
  capped_count_sql: string;
}

export interface TextSearchResponse {
  query: string;
  effective_query: string;
  items: ProductSearchItem[];
  pagination: PaginationMeta;
  rewrite_notice: RewriteNotice | null;
  xray: XRayTelemetry;
}

// ---------------------------------------------------------------------------
// 4. Visual & Dual-Track CIR Search (UC-02)
// ---------------------------------------------------------------------------

export interface DetectedObject {
  name: string;
  score: number;
  area: number;
  ignored_background: boolean;
  normalized_vertices: Array<{ x: number; y: number }>;
}

export interface VisionCropTelemetry {
  crop_applied: boolean;
  detected_objects: DetectedObject[];
  ignored_background_objects: string[];
  selected_label: string | null;
  selected_score: number | null;
  normalized_bbox: Array<{ x: number; y: number }>;
  cropped_image_b64: string;
  vision_latency_ms: number;
}

export interface CentroidCandidate {
  category_id: number;
  category_name: string;
  best_l2_id: number | null;
  best_l2_name: string | null;
  cos_sim: number;
  confidence_prob: number;
  empirical_sim_floor: number;
  sample_count: number;
}

export interface CategoryChip {
  category_id: number | null;
  label: string;
  confidence_prob?: number;
  recommended?: boolean;
}

export interface DynamicFacet {
  category_id: number;
  name: string;
  count: number;
}

export interface CentroidRoutingTelemetry {
  tier:
    | "TIER_1_INLINE_FILTER"
    | "TIER_2_SOFT_BOOST_1.20X"
    | "TIER_3_DYNAMIC_FACETS";
  p_top1: number;
  softmax_temperature: number;
  routing_method: string;
  centroid_query_ms: number;
  inline_filter_l1_id: number | null;
  inline_fallback_triggered: boolean;
  top3_categories: CentroidCandidate[];
  category_chips: CategoryChip[];
  dynamic_facets: DynamicFacet[];
}

export interface TrackBExtraction {
  raw_modifier_text: string;
  target_color: string | null;
  target_color_label: string | null;
  min_price_usd: number | null;
  max_price_usd: number | null;
  attributes: string[];
  extractor: string;
  extractor_ms: number;
  applied_inline_filters: Record<string, unknown>;
  null_color_fallback_note: string;
}

export interface ScoreCurvePoint {
  rank: number;
  product_id: number;
  sim: number;
  kept: boolean;
}

export interface CutoffTelemetry {
  top1_sim: number;
  tau_l1_min: number;
  relative_gap_cutoff: number;
  effective_cutoff: number;
  pre_cutoff_count: number;
  post_cutoff_count: number;
  tail_trimmed_count: number;
  score_curve: ScoreCurvePoint[];
}

export interface ColorPriceAccuracy {
  evaluated_top_n: number;
  target_color: string | null;
  max_price_usd: number | null;
  color_match_count: number;
  color_accuracy_pct: number | null;
  price_compliant_count: number;
  price_compliance_pct: number | null;
  combined_pass_pct: number | null;
}

export interface ActiveFilterPill {
  type: string;
  label: string;
}

export interface ImageCirSearchResponse {
  mode: "visual" | "dual_track_cir" | "pure_vector_cir";
  cir_mode: CirMode;
  modifier_text: string;
  preset_photo_key: string | null;
  items: ProductSearchItem[];
  active_filter_pills: ActiveFilterPill[];
  vision_crop: VisionCropTelemetry;
  centroid_routing: CentroidRoutingTelemetry;
  track_b_extraction: TrackBExtraction;
  cutoff_telemetry: CutoffTelemetry;
  color_price_accuracy: ColorPriceAccuracy;
  xray: XRayTelemetry;
}

// ---------------------------------------------------------------------------
// 5. Ultimate Best Combo Hero Query (UC-10)
// ---------------------------------------------------------------------------

export interface ComboSearchRequest {
  query?: string;
  ai_filter_prompt?: string | null;
  max_price_usd?: number | null;
  min_price_usd?: number | null;
  l1_category_id?: number | null;
  top_k?: number;
  candidate_pool_size?: number;
  smart_batching?: boolean;
  lexical_mode?: LexicalMode;
  scann_num_leaves_to_search?: number;
  scann_pre_reordering_num_neighbors?: number;
  include_explain?: boolean;
}

export interface ComboProductItem {
  rank: number;
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  specs_short: string;
  image_gcs_uri: string;
  image_key: string;
  l1_category_id: number;
  l1_category_name: string;
  color_group: string | null;
  fulfillment_badge: string | null;
  price_usd: number;
  original_price_usd: number;
  stock_qty: number;
  stock_status: string;
  promo_badge: string | null;
  flash_sale_flag: boolean;
  vec_sim: number | null;
  bm25_score: number | null;
  rrf_score: number;
  ai_if_passed: boolean;
  ai_rank_score: number | null;
  iceberg_units_30d: number;
  iceberg_revenue_30d_usd: number;
  iceberg_return_rate_12m_pct: number;
  verified_review_sample_count: number;
  verified_review_avg_rating: number;
  ai_review_consensus: string | null;
}

export interface ComboPillarTelemetry {
  ai_search_status: string;
  oltp_live_stock_status: string;
  direct_iceberg_status: string;
  ai_if_smart_batch_status: string;
  ai_rank_status: string;
  ai_agg_summarize_status: string;
  smart_batching_enabled: boolean;
  ai_functions_model_id: string;
  ranker_model: string;
  iceberg_local_disk_bytes: number;
  guc_warnings: string[];
}

export interface ComboSearchResponse {
  query: string;
  ai_filter_prompt: string;
  max_price_usd: number | null;
  smart_batching: boolean;
  execution_mode: "SINGLE_COMPOSITE_SQL" | "DEGRADED_FALLBACK";
  degraded_stages: Array<Record<string, unknown>>;
  items: ComboProductItem[];
  pillar_telemetry: ComboPillarTelemetry;
  query_session_id: string;
  intent: string;
  weights: Record<string, number>;
  intent_router_ms: number;
  embedding_wan_rtt_ms: number;
  composite_sql_ms: number;
  total_backend_ms: number;
  express_last_wake_ms: number | null;
  sql_executed: string;
  explain_summary: Record<string, unknown> | null;
}

// ---------------------------------------------------------------------------
// 6. AI Functions Workbench: Smart Batch Benchmark, Catalog Studio, Smart Compare
// ---------------------------------------------------------------------------

export interface SmartBatchBenchmarkRequest {
  query?: string;
  criterion?: string;
  product_ids?: number[] | null;
  max_price_usd?: number | null;
  candidate_count?: number;
}

export interface SmartBatchCandidateComparison {
  input_pos: number;
  product_id: number;
  sku_code: string;
  title: string;
  price_usd: number;
  passed_unbatched: boolean | null;
  passed_batched: boolean | null;
  verdict_consistent: boolean;
}

export interface SmartBatchBenchmarkResponse {
  status: "OK" | "DEGRADED_PREVIEW_ERROR";
  query: string;
  criterion: string;
  ai_functions_model_id: string;
  candidate_count: number;
  unbatched_ms: number;
  batched_ms: number;
  speedup_ratio: number | null;
  time_saved_ms: number;
  passed_count_unbatched: number;
  passed_count_batched: number;
  consistency_pct: number;
  estimated_rpc_calls_unbatched: number;
  estimated_rpc_calls_batched: number;
  candidates: SmartBatchCandidateComparison[];
  guc_warnings: string[];
  error_detail: string | null;
  sql_executed: string;
}

export interface CatalogStudioRequest {
  product_id?: number | null;
  raw_blurb?: string | null;
  title?: string | null;
  price_usd?: number;
  publish_live_sku?: boolean;
  sku_code?: string | null;
  l1_category_id?: number;
  l2_category_id?: number;
  brand_id?: number | null;
  brand_name?: string;
  color_group?: string | null;
  stock_qty?: number;
  fulfillment_badge?: string;
}

export interface PublishedSkuSummary {
  product_id: number;
  sku_code: string;
  title: string;
  price_usd: number;
  stock_qty: number;
  stock_status: string;
  tables_written: string[];
  signals_epoch: number;
}

export interface CatalogStudioResponse {
  status: "OK" | "PARTIAL_FALLBACK";
  mode: "existing_sku" | "raw_vendor_blurb";
  ai_functions_model_id: string;
  product_id: number | null;
  sku_code: string | null;
  title: string | null;
  price_usd: number;
  predicted_category: string | null;
  occasion_tags: string[];
  extracted_specs: Record<string, unknown>;
  buyer_pitch: string | null;
  published_sku: PublishedSkuSummary | null;
  sql_latency_ms: number;
  function_statuses: Record<string, string>;
  guc_warnings: string[];
  errors: string[];
  sql_executed: string;
}

export interface SmartCompareRequest {
  product_ids: number[];
  shopper_priority?: string;
}

export interface ComparedSkuMetric {
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  price_usd: number;
  original_price_usd: number;
  stock_qty: number;
  stock_status: string;
  rating_avg: number;
  units_sold_12m: number;
  return_rate_12m_pct: number;
}

export interface SmartCompareResponse {
  status: "OK" | "DEGRADED_FALLBACK";
  compared_count: number;
  shopper_priority: string;
  ai_functions_model_id: string;
  skus: ComparedSkuMetric[];
  ai_comparison_verdict: string;
  sql_latency_ms: number;
  iceberg_grounded: boolean;
  error_detail: string | null;
  sql_executed: string;
}

// ---------------------------------------------------------------------------
// 7. Direct Iceberg Analytics, Review AI Pulse & Lakehouse Radar (UC-07/08/09)
// ---------------------------------------------------------------------------

export interface ReturnReasonStat {
  return_reason: string;
  returned_orders: number;
  returned_units: number;
  share_pct: number;
}

export interface MonthlySalesPoint {
  order_month: string;
  order_count: number;
  units_sold: number;
  gross_revenue_usd: number;
  returned_units: number;
  return_rate_pct: number;
}

export interface RegionalSalesPoint {
  region: string;
  order_count: number;
  units_sold: number;
  gross_revenue_usd: number;
  return_rate_pct: number;
}

export interface DemandForecastPoint {
  forecast_date: string;
  predicted_units: number;
  lower_bound_90: number;
  upper_bound_90: number;
  cumulative_demand: number;
  projected_stockout_flag: boolean;
  cumulative_restock_value_usd: number;
}

export interface DemandForecastSummary {
  horizon_days: number;
  method: "NATIVE_AI_FORECAST" | "SQL_SEASONAL_MOVING_AVERAGE";
  probe_status: string;
  friction_note: string | null;
  total_predicted_units: number;
  projected_stockout_date: string | null;
  recommended_restock_units: number;
  recommended_restock_value_usd: number;
  points: DemandForecastPoint[];
}

export interface IcebergExplainProof {
  columnar_engine_used: boolean;
  iceberg_scan_used: boolean;
  execution_time_ms: number;
  planning_time_ms: number;
  scan_nodes: string[];
  iceberg_local_disk_bytes: number;
}

export interface ProductIcebergAnalyticsResponse {
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  current_price_usd: number;
  current_stock_qty: number;
  current_stock_status: string;
  total_orders_12m: number;
  units_sold_12m: number;
  gross_revenue_12m_usd: number;
  returned_units_12m: number;
  return_rate_12m_pct: number;
  units_sold_30d: number;
  gross_revenue_30d_usd: number;
  top_return_reasons: ReturnReasonStat[];
  monthly_trend: MonthlySalesPoint[];
  regional_breakdown: RegionalSalesPoint[];
  explain_proof: IcebergExplainProof;
  demand_forecast: DemandForecastSummary;
  sql_latency_ms: number;
}

export interface VerifiedReviewSample {
  review_id: number;
  rating: number;
  review_date: string;
  review_title: string;
  review_text: string;
  verified_purchase: boolean;
}

export interface ProductReviewPulseResponse {
  status: "OK" | "NO_REVIEWS" | "DEGRADED_FALLBACK";
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  price_usd: number;
  stock_status: string;
  ai_functions_model_id: string;
  analyzed_review_count: number;
  avg_verified_rating: number;
  positive_count: number;
  neutral_count: number;
  negative_count: number;
  positive_pct: number;
  neutral_pct: number;
  negative_pct: number;
  buyer_consensus_summary: string;
  sample_reviews: VerifiedReviewSample[];
  iceberg_reviews_local_disk_bytes: number;
  sql_latency_ms: number;
  error_detail: string | null;
  sql_executed: string;
}

export interface RadarRiskItem {
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  l1_category_id: number;
  l1_category_name: string;
  price_usd: number;
  original_price_usd: number;
  stock_qty: number;
  stock_status: string;
  promo_badge: string | null;
  flash_sale_flag: boolean;
  units_sold_30d: number;
  gross_revenue_30d_usd: number;
  units_sold_12m: number;
  gross_revenue_12m_usd: number;
  return_rate_12m_pct: number;
  days_of_supply_est: number | null;
  stockout_risk_usd: number;
}

export interface RadarLeaderboardItem {
  product_id: number;
  sku_code: string;
  title: string;
  brand_name: string;
  l1_category_id: number;
  l1_category_name: string;
  image_key: string;
  price_usd: number;
  stock_qty: number;
  stock_status: string;
  order_count: number;
  units_sold: number;
  gross_revenue_usd: number;
  returned_units: number;
  return_rate_pct: number;
  primary_return_reason: string | null;
}

export interface IcebergRadarResponse {
  lookback_days: number;
  low_stock_threshold: number;
  l1_category_id: number | null;
  flagged_sku_count: number;
  total_stockout_risk_usd: number;
  iceberg_orders_local_disk_bytes: number;
  risk_items: RadarRiskItem[];
  revenue_leaderboard: RadarLeaderboardItem[];
  sql_latency_ms: number;
}

// ---------------------------------------------------------------------------
// 8. Flash-Sale HOT Isolation, Chaos & X-Ray Diagnostics (UC-05, UC-11, UC-12)
// ---------------------------------------------------------------------------

export interface FlashSaleRequest {
  product_id: number;
  action: "stockout" | "restock_flash_sale" | "flash_sale_burst" | "custom";
  price_usd?: number | null;
  stock_qty?: number | null;
  stock_status?: "IN_STOCK" | "LOW_STOCK" | "PREORDER" | "OUT_OF_STOCK" | null;
  stock_factor?: number | null;
  promo_badge?: string | null;
  flash_sale_flag?: boolean | null;
  burst_updates?: number;
}

export interface TableStatDelta {
  table_name: string;
  before_tup_upd: number;
  after_tup_upd: number;
  delta_tup_upd: number;
  before_hot_upd: number;
  after_hot_upd: number;
  delta_hot_upd: number;
  hot_ratio_pct?: number | null;
}

export interface FlashSaleResponse {
  status: string;
  action: string;
  product_id: number;
  updates_executed: number;
  update_latency_ms: number;
  hot_update_verified: boolean;
  zero_vector_churn_verified: boolean;
  product_live_signals_stats: TableStatDelta;
  product_vectors_stats: TableStatDelta;
  updated_signal: {
    product_id: number;
    price_usd: number;
    original_price_usd: number;
    promo_badge: string | null;
    stock_qty: number;
    stock_status: string;
    stock_factor: number;
    flash_sale_flag: boolean;
    updated_at?: string;
  };
  signals_epoch: number;
}

export interface ChaosConfigResponse {
  chaos_mode: ChaosMode;
  circuit_breaker_state: "CLOSED" | "OPEN" | "HALF_OPEN";
  message: string;
}

export interface ExplainRequest {
  target?: "search" | "iceberg_analytics" | "iceberg_radar";
  query_session_id?: string | null;
  query?: string | null;
  product_id?: number | null;
  lexical_mode?: LexicalMode | null;
  l1_category_id?: number | null;
  brand_id?: number | null;
  color_group?: string | null;
  colors?: string[] | null;
  min_price_usd?: number | null;
  max_price_usd?: number | null;
  in_stock_only?: boolean;
  scann_num_leaves_to_search?: number;
  scann_pre_reordering_num_neighbors?: number;
}

export interface ExplainResponse {
  query_session_id: string | null;
  sql_variant: string;
  planning_time_ms: number;
  execution_time_ms: number;
  shared_hit_blocks: number;
  shared_read_blocks: number;
  buffer_hit_ratio_pct: number;
  scann_used: boolean;
  inline_filter_verified: boolean;
  bitmap_assisted_vector_scan: boolean;
  bm25_index_used: boolean;
  columnar_engine_used: boolean;
  iceberg_scan_used: boolean;
  vector_scan_node: string | null;
  rows_removed_by_vector_filter: number;
  scan_nodes: string[];
  vector_storage_modes: Record<string, string>;
  sql_text: string;
  raw_plan_json: Array<Record<string, unknown>>;
}

export interface RecallRequest {
  query_session_id?: string | null;
  vector_column?: RecallVectorColumn;
  top_k?: number;
  num_leaves_to_search?: number;
  pre_reordering_num_neighbors?: number;
}

export interface RecallResponse {
  query_session_id: string | null;
  vector_column: string;
  top_k: number;
  recall: number;
  recall_pct: number;
  target_met: boolean;
  ann_execution_time_ms: number;
  ground_truth_execution_time_ms: number;
  speedup_x: number | null;
  index_type: string;
  query_time_configurations: Record<string, unknown>;
  dba_best_practice_notice: string;
}

export interface StorageTableBreakdown {
  relation_name: string;
  access_method: string | null;
  total_bytes: number;
  total_mb: number;
  total_pretty: string;
  heap_pretty: string;
  indexes_pretty: string;
  est_rows: number;
}

export interface VectorStorageAuditItem {
  table_name: string;
  column_name: string;
  attstorage: string;
  storage_status: string;
}

export interface HotUpdateAuditItem {
  table_name: string;
  storage_options: string[];
  index_count: number;
  n_live_tup: number;
  n_dead_tup: number;
  n_tup_ins: number;
  n_tup_upd: number;
  n_tup_hot_upd: number;
  hot_update_ratio_pct: number | null;
}

export interface ColumnarRelationItem {
  database_name: string;
  schema_name: string;
  relation_name: string;
  status: string;
  total_block_count: number;
  invalid_block_count: number;
  invalid_percentage: number;
}

export interface ExpressTelemetryResponse {
  database_name: string;
  db_size_bytes: number;
  db_size_mb: number;
  db_size_pretty: string;
  free_tier_limit_gb: number;
  express_cap_gb: number;
  pct_of_2gb_free_tier: number;
  pct_of_20gb_express_cap: number;
  storage_budget_status: string;
  table_storage: StorageTableBreakdown[];
  columnar_engine_cap_mb: number;
  columnar_memory_available: unknown;
  columnar_relations: ColumnarRelationItem[];
  active_flags: Record<string, string>;
  vector_storage_audit: VectorStorageAuditItem[];
  all_vectors_external: boolean;
  hot_update_audit: HotUpdateAuditItem[];
  connections: Record<string, unknown>;
  express_lifecycle: Record<string, unknown>;
  cache_backend: string;
  sql_latency_ms: number;
}
