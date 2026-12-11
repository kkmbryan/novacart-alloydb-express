import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ArchitectXRayDrawer } from "@/components/ArchitectXRayDrawer";
import type {
  ExpressTelemetryResponse,
  FlashSaleResponse,
  SmartBatchBenchmarkResponse,
  XRayTelemetry,
} from "@/lib/types";

const MOCK_EXPRESS_TELEMETRY: ExpressTelemetryResponse = {
  database_name: "novacart_search",
  db_size_bytes: 293_601_280,
  db_size_mb: 280.0,
  db_size_pretty: "280 MB",
  free_tier_limit_gb: 2.0,
  express_cap_gb: 20.0,
  pct_of_2gb_free_tier: 13.67,
  pct_of_20gb_express_cap: 1.37,
  storage_budget_status: "OPTIMAL (< 400 MB target)",
  table_storage: [
    {
      relation_name: "product_vectors",
      access_method: "heap",
      total_bytes: 170_000_000,
      total_mb: 162.1,
      total_pretty: "162 MB",
      heap_pretty: "95 MB",
      indexes_pretty: "67 MB",
      est_rows: 10000,
    },
    {
      relation_name: "iceberg_order_history",
      access_method: "iceberg",
      total_bytes: 0,
      total_mb: 0,
      total_pretty: "0 bytes",
      heap_pretty: "0 bytes",
      indexes_pretty: "0 bytes",
      est_rows: 250000,
    },
  ],
  columnar_engine_cap_mb: 400,
  columnar_memory_available: 360,
  columnar_relations: [
    {
      database_name: "novacart_search",
      schema_name: "public",
      relation_name: "iceberg_order_history",
      status: "Usable",
      total_block_count: 120,
      invalid_block_count: 0,
      invalid_percentage: 0,
    },
  ],
  active_flags: {
    "google_columnar_engine.enable_iceberg_reads": "on",
    "google_ml_integration.enable_ai_function_acceleration": "on",
  },
  vector_storage_audit: [
    {
      table_name: "product_vectors",
      column_name: "multimodal_embedding",
      attstorage: "e",
      storage_status: "PASS (STORAGE EXTERNAL)",
    },
  ],
  all_vectors_external: true,
  hot_update_audit: [],
  connections: { client_connections: 2, max_connections: 200 },
  express_lifecycle: { status: "RESUMED", last_wake_ms: 1380 },
  cache_backend: "memory",
  sql_latency_ms: 6.2,
};

const MOCK_XRAY: XRayTelemetry = {
  query_session_id: "sess_demo_001",
  waterfall_ms: {
    intent_router_ms: 0.42,
    vision_crop_ms: 0,
    embedding_wan_rtt_ms: 62.5,
    centroid_routing_ms: 0,
    track_b_parser_ms: 0,
    alloydb_hybrid_sql_ms: 21.4,
    alloydb_capped_count_ms: 4.1,
    ai_if_ms: 310.0,
    ai_rank_ms: 0,
    business_fusion_ms: 0.8,
    cache_ms: 0.9,
    alloydb_pk_hydrate_ms: 2.3,
    flash_lite_rewrite_ms: 0,
    total_backend_ms: 402.4,
    pure_db_and_cache_ms: 28.7,
    external_ai_wan_ms: 372.5,
  },
  intent: "EXACT_SKU_MODEL",
  intent_reason: "Exact model code matched",
  weights: { w_kw: 0.85, w_vec: 0.15 },
  lexical_mode: "bm25",
  lexical_badge: "[PG18] pg_textsearch BM25 ('english')",
  ai_rank_status: "SKIPPED_SELECTIVE_GATING",
  ai_rank_model: "semantic-ranker-fast-005",
  ai_rank_candidates: 0,
  ai_rank_estimated_cost_usd: 0,
  circuit_breaker_state: "CLOSED",
  fault_injected: null,
  governance_alert: null,
  cache_backend: "memory",
  cache_status: "L1_MISS_POPULATED",
  cache_pool_ttl_s: 240,
  ai_calls: 1,
  scann_calls: 1,
  cross_page_duplicates: 0,
  active_filters: {},
  gate_enabled: true,
  alpha: 0.2,
  active_embedding_model: "gemini-embedding-2",
  sql_summary: "ScaNN SQ8 + pg_textsearch BM25 RRF",
  capped_count_sql: "",
};

const MOCK_SMART_BATCH: SmartBatchBenchmarkResponse = {
  status: "OK",
  query: "compact kitchen gadgets safe for college dorm rooms under $75",
  criterion: "compact, low-risk, no open coils",
  ai_functions_model_id: "gemini-2.5-flash",
  candidate_count: 10,
  unbatched_ms: 4820,
  batched_ms: 820,
  speedup_ratio: 5.9,
  time_saved_ms: 4000,
  passed_count_unbatched: 6,
  passed_count_batched: 6,
  consistency_pct: 100,
  estimated_rpc_calls_unbatched: 10,
  estimated_rpc_calls_batched: 1,
  candidates: [],
  guc_warnings: [],
  error_detail: null,
  sql_executed: "SELECT ai.if(...) FROM candidate_rows",
};

