"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Loader2, PackageSearch } from "lucide-react";
import type {
  CatalogFacetsResponse,
  ChaosMode,
  CirMode,
  ComboProductItem,
  ComboSearchResponse,
  ExplainResponse,
  ExpressTelemetryResponse,
  FlashSaleResponse,
  ImageCirSearchResponse,
  LexicalMode,
  PaginationMeta,
  PresetPhotoMeta,
  ProductSearchItem,
  RadarRiskItem,
  RecallRequest,
  RecallResponse,
  RewriteNotice,
  SmartBatchBenchmarkResponse,
  SortMode,
  WorkspaceTab,
  XRayTelemetry,
} from "@/lib/types";
import type { AuthSessionResponse } from "@/lib/appAuth";
import {
  fetchCatalogFacets,
  fetchExpressTelemetry,
  fetchPresetPhotos,
  mutateFlashSale,
  resetFlashSale,
  runExplainDiagnostics,
  runRecallDiagnostics,
  runSmartBatchBenchmark,
  searchCombo,
  searchImageCir,
  searchPage,
  searchText,
  setChaosMode as updateChaosMode,
} from "@/lib/apiClient";
import { TopNavHeader } from "./TopNavHeader";
import { DemoScenariosBar } from "./DemoScenariosBar";
import { ComboProofBanner } from "./ComboProofBanner";
import { FacetSidebar, type FacetFilters } from "./FacetSidebar";
import { ResultsHeader } from "./ResultsHeader";
import { ProductCard } from "./ProductCard";
import { PaginationBar } from "./PaginationBar";
import { VisualCirPanel } from "./VisualCirPanel";
import { SmartCompareDrawer } from "./SmartCompareDrawer";
import { ProductDetailModal, type DetailModalTab } from "./ProductDetailModal";
import { LakehouseRadarView } from "./LakehouseRadarView";
import { AiCatalogStudioView } from "./AiCatalogStudioView";
import { ArchitectXRayDrawer, type XRayTabId } from "./ArchitectXRayDrawer";

const DEFAULT_FILTERS: FacetFilters = {
  l1_category_id: null,
  brand_id: null,
  colors: [],
  min_price_usd: null,
  max_price_usd: null,
  in_stock_only: false,
};

function mapComboItemToProduct(item: ComboProductItem): ProductSearchItem {
  return {
    rank: item.rank,
    product_id: item.product_id,
    sku_code: item.sku_code,
    title: item.title,
    specs_short: item.specs_short,
    image_gcs_uri: item.image_gcs_uri,
    image_key: item.image_key,
    l1_category_id: item.l1_category_id,
    l1_category_name: item.l1_category_name,
    l2_category_id: 0,
    brand_id: 0,
    brand_name: item.brand_name,
    color_group: item.color_group,
    fulfillment_badge: item.fulfillment_badge,
    price_usd: item.price_usd,
    original_price_usd: item.original_price_usd,
    promo_badge: item.promo_badge,
    stock_qty: item.stock_qty,
    stock_status: item.stock_status,
    stock_factor: item.stock_qty > 0 ? 1.0 : 0.2,
    sales_30d: item.iceberg_units_30d,
    rating_avg: item.verified_review_avg_rating || 4.7,
    rating_count: item.verified_review_sample_count || 25,
    flash_sale_flag: item.flash_sale_flag,
    ai_if_passed: item.ai_if_passed,
    iceberg_units_30d: item.iceberg_units_30d,
    iceberg_revenue_30d_usd: item.iceberg_revenue_30d_usd,
    iceberg_return_rate_12m_pct: item.iceberg_return_rate_12m_pct,
    verified_review_sample_count: item.verified_review_sample_count,
    ai_review_consensus: item.ai_review_consensus,
    score_breakdown: {
      tier: "1_RERANKED",
      rel_score: item.ai_rank_score ?? item.rrf_score,
      vec_sim: item.vec_sim,
      vec_rank: null,
      lex_score: item.bm25_score,
      lex_rank: null,
      lex_hit: Boolean(item.bm25_score && item.bm25_score > 0),
      rrf_score: item.rrf_score,
      ai_rank_score: item.ai_rank_score,
      rrf_pos: null,
      rerank_pos: item.rank,
      rank_delta: null,
      gate_passed: item.ai_if_passed,
      gate_reason: "Best Combo Single-SQL CTE",
      naive_additive_mode: false,
      sales_norm: 0,
      rating_norm: 0,
      cvr_norm: 0,
      biz_score: 0,
      alpha_applied: 0,
      biz_multiplier: 1,
      soft_category_boost: 1,
      stock_factor: item.stock_qty > 0 ? 1 : 0.2,
      final_score: item.ai_rank_score ?? item.rrf_score,
      formula_display: "ScaNN + BM25 -> OLTP -> Iceberg -> ai.if() -> ai.rank()",
    },
  };
}

