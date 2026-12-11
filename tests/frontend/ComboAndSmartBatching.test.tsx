import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { TopNavHeader } from "@/components/TopNavHeader";
import { DemoScenariosBar } from "@/components/DemoScenariosBar";
import { ComboProofBanner } from "@/components/ComboProofBanner";
import type { ComboSearchResponse } from "@/lib/types";

const MOCK_COMBO_RESPONSE: ComboSearchResponse = {
  query:
    "quiet espresso machine under $400 with strong durability reviews and trending 30-day sales",
  ai_filter_prompt:
    "quiet operation, durable construction, and suitable for home espresso brewing",
  max_price_usd: 400,
  smart_batching: true,
  execution_mode: "SINGLE_COMPOSITE_SQL",
  degraded_stages: [],
  items: [
    {
      rank: 1,
      product_id: 10042,
      sku_code: "BREVILLE-BAMBINO-400",
      title: "Breville Bambino Compact Espresso Machine",
      brand_name: "Breville",
      specs_short: "3-sec ThermoJet, quiet 15-bar pump, stainless steel",
      image_gcs_uri: "gs://example-bucket/catalog-images/10042.jpg",
      image_key: "catalog-images/10042.jpg",
      l1_category_id: 40,
      l1_category_name: "Kitchen & Dining",
      color_group: "silver",
      fulfillment_badge: "Express 24h",
      price_usd: 299.95,
      original_price_usd: 349.95,
      stock_qty: 28,
      stock_status: "IN_STOCK",
      promo_badge: "Top Rated",
      flash_sale_flag: false,
      vec_sim: 0.89,
      bm25_score: 6.4,
      rrf_score: 0.016,
      ai_if_passed: true,
      ai_rank_score: 0.94,
      iceberg_units_30d: 94,
      iceberg_revenue_30d_usd: 28195.3,
      iceberg_return_rate_12m_pct: 2.1,
      verified_review_sample_count: 15,
      verified_review_avg_rating: 4.8,
      ai_review_consensus:
        "Quiet morning extraction, durable stainless housing, fast 3-second heat-up.",
    },
  ],
  pillar_telemetry: {
    ai_search_status: "OK",
    oltp_live_stock_status: "OK",
    direct_iceberg_status: "OK",
    ai_if_smart_batch_status: "OK",
    ai_rank_status: "OK",
    ai_agg_summarize_status: "OK",
    smart_batching_enabled: true,
    ai_functions_model_id: "gemini-2.5-flash",
    ranker_model: "semantic-ranker-fast-005",
    iceberg_local_disk_bytes: 0,
    guc_warnings: [],
  },
  query_session_id: "combo_sess_01",
  intent: "NATURAL_LANGUAGE",
  weights: { w_kw: 0.2, w_vec: 0.8 },
  intent_router_ms: 0.35,
  embedding_wan_rtt_ms: 58.2,
  composite_sql_ms: 485.0,
  total_backend_ms: 543.55,
  express_last_wake_ms: null,
  sql_executed: "WITH vec_topk AS (...), review_consensus AS (SELECT ai.agg_summarize(...) FROM iceberg_customer_reviews) SELECT * FROM top_winners;",
  explain_summary: null,
};

describe("NovaCart Header, 4-Pillar Showcase Bar & Combo Proof Banner", () => {
  it("renders English NovaCart header, AlloyDB Express badge, ai.if() bar & Smart Batching toggle", () => {
    const onSmartBatchToggle = vi.fn();
    const onSelectTab = vi.fn();

    render(
      <TopNavHeader
        activeTab="storefront"
        onSelectTab={onSelectTab}
        query="espresso"
        onQueryChange={vi.fn()}
        onSubmitSearch={vi.fn()}
        aiIfPredicate=""
        onAiIfPredicateChange={vi.fn()}
        smartBatching={true}
        onSmartBatchingChange={onSmartBatchToggle}
        visualPanelOpen={false}
        onToggleVisualPanel={vi.fn()}
        xrayOpen={false}
        onToggleXRay={vi.fn()}
        loading={false}
        totalSkus={10000}
      />
    );

    expect(screen.getByText("NovaCart")).toBeInTheDocument();
    expect(screen.getByTestId("express-header-badge")).toHaveTextContent(
      "AlloyDB Express · PG18 · 10,000 SKUs · $0/hr Idle"
    );

    // Smart Batching chip toggles ON -> OFF
    const batchBtn = screen.getByTestId("smart-batching-toggle-chip");
    expect(batchBtn).toHaveTextContent("Smart Batching: ON");
    fireEvent.click(batchBtn);
    expect(onSmartBatchToggle).toHaveBeenCalledWith(false);

    // Expanding ai.if() filter bar shows natural-language suggestions
    fireEvent.click(screen.getByTestId("toggle-ai-if-btn"));
    expect(screen.getByTestId("ai-semantic-filter-bar")).toBeInTheDocument();
    expect(screen.getByText("Quiet enough for a nursery")).toBeInTheDocument();
    expect(screen.getByText("TSA carry-on compliant")).toBeInTheDocument();

    // Workspace tabs work
    fireEvent.click(screen.getByText("Lakehouse Radar"));
    expect(onSelectTab).toHaveBeenCalledWith("radar");
  });

  it("triggers 1-click Hackathon Pillar demos cleanly from DemoScenariosBar", () => {
    const onBestCombo = vi.fn();
    const onSearchPreset = vi.fn();
    const onVisualCir = vi.fn();
    const onSmartBatch = vi.fn();
    const onRadar = vi.fn();

    render(
      <DemoScenariosBar
        activePresetId={null}
        busy={false}
        onRunBestCombo={onBestCombo}
        onRunSearchPreset={onSearchPreset}
        onRunVisualCirPreset={onVisualCir}
        onRunSmartBatchBenchmark={onSmartBatch}
        onOpenLakehouseRadar={onRadar}
      />
    );

    fireEvent.click(screen.getByTestId("preset-best-combo"));
    expect(onBestCombo).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId("preset-dyson-v15"));
    expect(onSearchPreset).toHaveBeenCalledWith(
      expect.objectContaining({ id: "dyson-v15", query: "Dyson V15" })
    );

    fireEvent.click(screen.getByTestId("preset-visual-cir"));
    expect(onVisualCir).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId("preset-smart-batch-benchmark"));
    expect(onSmartBatch).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId("preset-lakehouse-radar"));
    expect(onRadar).toHaveBeenCalledTimes(1);
  });

  it("renders ComboProofBanner with 4-pillar summary and expandable composite SQL", () => {
    render(
      <ComboProofBanner combo={MOCK_COMBO_RESPONSE} onExitCombo={vi.fn()} />
    );

    const banner = screen.getByTestId("combo-proof-banner");
    expect(banner).toHaveTextContent("Ultimate Best Combo · 1 SQL Roundtrip");
    expect(banner).toHaveTextContent("Smart Batching ON");
    expect(banner).toHaveTextContent("0 B Local Disk");
    expect(banner).toHaveTextContent("$400.00");

    fireEvent.click(screen.getByText("Inspect Composite SQL"));
    expect(banner).toHaveTextContent("ai.agg_summarize");
    expect(banner).toHaveTextContent("iceberg_customer_reviews");
  });
});