const MOCK_FLASH_SALE: FlashSaleResponse = {
  status: "OK",
  action: "restock_flash_sale",
  product_id: 9843211,
  updates_executed: 1,
  update_latency_ms: 4.1,
  hot_update_verified: true,
  zero_vector_churn_verified: true,
  product_live_signals_stats: {
    table_name: "product_live_signals",
    before_tup_upd: 10,
    after_tup_upd: 11,
    delta_tup_upd: 1,
    before_hot_upd: 10,
    after_hot_upd: 11,
    delta_hot_upd: 1,
  },
  product_vectors_stats: {
    table_name: "product_vectors",
    before_tup_upd: 0,
    after_tup_upd: 0,
    delta_tup_upd: 0,
    before_hot_upd: 0,
    after_hot_upd: 0,
    delta_hot_upd: 0,
  },
  updated_signal: {
    product_id: 9843211,
    price_usd: 599.0,
    original_price_usd: 849.0,
    promo_badge: "Flash Deal",
    stock_qty: 20,
    stock_status: "IN_STOCK",
    stock_factor: 1.0,
    flash_sale_flag: true,
  },
  signals_epoch: 2,
};

describe("ArchitectXRayDrawer (AlloyDB Express Telemetry + Smart Batching + Controls)", () => {
  it("renders Express Live Telemetry Strip, Smart Batching speedup, HOT isolation & tab switcher", () => {
    const onSelectTab = vi.fn();
    const onRunSmartBatch = vi.fn();

    render(
      <ArchitectXRayDrawer
        open={true}
        onClose={vi.fn()}
        activeTab="controls"
        onSelectTab={onSelectTab}
        xray={MOCK_XRAY}
        visualResponse={null}
        expressTelemetry={MOCK_EXPRESS_TELEMETRY}
        expressTelemetryLoading={false}
        expressTelemetryError={null}
        onRefreshExpressTelemetry={vi.fn()}
        lexicalMode="bm25"
        onLexicalModeChange={vi.fn()}
        alpha={0.2}
        onAlphaChange={vi.fn()}
        gateEnabled={true}
        onGateEnabledChange={vi.fn()}
        selectiveGating={true}
        onSelectiveGatingChange={vi.fn()}
        cirMode="dual_track"
        onCirModeChange={vi.fn()}
        chaosMode="normal"
        onChaosModeChange={vi.fn()}
        onRunFlashSaleAction={vi.fn()}
        flashSaleResult={MOCK_FLASH_SALE}
        flashSaleBusy={false}
        smartBatchResult={MOCK_SMART_BATCH}
        smartBatchLoading={false}
        smartBatchError={null}
        onRunSmartBatchBenchmark={onRunSmartBatch}
        searchBusy={false}
        explainResult={null}
        explainLoading={false}
        explainError={null}
        onRunExplain={vi.fn()}
        recallResult={null}
        recallLoading={false}
        recallError={null}
        onRunRecall={vi.fn()}
      />
    );

    // Express Live Telemetry Strip checks
    const strip = screen.getByTestId("express-telemetry-strip");
    expect(strip).toHaveTextContent("RESUMED · $0/hr Idle (15m)");
    expect(strip).toHaveTextContent("280 MB");
    expect(strip).toHaveTextContent("13.7% of 2 GB Free");
    expect(strip).toHaveTextContent("400 MB Cap");
    expect(strip).toHaveTextContent("Iceberg Disk: 0 B");
    expect(strip).toHaveTextContent("STORAGE EXTERNAL");
    expect(strip).toHaveTextContent("1-Click Promote to AlloyDB Standard Edition");

    // Unified gemini-embedding-2 status card check (pure single-model multimodal)
    const unifiedCard = screen.getByTestId("unified-embedding-card");
    expect(unifiedCard).toHaveTextContent(
      "Unified gemini-embedding-2 (768-d Multimodal — Text, Visual & CIR in One Vector Space)"
    );
    expect(screen.queryByRole("button", { name: /regional/i })).not.toBeInTheDocument();
    expect(screen.getByText("[GA] tsvector + pg_trgm")).toBeInTheDocument();

    // Smart Batching Benchmark results check
    const bench = screen.getByTestId("smart-batch-benchmark-results");
    expect(bench).toHaveTextContent("5.9× Faster");
    expect(bench).toHaveTextContent("Saved 9");

    fireEvent.click(screen.getByTestId("xray-run-smart-batch-btn"));
    expect(onRunSmartBatch).toHaveBeenCalledTimes(1);

    // Flash-Sale HOT update zero vector churn check
    const hotCard = screen.getByTestId("xray-hot-update-card");
    expect(hotCard).toHaveTextContent("product_live_signals HOT Δ: +1");
    expect(hotCard).toHaveTextContent("product_vectors writes Δ: 0");

    // Tab navigation works
    fireEvent.click(screen.getByRole("tab", { name: /EXPLAIN/i }));
    expect(onSelectTab).toHaveBeenCalledWith("explain");
  });
});