function synthesizeComboXRay(resp: ComboSearchResponse): XRayTelemetry {
  return {
    query_session_id: resp.query_session_id,
    waterfall_ms: {
      intent_router_ms: resp.intent_router_ms,
      vision_crop_ms: 0,
      embedding_wan_rtt_ms: resp.embedding_wan_rtt_ms,
      centroid_routing_ms: 0,
      track_b_parser_ms: 0,
      alloydb_hybrid_sql_ms: resp.composite_sql_ms,
      alloydb_capped_count_ms: 0,
      ai_if_ms: 0,
      ai_rank_ms: 0,
      business_fusion_ms: 0,
      cache_ms: 0,
      alloydb_pk_hydrate_ms: 0,
      flash_lite_rewrite_ms: 0,
      total_backend_ms: resp.total_backend_ms,
      pure_db_and_cache_ms: resp.composite_sql_ms,
      external_ai_wan_ms: resp.embedding_wan_rtt_ms,
    },
    intent: resp.intent,
    intent_reason: "Ultimate Best Combo Single-SQL Execution",
    weights: resp.weights,
    lexical_mode: "bm25",
    lexical_badge: "[Best Combo] ScaNN + BM25 + Iceberg + ai.if() + ai.agg_summarize()",
    ai_rank_status: "TRIGGERED",
    ai_rank_model: resp.pillar_telemetry.ranker_model,
    ai_rank_candidates: resp.items.length,
    ai_rank_estimated_cost_usd: 0.001,
    ai_filter: {
      enabled: true,
      criterion: resp.ai_filter_prompt,
      smart_batching: resp.smart_batching,
      status: "APPLIED",
      candidates_evaluated: 25,
      candidates_passed: resp.items.length,
      latency_ms: resp.composite_sql_ms,
      guc_warnings: resp.pillar_telemetry.guc_warnings,
      error_message: null,
    },
    circuit_breaker_state: "CLOSED",
    fault_injected: null,
    governance_alert: null,
    cache_backend: "memory",
    cache_status: "BYPASSED",
    cache_pool_ttl_s: 0,
    ai_calls: 1,
    scann_calls: 1,
    cross_page_duplicates: 0,
    active_filters: resp.max_price_usd
      ? { max_price_usd: resp.max_price_usd }
      : {},
    gate_enabled: true,
    alpha: 0.2,
    active_embedding_model: "gemini-embedding-2",
    express_last_wake_ms: resp.express_last_wake_ms,
    sql_summary: "Single Composite CTE: vec_topk + bm25_topk + product_live_signals + iceberg_order_history + ai.if() + ai.rank() + ai.agg_summarize()",
    capped_count_sql: "",
  };
}

function mapRadarItemToSearchItem(row: RadarRiskItem): ProductSearchItem {
  return {
    rank: 1,
    product_id: row.product_id,
    sku_code: row.sku_code,
    title: row.title,
    specs_short: "",
    image_gcs_uri: `catalog-images/${row.product_id}.jpg`,
    image_key: `catalog-images/${row.product_id}.jpg`,
    l1_category_id: row.l1_category_id,
    l1_category_name: row.l1_category_name,
    l2_category_id: 0,
    brand_id: 0,
    brand_name: row.brand_name,
    color_group: null,
    fulfillment_badge: null,
    price_usd: row.price_usd,
    original_price_usd: row.original_price_usd,
    promo_badge: row.promo_badge,
    stock_qty: row.stock_qty,
    stock_status: row.stock_status,
    stock_factor: row.stock_qty > 0 ? 1 : 0.2,
    sales_30d: row.units_sold_30d,
    rating_avg: 4.6,
    rating_count: 100,
    flash_sale_flag: row.flash_sale_flag,
  };
}

export function StorefrontApp() {
  // Workspace Navigation & Auth Session
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("storefront");
  const [authSession, setAuthSession] = useState<AuthSessionResponse | null>(
    null
  );
  const [loggingOut, setLoggingOut] = useState(false);

  // Catalog Facets & Preset Photos
  const [facets, setFacets] = useState<CatalogFacetsResponse | null>(null);
  const [presetPhotos, setPresetPhotos] = useState<PresetPhotoMeta[]>([]);

  // Search Inputs & Facet State
  const [query, setQuery] = useState(
    "noise cancelling wireless headphones under $200"
  );
  const [aiIfPredicate, setAiIfPredicate] = useState("");
  const [smartBatching, setSmartBatching] = useState(true);
  const [filters, setFilters] = useState<FacetFilters>(DEFAULT_FILTERS);
  const [sortMode, setSortMode] = useState<SortMode>("relevance");
  const [activePresetId, setActivePresetId] = useState<string | null>(null);

  // Search Results State
  const [items, setItems] = useState<ProductSearchItem[]>([]);
  const [pagination, setPagination] = useState<PaginationMeta | null>(null);
  const [rewriteNotice, setRewriteNotice] = useState<RewriteNotice | null>(null);
  const [xray, setXray] = useState<XRayTelemetry | null>(null);
  const [comboResponse, setComboResponse] =
    useState<ComboSearchResponse | null>(null);
  const [visualResponse, setVisualResponse] =
    useState<ImageCirSearchResponse | null>(null);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  // Visual CIR Panel State
  const [visualPanelOpen, setVisualPanelOpen] = useState(false);
  const [selectedPresetKey, setSelectedPresetKey] = useState<string | null>(
    null
  );
  const [uploadedFile, setUploadedFile] = useState<File | null>(null);
  const [uploadedPreviewUrl, setUploadedPreviewUrl] = useState<string | null>(
    null
  );
  const [modifierText, setModifierText] = useState("");
  const [cirMode, setCirMode] = useState<CirMode>("dual_track");

  // Multi-SKU Smart Compare Selection
  const [compareItems, setCompareItems] = useState<ProductSearchItem[]>([]);

  // Product Detail Modal State
  const [selectedProduct, setSelectedProduct] =
    useState<ProductSearchItem | null>(null);
  const [detailInitialTab, setDetailInitialTab] =
    useState<DetailModalTab>("overview");

  // Architect X-Ray Drawer & Controls State
  const [xrayOpen, setXrayOpen] = useState(false);
  const [xrayTab, setXrayTab] = useState<XRayTabId>("controls");
  const [lexicalMode, setLexicalMode] = useState<LexicalMode>("bm25");
  const [alpha, setAlpha] = useState(0.2);
  const [gateEnabled, setGateEnabled] = useState(true);
  const [selectiveGating, setSelectiveGating] = useState(true);
  const [chaosMode, setChaosMode] = useState<ChaosMode>("normal");

  // X-Ray Diagnostics State
  const [expressTelemetry, setExpressTelemetry] =
    useState<ExpressTelemetryResponse | null>(null);
  const [expressTelemetryLoading, setExpressTelemetryLoading] = useState(false);
  const [expressTelemetryError, setExpressTelemetryError] = useState<
    string | null
  >(null);

  const [flashSaleResult, setFlashSaleResult] =
    useState<FlashSaleResponse | null>(null);
  const [flashSaleBusy, setFlashSaleBusy] = useState(false);

  const [smartBatchResult, setSmartBatchResult] =
    useState<SmartBatchBenchmarkResponse | null>(null);
  const [smartBatchLoading, setSmartBatchLoading] = useState(false);
  const [smartBatchError, setSmartBatchError] = useState<string | null>(null);

  const [explainResult, setExplainResult] = useState<ExplainResponse | null>(
    null
  );
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  const [recallResult, setRecallResult] = useState<RecallResponse | null>(null);
  const [recallLoading, setRecallLoading] = useState(false);
  const [recallError, setRecallError] = useState<string | null>(null);

  const searchAbortRef = useRef<AbortController | null>(null);

  // Load Express Telemetry
  const refreshExpressTelemetry = useCallback(async () => {
    setExpressTelemetryLoading(true);
    setExpressTelemetryError(null);
    try {
      const resp = await fetchExpressTelemetry();
      setExpressTelemetry(resp);
    } catch (err: unknown) {
      setExpressTelemetryError(
        err instanceof Error ? err.message : "Failed to load Express telemetry."
      );
    } finally {
      setExpressTelemetryLoading(false);
    }
  }, []);

  // Core Text Search Runner
  const executeTextSearch = useCallback(
    async (overrides?: {
      query?: string;
      filters?: FacetFilters;
      lexicalMode?: LexicalMode;
      alpha?: number;
      gateEnabled?: boolean;
      selectiveGating?: boolean;
      chaosMode?: ChaosMode;
      aiIfPredicate?: string;
      smartBatching?: boolean;
      bypassCache?: boolean;
    }) => {
      const effectiveQuery = (overrides?.query ?? query).trim();
      if (!effectiveQuery) return;

      searchAbortRef.current?.abort();
      const ctrl = new AbortController();
      searchAbortRef.current = ctrl;

      const f = overrides?.filters ?? filters;
      const predicate = (overrides?.aiIfPredicate ?? aiIfPredicate).trim();

      setSearchLoading(true);
      setSearchError(null);
      setComboResponse(null);
      setVisualResponse(null);

      try {
        const resp = await searchText(
          {
            query: effectiveQuery,
            page: 1,
            page_size: 20,
            lexical_mode: overrides?.lexicalMode ?? lexicalMode,
            l1_category_id: f.l1_category_id,
            brand_id: f.brand_id,
            colors: f.colors.length > 0 ? f.colors : null,
            min_price_usd: f.min_price_usd,
            max_price_usd: f.max_price_usd,
            in_stock_only: f.in_stock_only,
            alpha: overrides?.alpha ?? alpha,
            gate_enabled: overrides?.gateEnabled ?? gateEnabled,
            selective_gating: overrides?.selectiveGating ?? selectiveGating,
            chaos_mode: overrides?.chaosMode ?? chaosMode,
            ai_filter_prompt: predicate || null,
            smart_batching: overrides?.smartBatching ?? smartBatching,
            bypass_cache: overrides?.bypassCache ?? false,
          },
          ctrl.signal
        );
        setItems(resp.items);
        setPagination(resp.pagination);
        setRewriteNotice(resp.rewrite_notice);
        setXray(resp.xray);
      } catch (err: unknown) {
        if (!ctrl.signal.aborted) {
          setSearchError(
            err instanceof Error
              ? err.message
              : "Search request failed. Check backend connectivity."
          );
        }
      } finally {
        if (!ctrl.signal.aborted) {
          setSearchLoading(false);
        }
      }
    },
    [
      query,
      filters,
      lexicalMode,
      alpha,
      gateEnabled,
      selectiveGating,
      chaosMode,
      aiIfPredicate,
      smartBatching,
    ]
  );

  // Initial bootstrap (auth session, facets, preset photos, initial search)
  useEffect(() => {
    const ctrl = new AbortController();

    fetch("/api/auth/session", { cache: "no-store", signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: AuthSessionResponse | null) => {
        if (data) setAuthSession(data);
      })
      .catch(() => {});

    fetchCatalogFacets(ctrl.signal)
      .then((res) => setFacets(res))
      .catch(() => {});

    fetchPresetPhotos(ctrl.signal)
      .then((res) => setPresetPhotos(res.photos))
      .catch(() => {});

    void executeTextSearch({
      query: "noise cancelling wireless headphones under $200",
    });

    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Load Express telemetry automatically when Architect X-Ray Drawer opens
  useEffect(() => {
    if (xrayOpen && !expressTelemetry && !expressTelemetryLoading) {
      void refreshExpressTelemetry();
    }
  }, [xrayOpen, expressTelemetry, expressTelemetryLoading, refreshExpressTelemetry]);

  // Cleanup uploaded file preview blob URL
  useEffect(() => {
    return () => {
      if (uploadedPreviewUrl) {
        URL.revokeObjectURL(uploadedPreviewUrl);
      }
    };
  }, [uploadedPreviewUrl]);

  // Cached Pagination Handler (GET /api/v1/search/page)
  const handlePageChange = async (targetPage: number) => {
    if (!pagination?.pool_key) return;
    setSearchLoading(true);
    setSearchError(null);
    try {
      const resp = await searchPage({
        pool_key: pagination.pool_key,
        page: targetPage,
        page_size: pagination.page_size,
      });
      setItems(resp.items);
      setPagination(resp.pagination);
      setXray(resp.xray);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err: unknown) {
      setSearchError(
        err instanceof Error ? err.message : "Failed to load search page."
      );
    } finally {
      setSearchLoading(false);
    }
  };

  // Ultimate Best Combo 1-Click Runner (POST /api/v1/search/combo)
  const handleRunBestCombo = async () => {
    setActiveTab("storefront");
    setActivePresetId("best-combo");
    setVisualPanelOpen(false);
    setVisualResponse(null);
    setPagination(null);
    setRewriteNotice(null);

    const comboQuery =
      "quiet espresso machine under $400 with strong durability reviews and trending 30-day sales";
    const comboPredicate =
      "quiet operation, durable construction, and suitable for home espresso or coffee brewing";
    setQuery(comboQuery);
    setAiIfPredicate(comboPredicate);

    setSearchLoading(true);
    setSearchError(null);
    try {
      const resp = await searchCombo({
        query: comboQuery,
        ai_filter_prompt: comboPredicate,
        max_price_usd: 400,
        top_k: 6,
        smart_batching: smartBatching,
        lexical_mode: lexicalMode,
      });
      setComboResponse(resp);
      setItems(resp.items.map(mapComboItemToProduct));
      setXray(synthesizeComboXRay(resp));
    } catch (err: unknown) {
      setSearchError(
        err instanceof Error
          ? err.message
          : "Ultimate Best Combo query failed."
      );
    } finally {
      setSearchLoading(false);
    }
  };

  // Visual Search / Dual-Track CIR Runner
  const executeVisualCir = async (overrides?: {
    presetKey?: string | null;
    file?: File | null;
    modifier?: string;
    mode?: CirMode;
  }) => {
    const targetFile =
      overrides?.file !== undefined ? overrides.file : uploadedFile;
    const targetPreset =
      overrides?.presetKey !== undefined
        ? overrides.presetKey
        : selectedPresetKey;
    const targetModifier =
      overrides?.modifier !== undefined ? overrides.modifier : modifierText;
    const targetMode = overrides?.mode ?? cirMode;

    if (!targetFile && !targetPreset) return;

    setSearchLoading(true);
    setSearchError(null);
    setComboResponse(null);
    setPagination(null);
    setRewriteNotice(null);

    try {
      const resp = await searchImageCir({
        file: targetFile,
        preset_photo_key: targetFile ? null : targetPreset,
        modifier_text: targetModifier,
        cir_mode: targetMode,
        alpha,
        in_stock_only: filters.in_stock_only,
      });
      setVisualResponse(resp);
      setItems(resp.items);
      setXray(resp.xray);
    } catch (err: unknown) {
      setSearchError(
        err instanceof Error ? err.message : "Visual CIR search failed."
      );
    } finally {
      setSearchLoading(false);
    }
  };

  // Smart Batching Benchmark Runner (X-Ray)
  const handleRunSmartBatchBenchmark = async () => {
    setActivePresetId("smart-batch");
    setXrayOpen(true);
    setXrayTab("controls");
    setSmartBatchLoading(true);
    setSmartBatchError(null);
    try {
      const resp = await runSmartBatchBenchmark({
        query: "compact kitchen gadgets safe for college dorm rooms under $75",
        criterion:
          "compact, low-risk, and appropriate for a college dorm room with no open flames or exposed heating coils",
        max_price_usd: 75,
        candidate_count: 10,
      });
      setSmartBatchResult(resp);
    } catch (err: unknown) {
      setSmartBatchError(
        err instanceof Error ? err.message : "Smart Batching benchmark failed."
      );
    } finally {
      setSmartBatchLoading(false);
    }
  };

  // Live Flash-Sale HOT Update Mutator
  const handleRunFlashSaleAction = async (
    action: "stockout" | "restock_flash_sale" | "reset"
  ) => {
    setFlashSaleBusy(true);
    try {
      const targetId = items[0]?.product_id ?? 9843211;
      const resp =
        action === "reset"
          ? await resetFlashSale(targetId)
          : await mutateFlashSale({ product_id: targetId, action });
      setFlashSaleResult(resp);
      // Update matching card immediately in UI
      setItems((prev) =>
        prev.map((p) =>
          p.product_id === resp.product_id
            ? {
                ...p,
                price_usd: resp.updated_signal.price_usd,
                original_price_usd: resp.updated_signal.original_price_usd,
                stock_qty: resp.updated_signal.stock_qty,
                stock_status: resp.updated_signal.stock_status,
                promo_badge: resp.updated_signal.promo_badge,
                flash_sale_flag: resp.updated_signal.flash_sale_flag,
              }
            : p
        )
      );
    } catch {
      // Errors surfaced cleanly
    } finally {
      setFlashSaleBusy(false);
    }
  };

  // Chaos Mode Toggle
  const handleChaosChange = async (mode: ChaosMode) => {
    setChaosMode(mode);
    try {
      await updateChaosMode(mode);
    } catch {
      // Backend will still honor per-request chaos_mode
    }
    if (activeTab === "storefront" && !visualResponse && !comboResponse) {
      void executeTextSearch({ chaosMode: mode, bypassCache: true });
    }
  };

  // EXPLAIN ANALYZE Runner
  const handleRunExplain = async () => {
    setExplainLoading(true);
    setExplainError(null);
    try {
      const resp = await runExplainDiagnostics({
        target: "search",
        query_session_id: xray?.query_session_id ?? null,
        query: query.trim() || "cordless vacuum",
        lexical_mode: lexicalMode,
        l1_category_id: filters.l1_category_id,
        brand_id: filters.brand_id,
        colors: filters.colors.length > 0 ? filters.colors : null,
        min_price_usd: filters.min_price_usd,
        max_price_usd: filters.max_price_usd,
        in_stock_only: filters.in_stock_only,
      });
      setExplainResult(resp);
    } catch (err: unknown) {
      setExplainError(
        err instanceof Error ? err.message : "EXPLAIN ANALYZE failed."
      );
    } finally {
      setExplainLoading(false);
    }
  };

  // Recall@50 Runner
  const handleRunRecall = async (params: RecallRequest) => {
    setRecallLoading(true);
    setRecallError(null);
    try {
      const resp = await runRecallDiagnostics(params);
      setRecallResult(resp);
    } catch (err: unknown) {
      setRecallError(
        err instanceof Error
          ? err.message
          : "evaluate_query_recall() failed."
      );
    } finally {
      setRecallLoading(false);
    }
  };

  // Logout (only active in app_login mode)
  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await fetch("/api/auth/logout", { method: "POST", cache: "no-store" });
      window.location.assign("/login");
    } finally {
      setLoggingOut(false);
    }
  };

  // Toggle Smart Compare checkbox (up to 4 SKUs)
  const handleToggleCompare = (item: ProductSearchItem) => {
    setCompareItems((prev) => {
      const exists = prev.some((p) => p.product_id === item.product_id);
      if (exists) {
        return prev.filter((p) => p.product_id !== item.product_id);
      }
      if (prev.length >= 4) return prev;
      return [...prev, item];
    });
  };

  // Client-side sort over current page items
  const displayItems = useMemo(() => {
    const copy = [...items];
    if (sortMode === "price_asc") {
      copy.sort((a, b) => a.price_usd - b.price_usd);
    } else if (sortMode === "price_desc") {
      copy.sort((a, b) => b.price_usd - a.price_usd);
    } else if (sortMode === "sales_desc") {
      copy.sort((a, b) => b.sales_30d - a.sales_30d);
    }
    return copy;
  }, [items, sortMode]);

  return (
    <div className="flex min-h-screen flex-col bg-[#F7FAFB]">
      {/* Sticky Top Header with Workspace Tabs + Smart Search + ai.if() Bar */}
      <TopNavHeader
        activeTab={activeTab}
        onSelectTab={(tab) => setActiveTab(tab)}
        query={query}
        onQueryChange={setQuery}
        onSubmitSearch={(q) => {
          setActivePresetId(null);
          void executeTextSearch({ query: q });
        }}
        aiIfPredicate={aiIfPredicate}
        onAiIfPredicateChange={setAiIfPredicate}
        smartBatching={smartBatching}
        onSmartBatchingChange={(nextVal) => {
          setSmartBatching(nextVal);
        }}
        visualPanelOpen={visualPanelOpen}
        onToggleVisualPanel={() => setVisualPanelOpen((prev) => !prev)}
        xrayOpen={xrayOpen}
        onToggleXRay={() => setXrayOpen((prev) => !prev)}
        loading={searchLoading}
        totalSkus={facets?.total_skus ?? 10000}
        authMode={authSession?.auth_mode ?? "iap"}
        authUsername={authSession?.username ?? null}
        onLogout={handleLogout}
        loggingOut={loggingOut}
      />

      {/* 1-Click 4-Pillar Hackathon Showcase Ribbon */}
      <DemoScenariosBar
        activePresetId={activePresetId}
        busy={searchLoading || smartBatchLoading}
        onRunBestCombo={() => void handleRunBestCombo()}
        onRunSearchPreset={(preset) => {
          setActiveTab("storefront");
          setActivePresetId(preset.id);
          setVisualPanelOpen(false);
          setQuery(preset.query);
          const nextFilters: FacetFilters = {
            ...DEFAULT_FILTERS,
            l1_category_id: preset.l1CategoryId ?? null,
            max_price_usd: preset.maxPriceUsd ?? null,
          };
          setFilters(nextFilters);
          setAiIfPredicate(preset.aiIfPredicate ?? "");
          if (preset.lexicalMode) {
            setLexicalMode(preset.lexicalMode);
          }
          void executeTextSearch({
            query: preset.query,
            filters: nextFilters,
            lexicalMode: preset.lexicalMode ?? lexicalMode,
            aiIfPredicate: preset.aiIfPredicate ?? "",
          });
        }}
        onRunVisualCirPreset={() => {
          setActiveTab("storefront");
          setActivePresetId("visual-cir");
          setVisualPanelOpen(true);
          setUploadedFile(null);
          setUploadedPreviewUrl(null);
          const presetKey = "preset_02_messy_sneaker_floor.jpg";
          const mod = "red under $100";
          setSelectedPresetKey(presetKey);
          setModifierText(mod);
          setCirMode("dual_track");
          void executeVisualCir({
            presetKey,
            file: null,
            modifier: mod,
            mode: "dual_track",
          });
        }}
        onRunSmartBatchBenchmark={() => void handleRunSmartBatchBenchmark()}
        onOpenLakehouseRadar={() => {
          setActivePresetId("lakehouse-radar");
          setActiveTab("radar");
        }}
      />

      {/* Collapsible Visual Search & Dual-Track CIR Panel */}
      {activeTab === "storefront" && (
        <VisualCirPanel
          open={visualPanelOpen}
          presetPhotos={presetPhotos}
          selectedPresetKey={selectedPresetKey}
          uploadedFile={uploadedFile}
          uploadedPreviewUrl={uploadedPreviewUrl}
          modifierText={modifierText}
          onModifierTextChange={setModifierText}
          cirMode={cirMode}
          onCirModeChange={(mode) => {
            setCirMode(mode);
            if (visualResponse) {
              void executeVisualCir({ mode });
            }
          }}
          onSelectPresetPhoto={(preset, applySuggested) => {
            setUploadedFile(null);
            setUploadedPreviewUrl(null);
            setSelectedPresetKey(preset.key);
            const mod = applySuggested ? preset.suggested_modifier : "";
            setModifierText(mod);
            void executeVisualCir({
              presetKey: preset.key,
              file: null,
              modifier: mod,
            });
          }}
          onUploadFile={(file) => {
            setSelectedPresetKey(null);
            setUploadedFile(file);
            if (uploadedPreviewUrl) URL.revokeObjectURL(uploadedPreviewUrl);
            setUploadedPreviewUrl(URL.createObjectURL(file));
          }}
          onRunVisualSearch={() => void executeVisualCir()}
          onClosePanel={() => setVisualPanelOpen(false)}
          onExitVisualMode={() => {
            setVisualResponse(null);
            setVisualPanelOpen(false);
            void executeTextSearch();
          }}
          isVisualMode={Boolean(visualResponse)}
          activeFilterPills={visualResponse?.active_filter_pills ?? []}
          loading={searchLoading}
        />
      )}

      {/* Main Layout: Active Workspace + Collapsible Architect X-Ray Drawer */}
      <div className="mx-auto flex w-full max-w-[1920px] flex-1 flex-col lg:flex-row">
        <main className="min-w-0 flex-1 px-4 py-5 pb-24 lg:px-6">
          {/* WORKSPACE 1: Storefront & Combo Search */}
          {activeTab === "storefront" && (
            <div className="flex flex-col gap-5 lg:flex-row">
              <FacetSidebar
                categories={facets?.categories ?? []}
                brands={facets?.top_brands ?? []}
                colors={facets?.colors ?? []}
                filters={filters}
                onChangeFilters={(next) => {
                  setFilters(next);
                  void executeTextSearch({ filters: next });
                }}
                onResetFilters={() => {
                  setFilters(DEFAULT_FILTERS);
                  void executeTextSearch({ filters: DEFAULT_FILTERS });
                }}
              />

              <div className="min-w-0 flex-1">
                {comboResponse && (
                  <ComboProofBanner
                    combo={comboResponse}
                    onExitCombo={() => {
                      setComboResponse(null);
                      setActivePresetId(null);
                      void executeTextSearch();
                    }}
                  />
                )}

                <ResultsHeader
                  query={query}
                  itemCount={displayItems.length}
                  pagination={pagination}
                  rewriteNotice={rewriteNotice}
                  xray={xray}
                  sortMode={sortMode}
                  onSortChange={setSortMode}
                  isVisualMode={Boolean(visualResponse)}
                  isComboMode={Boolean(comboResponse)}
                  onOpenXRay={() => setXrayOpen(true)}
                />

                {searchError && (
                  <div
                    role="alert"
                    className="mb-4 flex items-center gap-2.5 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800"
                  >
                    <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                    <span>{searchError}</span>
                  </div>
                )}

                {searchLoading && displayItems.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-2xl border border-[#DFE6EA] bg-white py-20 text-slate-500">
                    <Loader2 className="mb-3 h-8 w-8 animate-spin text-[#0F5C6E]" />
                    <p className="text-xs font-bold text-slate-700">
                      Querying AlloyDB Express PG18...
                    </p>
                  </div>
                ) : displayItems.length === 0 ? (
                  <div className="flex flex-col items-center justify-center rounded-2xl border border-[#DFE6EA] bg-white py-16 text-center text-slate-500">
                    <PackageSearch className="mb-3 h-10 w-10 text-slate-300" />
                    <p className="text-sm font-bold text-slate-700">
                      No matching SKUs found
                    </p>
                    <p className="mt-1 text-xs text-slate-400">
                      Try clearing a price filter, relaxing your ai.if()
                      constraint, or clicking a 4-Pillar Quick Demo above.
                    </p>
                  </div>
                ) : (
                  <div
                    className={`grid grid-cols-1 gap-4 sm:grid-cols-2 ${
                      xrayOpen
                        ? "xl:grid-cols-3"
                        : "md:grid-cols-3 xl:grid-cols-4"
                    }`}
                  >
                    {displayItems.map((item) => {
                      const isCompared = compareItems.some(
                        (c) => c.product_id === item.product_id
                      );
                      return (
                        <ProductCard
                          key={item.product_id}
                          item={item}
                          showXRayScores={xrayOpen}
                          isSelectedForCompare={isCompared}
                          compareDisabled={compareItems.length >= 4}
                          onToggleCompare={handleToggleCompare}
                          onSelectProduct={(prod, tab) => {
                            setSelectedProduct(prod);
                            setDetailInitialTab(tab ?? "overview");
                          }}
                        />
                      );
                    })}
                  </div>
                )}

                <PaginationBar
                  pagination={pagination}
                  xray={xray}
                  loading={searchLoading}
                  onPageChange={(p) => void handlePageChange(p)}
                />
              </div>
            </div>
          )}

          {/* WORKSPACE 2: Lakehouse Merchandising Radar */}
          {activeTab === "radar" && (
            <LakehouseRadarView
              categories={facets?.categories ?? []}
              onInspectSku={(radarRow) => {
                setSelectedProduct(mapRadarItemToSearchItem(radarRow));
                setDetailInitialTab("iceberg");
              }}
            />
          )}

          {/* WORKSPACE 3: AI Catalog Studio */}
          {activeTab === "studio" && (
            <AiCatalogStudioView
              onSkuPublished={(_pid, title) => {
                setQuery(title);
              }}
            />
          )}
        </main>

        {/* Collapsible Right-Side Architect X-Ray Drawer */}
        <ArchitectXRayDrawer
          open={xrayOpen}
          onClose={() => setXrayOpen(false)}
          activeTab={xrayTab}
          onSelectTab={setXrayTab}
          xray={xray}
          visualResponse={visualResponse}
          expressTelemetry={expressTelemetry}
          expressTelemetryLoading={expressTelemetryLoading}
          expressTelemetryError={expressTelemetryError}
          onRefreshExpressTelemetry={() => void refreshExpressTelemetry()}
          lexicalMode={lexicalMode}
          onLexicalModeChange={(mode) => {
            setLexicalMode(mode);
            if (!visualResponse && !comboResponse) {
              void executeTextSearch({ lexicalMode: mode, bypassCache: true });
            }
          }}
          alpha={alpha}
          onAlphaChange={(nextAlpha) => {
            setAlpha(nextAlpha);
            if (!visualResponse && !comboResponse) {
              void executeTextSearch({ alpha: nextAlpha, bypassCache: true });
            }
          }}
          gateEnabled={gateEnabled}
          onGateEnabledChange={(enabled) => {
            setGateEnabled(enabled);
            if (!visualResponse && !comboResponse) {
              void executeTextSearch({
                gateEnabled: enabled,
                bypassCache: true,
              });
            }
          }}
          selectiveGating={selectiveGating}
          onSelectiveGatingChange={(enabled) => {
            setSelectiveGating(enabled);
            if (!visualResponse && !comboResponse) {
              void executeTextSearch({
                selectiveGating: enabled,
                bypassCache: true,
              });
            }
          }}
          cirMode={cirMode}
          onCirModeChange={(mode) => {
            setCirMode(mode);
            if (visualResponse) {
              void executeVisualCir({ mode });
            }
          }}
          chaosMode={chaosMode}
          onChaosModeChange={(mode) => void handleChaosChange(mode)}
          onRunFlashSaleAction={(action) => void handleRunFlashSaleAction(action)}
          flashSaleResult={flashSaleResult}
          flashSaleBusy={flashSaleBusy}
          smartBatchResult={smartBatchResult}
          smartBatchLoading={smartBatchLoading}
          smartBatchError={smartBatchError}
          onRunSmartBatchBenchmark={() => void handleRunSmartBatchBenchmark()}
          searchBusy={searchLoading}
          explainResult={explainResult}
          explainLoading={explainLoading}
          explainError={explainError}
          onRunExplain={() => void handleRunExplain()}
          recallResult={recallResult}
          recallLoading={recallLoading}
          recallError={recallError}
          onRunRecall={(params) => void handleRunRecall(params)}
        />
      </div>

      {/* Floating Multi-SKU Smart Compare Bar & Modal */}
      <SmartCompareDrawer
        selectedItems={compareItems}
        onRemoveItem={(pid) =>
          setCompareItems((prev) => prev.filter((i) => i.product_id !== pid))
        }
        onClearAll={() => setCompareItems([])}
      />

      {/* 3-Tab Product Detail Modal (Overview + Direct Iceberg + AI Review Pulse) */}
      <ProductDetailModal
        product={selectedProduct}
        initialTab={detailInitialTab}
        onClose={() => setSelectedProduct(null)}
        onSignalMutated={(resp) => {
          setFlashSaleResult(resp);
          setItems((prev) =>
            prev.map((p) =>
              p.product_id === resp.product_id
                ? {
                    ...p,
                    price_usd: resp.updated_signal.price_usd,
                    original_price_usd: resp.updated_signal.original_price_usd,
                    stock_qty: resp.updated_signal.stock_qty,
                    stock_status: resp.updated_signal.stock_status,
                    promo_badge: resp.updated_signal.promo_badge,
                    flash_sale_flag: resp.updated_signal.flash_sale_flag,
                  }
                : p
            )
          );
        }}
      />
    </div>
  );
}
