"use client";

import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Database,
  Flame,
  Layers,
  Loader2,
  MessageSquareQuote,
  Package,
  RefreshCw,
  Sparkles,
  Star,
  TrendingUp,
  X,
  Zap,
} from "lucide-react";
import type {
  FlashSaleResponse,
  ProductDetailResponse,
  ProductIcebergAnalyticsResponse,
  ProductReviewPulseResponse,
  ProductSearchItem,
} from "@/lib/types";
import {
  fetchProductDetail,
  fetchProductIcebergAnalytics,
  fetchProductReviewPulse,
  mutateFlashSale,
  resetFlashSale,
} from "@/lib/apiClient";
import {
  formatBytes,
  formatMs,
  formatPct,
  formatStockLabel,
  formatUsd,
  formatUsdCompact,
  toImageProxyUrl,
} from "@/lib/formatters";

export type DetailModalTab = "overview" | "iceberg" | "reviews";

export interface ProductDetailModalProps {
  product: ProductSearchItem | null;
  initialTab?: DetailModalTab;
  onClose: () => void;
  onSignalMutated?: (resp: FlashSaleResponse) => void;
}

export function ProductDetailModal({
  product,
  initialTab = "overview",
  onClose,
  onSignalMutated,
}: ProductDetailModalProps) {
  const [activeTab, setActiveTab] = useState<DetailModalTab>(initialTab);
  const [detail, setDetail] = useState<ProductDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [iceberg, setIceberg] =
    useState<ProductIcebergAnalyticsResponse | null>(null);
  const [icebergLoading, setIcebergLoading] = useState(false);
  const [icebergError, setIcebergError] = useState<string | null>(null);
  const [showIcebergPlan, setShowIcebergPlan] = useState(false);

  const [reviews, setReviews] = useState<ProductReviewPulseResponse | null>(
    null
  );
  const [reviewsLoading, setReviewsLoading] = useState(false);
  const [reviewsError, setReviewsError] = useState<string | null>(null);
  const [showReviewsSql, setShowReviewsSql] = useState(false);

  const [mutating, setMutating] = useState(false);
  const [hotResult, setHotResult] = useState<FlashSaleResponse | null>(null);

  useEffect(() => {
    setActiveTab(initialTab);
    setDetail(null);
    setIceberg(null);
    setReviews(null);
    setIcebergError(null);
    setReviewsError(null);
    setHotResult(null);
  }, [product?.product_id, initialTab]);

  useEffect(() => {
    if (!product) return;
    const ctrl = new AbortController();
    setDetailLoading(true);
    fetchProductDetail(product.product_id, ctrl.signal)
      .then((res) => setDetail(res))
      .catch(() => {
        // Fallback seamlessly to search card fields
      })
      .finally(() => setDetailLoading(false));
    return () => ctrl.abort();
  }, [product]);

  useEffect(() => {
    if (!product || activeTab !== "iceberg" || iceberg) return;
    const ctrl = new AbortController();
    setIcebergLoading(true);
    setIcebergError(null);
    fetchProductIcebergAnalytics(product.product_id, ctrl.signal)
      .then((res) => setIceberg(res))
      .catch((err: unknown) => {
        if (!ctrl.signal.aborted) {
          setIcebergError(
            err instanceof Error
              ? err.message
              : "Failed to load Direct Iceberg analytics."
          );
        }
      })
      .finally(() => setIcebergLoading(false));
    return () => ctrl.abort();
  }, [product, activeTab, iceberg]);

  useEffect(() => {
    if (!product || activeTab !== "reviews" || reviews) return;
    const ctrl = new AbortController();
    setReviewsLoading(true);
    setReviewsError(null);
    fetchProductReviewPulse(product.product_id, ctrl.signal)
      .then((res) => setReviews(res))
      .catch((err: unknown) => {
        if (!ctrl.signal.aborted) {
          setReviewsError(
            err instanceof Error
              ? err.message
              : "Failed to load Iceberg AI Review Pulse."
          );
        }
      })
      .finally(() => setReviewsLoading(false));
    return () => ctrl.abort();
  }, [product, activeTab, reviews]);

  if (!product) return null;

  const livePrice =
    hotResult?.updated_signal.price_usd ??
    detail?.price_usd ??
    product.price_usd;
  const liveOriginalPrice =
    hotResult?.updated_signal.original_price_usd ??
    detail?.original_price_usd ??
    product.original_price_usd;
  const liveStockQty =
    hotResult?.updated_signal.stock_qty ??
    detail?.stock_qty ??
    product.stock_qty;
  const liveStockStatus =
    hotResult?.updated_signal.stock_status ??
    detail?.stock_status ??
    product.stock_status;

  const handleHotAction = async (
    action: "stockout" | "restock_flash_sale" | "reset"
  ) => {
    setMutating(true);
    try {
      const resp =
        action === "reset"
          ? await resetFlashSale(product.product_id)
          : await mutateFlashSale({
              product_id: product.product_id,
              action,
            });
      setHotResult(resp);
      onSignalMutated?.(resp);
    } catch {
      // Handled gracefully
    } finally {
      setMutating(false);
    }
  };

  const maxMonthRevenue = Math.max(
    1,
    ...(iceberg?.monthly_trend.map((m) => m.gross_revenue_usd) ?? [1])
  );
  const totalRegionalRev = Math.max(
    1,
    (iceberg?.regional_breakdown ?? []).reduce(
      (acc, r) => acc + r.gross_revenue_usd,
      0
    )
  );

  return (
    <div
      data-testid="product-detail-modal"
      role="dialog"
      aria-modal="true"
      aria-label={product.title}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-3 backdrop-blur-sm sm:p-5"
    >
      <div className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-2xl">
        {/* Top Header */}
        <div className="flex items-start justify-between gap-3 bg-[#0B3F4A] px-5 py-4 text-white">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-nova-200">
              <span className="font-bold uppercase tracking-wide text-coral-300">
                {detail?.brand_name ?? product.brand_name}
              </span>
              <span>·</span>
              <span className="font-mono">{product.sku_code}</span>
              <span>·</span>
              <span>{detail?.l1_category_name ?? product.l1_category_name}</span>
            </div>
            <h2 className="mt-0.5 text-base font-extrabold leading-snug text-white">
              {detail?.title ?? product.title}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close product modal"
            className="shrink-0 rounded-lg p-1.5 text-nova-200 hover:bg-white/10 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* 3 Live Tabs */}
        <div
          role="tablist"
          aria-label="Product Intelligence Tabs"
          className="grid grid-cols-3 gap-1 border-b border-[#DFE6EA] bg-[#F7FAFB] p-1.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "overview"}
            onClick={() => setActiveTab("overview")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition-all ${
              activeTab === "overview"
                ? "bg-white text-[#0B3F4A] shadow-sm ring-1 ring-[#DFE6EA]"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Package className="h-3.5 w-3.5 text-[#0F5C6E]" />
            <span>Overview &amp; Live Signals</span>
          </button>

          <button
            type="button"
            role="tab"
            data-testid="pdp-tab-iceberg"
            aria-selected={activeTab === "iceberg"}
            onClick={() => setActiveTab("iceberg")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition-all ${
              activeTab === "iceberg"
                ? "bg-white text-[#0B3F4A] shadow-sm ring-1 ring-[#DFE6EA]"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <BarChart3 className="h-3.5 w-3.5 text-indigo-600" />
            <span>Lakehouse Analytics (Direct Iceberg)</span>
          </button>

          <button
            type="button"
            role="tab"
            data-testid="pdp-tab-reviews"
            aria-selected={activeTab === "reviews"}
            onClick={() => setActiveTab("reviews")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition-all ${
              activeTab === "reviews"
                ? "bg-white text-[#0B3F4A] shadow-sm ring-1 ring-[#DFE6EA]"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <MessageSquareQuote className="h-3.5 w-3.5 text-[#D96B27]" />
            <span>AI Review Pulse (Iceberg + AI)</span>
          </button>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto p-5">
          {/* TAB 1: Overview */}
          {activeTab === "overview" && (
            <div className="grid grid-cols-1 gap-6 md:grid-cols-12">
              <div className="md:col-span-5">
                <div className="flex aspect-square items-center justify-center overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white p-5">
                  <img
                    src={toImageProxyUrl(
                      detail?.image_key ?? product.image_key ?? product.image_gcs_uri
                    )}
                    alt={product.title}
                    className="max-h-full max-w-full object-contain"
                  />
                </div>
              </div>

              <div className="space-y-4 md:col-span-7">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="flex items-baseline gap-2.5">
                    <span className="text-2xl font-black text-slate-900 tabular-nums">
                      {formatUsd(livePrice)}
                    </span>
                    {liveOriginalPrice > livePrice && (
                      <span className="text-sm text-slate-400 line-through tabular-nums">
                        {formatUsd(liveOriginalPrice)}
                      </span>
                    )}
                  </div>
                  <span
                    className={`rounded-full px-3 py-1 text-xs font-bold ${
                      liveStockStatus === "OUT_OF_STOCK"
                        ? "bg-rose-100 text-rose-800"
                        : liveStockStatus === "LOW_STOCK"
                          ? "bg-amber-100 text-amber-900"
                          : "bg-emerald-100 text-emerald-800"
                    }`}
                  >
                    {formatStockLabel(liveStockStatus, liveStockQty)}
                  </span>
                </div>

                <div className="flex items-center gap-3 text-xs text-slate-600">
                  <span className="inline-flex items-center gap-1 font-bold text-slate-800">
                    <Star className="h-4 w-4 fill-amber-400 text-amber-400" />
                    {(detail?.rating_avg ?? product.rating_avg).toFixed(1)}
                  </span>
                  <span>
                    (
                    {(
                      detail?.rating_count ?? product.rating_count
                    ).toLocaleString("en-US")}{" "}
                    ratings)
                  </span>
                  <span>·</span>
                  <span>
                    {(detail?.sales_30d ?? product.sales_30d).toLocaleString(
                      "en-US"
                    )}{" "}
                    sold / 30d
                  </span>
                </div>

                <p className="text-xs leading-relaxed text-slate-700">
                  {detail?.description || product.description || product.specs_short}
                </p>

                {detail && Object.keys(detail.specs_json || {}).length > 0 && (
                  <div className="rounded-xl border border-[#DFE6EA] bg-[#F7FAFB] p-3">
                    <h3 className="mb-2 text-[11px] font-extrabold uppercase tracking-wider text-slate-500">
                      Catalog Specifications
                    </h3>
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
                      {Object.entries(detail.specs_json).map(([k, v]) => (
                        <div key={k} className="flex justify-between gap-2">
                          <dt className="capitalize text-slate-500">
                            {k.replace(/_/g, " ")}
                          </dt>
                          <dd className="truncate text-right font-semibold text-slate-800">
                            {String(v)}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                )}

                {detailLoading && (
                  <p className="flex items-center gap-1.5 text-[11px] text-slate-400">
                    <Loader2 className="h-3 w-3 animate-spin" /> Loading live
                    OLTP metadata...
                  </p>
                )}

                {/* 1-Click Live Flash-Sale HOT Update Tester (UC-11) */}
                <div className="space-y-2.5 rounded-xl border border-nova-200 bg-nova-50/50 p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-extrabold text-[#0B3F4A]">
                      <Flame className="h-4 w-4 text-[#D96B27]" />
                      <span>
                        Live OMS HOT-Update Test (product_live_signals)
                      </span>
                    </div>
                    <span className="font-mono text-[10px] text-slate-500">
                      fillfactor=80 · 0 vector writes
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={mutating}
                      onClick={() => handleHotAction("restock_flash_sale")}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#D96B27] px-3 py-1.5 text-xs font-bold text-white hover:bg-[#c0581b] disabled:opacity-50"
                    >
                      <Zap className="h-3.5 w-3.5" />
                      <span>Trigger Flash Price Drop</span>
                    </button>
                    <button
                      type="button"
                      disabled={mutating}
                      onClick={() => handleHotAction("stockout")}
                      className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-bold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                    >
                      <AlertTriangle className="h-3.5 w-3.5" />
                      <span>Simulate Stockout</span>
                    </button>
                    <button
                      type="button"
                      disabled={mutating}
                      onClick={() => handleHotAction("reset")}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      <span>Restore Stock</span>
                    </button>
                  </div>

                  {hotResult && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[#0B1520] px-3 py-2 font-mono text-[11px] text-emerald-300">
                      <span>
                        HOT Update: +
                        {hotResult.product_live_signals_stats.delta_hot_upd} on
                        product_live_signals ({formatMs(hotResult.update_latency_ms)})
                      </span>
                      <span className="text-cyan-300">
                        product_vectors delta:{" "}
                        {hotResult.product_vectors_stats.delta_tup_upd} (0 ScaNN churn)
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* TAB 2: Direct Iceberg Analytics */}
          {activeTab === "iceberg" && (
            <div data-testid="pdp-iceberg-panel" className="space-y-4">
              {icebergLoading && (
                <div className="flex flex-col items-center justify-center py-12 text-slate-500">
                  <Loader2 className="mb-2 h-7 w-7 animate-spin text-indigo-600" />
                  <p className="text-xs font-semibold">
                    Scanning 250,000 GCS Apache Iceberg v2 orders via AlloyDB
                    Columnar Engine...
                  </p>
                </div>
              )}

              {icebergError && !icebergLoading && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
                  {icebergError}
                </div>
              )}

              {iceberg && !icebergLoading && (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-200 bg-indigo-50/70 px-3.5 py-2 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-2.5 py-0.5 text-[10px] font-extrabold text-white">
                        <Layers className="h-3 w-3" />
                        Direct Iceberg Access
                      </span>
                      <span className="font-bold text-indigo-950">
                        {formatBytes(
                          iceberg.explain_proof.iceberg_local_disk_bytes
                        )}{" "}
                        AlloyDB Local Disk
                      </span>
                      {iceberg.explain_proof.columnar_engine_used && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                          <CheckCircle2 className="h-3 w-3" />
                          400 MB Columnar Engine Accelerated
                        </span>
                      )}
                    </div>
                    <span className="font-mono text-[11px] font-bold text-indigo-700 tabular-nums">
                      {formatMs(iceberg.sql_latency_ms)}
                    </span>
                  </div>

                  {/* 4 KPI Tiles */}
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <div className="rounded-xl border border-[#DFE6EA] bg-white p-3">
                      <div className="text-[10px] font-bold uppercase text-slate-400">
                        12m Gross Revenue
                      </div>
                      <div className="mt-1 text-lg font-black text-slate-900 tabular-nums">
                        {formatUsdCompact(iceberg.gross_revenue_12m_usd)}
                      </div>
                    </div>
                    <div className="rounded-xl border border-[#DFE6EA] bg-white p-3">
                      <div className="text-[10px] font-bold uppercase text-slate-400">
                        12m Units Sold
                      </div>
                      <div className="mt-1 text-lg font-black text-[#0B3F4A] tabular-nums">
                        {iceberg.units_sold_12m.toLocaleString("en-US")}
                      </div>
                    </div>
                    <div className="rounded-xl border border-[#DFE6EA] bg-white p-3">
                      <div className="text-[10px] font-bold uppercase text-slate-400">
                        12m Return Rate
                      </div>
                      <div
                        className={`mt-1 text-lg font-black tabular-nums ${
                          iceberg.return_rate_12m_pct > 7
                            ? "text-rose-600"
                            : "text-emerald-700"
                        }`}
                      >
                        {formatPct(iceberg.return_rate_12m_pct)}
                      </div>
                    </div>
                    <div className="rounded-xl border border-[#DFE6EA] bg-white p-3">
                      <div className="text-[10px] font-bold uppercase text-slate-400">
                        30d Forecast Demand
                      </div>
                      <div className="mt-1 text-lg font-black text-[#D96B27] tabular-nums">
                        {Math.round(
                          iceberg.demand_forecast.total_predicted_units
                        ).toLocaleString("en-US")}{" "}
                        units
                      </div>
                    </div>
                  </div>

                  {/* 12-Month Revenue SVG Bar Chart */}
                  <div className="rounded-xl border border-[#DFE6EA] bg-white p-4">
                    <div className="mb-3 flex items-center justify-between">
                      <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-slate-800">
                        <TrendingUp className="h-4 w-4 text-[#0F5C6E]" />
                        12-Month GCS Iceberg Revenue &amp; Units Trend
                      </h3>
                      <span className="font-mono text-[10px] text-slate-400">
                        iceberg_order_history (Parquet)
                      </span>
                    </div>

                    {iceberg.monthly_trend.length > 0 ? (
                      <div className="w-full overflow-x-auto">
                        <svg
                          viewBox="0 0 640 170"
                          className="h-40 w-full min-w-[420px]"
                          role="img"
                          aria-label="12-month revenue bar chart"
                        >
                          {iceberg.monthly_trend.map((pt, idx) => {
                            const count = iceberg.monthly_trend.length;
                            const slotW = 600 / Math.max(count, 1);
                            const barW = Math.max(14, slotW * 0.58);
                            const x = 20 + idx * slotW + (slotW - barW) / 2;
                            const barH = Math.max(
                              6,
                              (pt.gross_revenue_usd / maxMonthRevenue) * 115
                            );
                            const y = 135 - barH;
                            const label = pt.order_month.slice(0, 7);
                            return (
                              <g key={pt.order_month}>
                                <rect
                                  x={x}
                                  y={y}
                                  width={barW}
                                  height={barH}
                                  rx={4}
                                  fill="#0F5C6E"
                                  opacity={0.9}
                                />
                                <text
                                  x={x + barW / 2}
                                  y={y - 5}
                                  textAnchor="middle"
                                  fontSize="9"
                                  fill="#475569"
                                  fontFamily="monospace"
                                >
                                  {formatUsdCompact(pt.gross_revenue_usd)}
                                </text>
                                <text
                                  x={x + barW / 2}
                                  y={154}
                                  textAnchor="middle"
                                  fontSize="9"
                                  fill="#64748b"
                                  fontFamily="monospace"
                                >
                                  {label.slice(2)}
                                </text>
                              </g>
                            );
                          })}
                        </svg>
                      </div>
                    ) : (
                      <p className="text-xs text-slate-400">
                        No monthly Iceberg order history rows for this SKU.
                      </p>
                    )}
                  </div>

                  {/* Bottom Split: Return Reasons, Regional Demand, 30d Stockout Forecast */}
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                    <div className="rounded-xl border border-[#DFE6EA] bg-[#F7FAFB] p-3.5">
                      <h4 className="mb-2 text-xs font-extrabold text-slate-800">
                        Top Return Reasons
                      </h4>
                      <div className="space-y-2">
                        {iceberg.top_return_reasons.length > 0 ? (
                          iceberg.top_return_reasons.map((r) => (
                            <div key={r.return_reason} className="space-y-1">
                              <div className="flex justify-between text-[11px]">
                                <span className="truncate pr-2 font-medium text-slate-700">
                                  {r.return_reason}
                                </span>
                                <span className="font-mono font-bold text-slate-800 tabular-nums">
                                  {formatPct(r.share_pct, 0)}
                                </span>
                              </div>
                              <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
                                <div
                                  className="h-full rounded-full bg-[#D96B27]"
                                  style={{
                                    width: `${Math.min(100, r.share_pct)}%`,
                                  }}
                                />
                              </div>
                            </div>
                          ))
                        ) : (
                          <p className="text-xs text-slate-400">
                            No returns recorded in trailing 12 months.
                          </p>
                        )}
                      </div>
                    </div>

                    <div className="rounded-xl border border-[#DFE6EA] bg-[#F7FAFB] p-3.5">
                      <h4 className="mb-2 text-xs font-extrabold text-slate-800">
                        Regional Demand Breakdown
                      </h4>
                      <div className="space-y-2">
                        {iceberg.regional_breakdown.map((reg) => {
                          const sharePct =
                            (reg.gross_revenue_usd / totalRegionalRev) * 100;
                          return (
                            <div key={reg.region} className="space-y-1">
                              <div className="flex justify-between text-[11px]">
                                <span className="font-medium text-slate-700">
                                  {reg.region}
                                </span>
                                <span className="font-mono font-bold text-[#0B3F4A] tabular-nums">
                                  {formatUsdCompact(reg.gross_revenue_usd)} (
                                  {formatPct(sharePct, 0)})
                                </span>
                              </div>
                              <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
                                <div
                                  className="h-full rounded-full bg-[#0F5C6E]"
                                  style={{
                                    width: `${Math.min(100, sharePct)}%`,
                                  }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    <div
                      className={`rounded-xl border p-3.5 ${
                        iceberg.demand_forecast.recommended_restock_units > 0
                          ? "border-coral-300 bg-coral-50/70"
                          : "border-emerald-200 bg-emerald-50/60"
                      }`}
                    >
                      <div className="mb-1.5 flex items-center justify-between gap-1">
                        <h4 className="text-xs font-extrabold text-slate-900">
                          30-Day Stockout Forecast
                        </h4>
                        <span className="rounded bg-white px-1.5 py-0.5 font-mono text-[9px] font-bold text-slate-600">
                          {iceberg.demand_forecast.method === "NATIVE_AI_FORECAST"
                            ? "ai.forecast()"
                            : "SQL Seasonal"}
                        </span>
                      </div>
                      <p className="text-xs leading-relaxed text-slate-700">
                        Live Stock:{" "}
                        <strong>{iceberg.current_stock_qty} units</strong> vs.
                        30d projected demand of{" "}
                        <strong>
                          {Math.round(
                            iceberg.demand_forecast.total_predicted_units
                          )}{" "}
                          units
                        </strong>
                        .
                      </p>
                      <div className="mt-2.5 text-xs font-extrabold">
                        {iceberg.demand_forecast.recommended_restock_units > 0 ? (
                          <span className="text-coral-700">
                            Reorder Alert:{" "}
                            {iceberg.demand_forecast.recommended_restock_units}{" "}
                            units (
                            {formatUsd(
                              iceberg.demand_forecast
                                .recommended_restock_value_usd
                            )}
                            )
                            {iceberg.demand_forecast.projected_stockout_date && (
                              <span className="mt-0.5 block font-mono text-[10px]">
                                Est. stockout:{" "}
                                {iceberg.demand_forecast.projected_stockout_date}
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-emerald-800">
                            Healthy Supply for 30+ Days
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Expandable EXPLAIN / Scan Proof */}
                  <div className="overflow-hidden rounded-xl border border-slate-200">
                    <button
                      type="button"
                      onClick={() => setShowIcebergPlan((prev) => !prev)}
                      className="flex w-full items-center justify-between bg-slate-50 px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <Code2 className="h-3.5 w-3.5 text-indigo-600" />
                        <span>
                          Inspect Iceberg Scan Proof &amp; Columnar Engine Nodes
                        </span>
                      </span>
                      {showIcebergPlan ? (
                        <ChevronUp className="h-4 w-4" />
                      ) : (
                        <ChevronDown className="h-4 w-4" />
                      )}
                    </button>
                    {showIcebergPlan && (
                      <pre className="max-h-60 overflow-auto bg-[#070D14] p-3 font-mono text-[11px] text-slate-200 xray-scroll">
                        {JSON.stringify(
                          {
                            table: "iceberg_order_history USING iceberg",
                            local_disk_bytes:
                              iceberg.explain_proof.iceberg_local_disk_bytes,
                            columnar_engine_used:
                              iceberg.explain_proof.columnar_engine_used,
                            iceberg_scan_used:
                              iceberg.explain_proof.iceberg_scan_used,
                            execution_time_ms:
                              iceberg.explain_proof.execution_time_ms,
                            scan_nodes: iceberg.explain_proof.scan_nodes,
                            forecast_probe: iceberg.demand_forecast.probe_status,
                          },
                          null,
                          2
                        )}
                      </pre>
                    )}
                  </div>
                </>
              )}
            </div>
          )}

          {/* TAB 3: AI Review Pulse */}
          {activeTab === "reviews" && (
            <div data-testid="pdp-reviews-panel" className="space-y-4">
              {reviewsLoading && (
                <div className="flex flex-col items-center justify-center py-12 text-slate-500">
                  <Loader2 className="mb-2 h-7 w-7 animate-spin text-[#D96B27]" />
                  <p className="text-xs font-semibold">
                    Executing ai.analyze_sentiment() + ai.agg_summarize() over
                    GCS Iceberg verified reviews...
                  </p>
                </div>
              )}

              {reviewsError && !reviewsLoading && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
                  {reviewsError}
                </div>
              )}

              {reviews && !reviewsLoading && (
                <>
                  <div className="space-y-3 rounded-2xl border border-nova-200 bg-gradient-to-br from-nova-50/70 to-white p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-xs font-extrabold text-[#0B3F4A]">
                        <Sparkles className="h-4 w-4 text-[#D96B27]" />
                        <span>
                          In-SQL ai.agg_summarize() Verified Buyer Verdict
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 font-mono text-[10px] font-bold text-emerald-800">
                          {reviews.ai_functions_model_id}
                        </span>
                        <span className="rounded-full border border-nova-200 bg-white px-2 py-0.5 font-mono text-[10px] font-bold text-[#0F5C6E] tabular-nums">
                          {formatMs(reviews.sql_latency_ms)}
                        </span>
                      </div>
                    </div>

                    <p className="text-xs leading-relaxed text-slate-800 sm:text-sm">
                      {reviews.buyer_consensus_summary}
                    </p>

                    <div className="border-t border-nova-100 pt-2">
                      <div className="mb-1.5 flex items-center justify-between text-[11px] font-bold">
                        <span className="text-slate-600">
                          ai.analyze_sentiment() across{" "}
                          {reviews.analyzed_review_count} GCS Iceberg Reviews (
                          {formatBytes(reviews.iceberg_reviews_local_disk_bytes)}{" "}
                          DB disk)
                        </span>
                        <span className="font-mono text-slate-700 tabular-nums">
                          Avg {reviews.avg_verified_rating.toFixed(2)} ★
                        </span>
                      </div>
                      <div className="flex h-3 w-full overflow-hidden rounded-full bg-slate-200">
                        <div
                          className="bg-emerald-500"
                          style={{ width: `${reviews.positive_pct}%` }}
                          title={`Positive: ${reviews.positive_pct}%`}
                        />
                        <div
                          className="bg-slate-400"
                          style={{ width: `${reviews.neutral_pct}%` }}
                          title={`Neutral: ${reviews.neutral_pct}%`}
                        />
                        <div
                          className="bg-rose-500"
                          style={{ width: `${reviews.negative_pct}%` }}
                          title={`Negative: ${reviews.negative_pct}%`}
                        />
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-4 text-[11px] font-bold tabular-nums">
                        <span className="text-emerald-700">
                          {formatPct(reviews.positive_pct)} Positive (
                          {reviews.positive_count})
                        </span>
                        <span className="text-slate-600">
                          {formatPct(reviews.neutral_pct)} Neutral (
                          {reviews.neutral_count})
                        </span>
                        <span className="text-rose-700">
                          {formatPct(reviews.negative_pct)} Negative (
                          {reviews.negative_count})
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Verified Buyer Reviews */}
                  <div className="space-y-2.5">
                    <h3 className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-slate-500">
                      <Database className="h-3.5 w-3.5 text-indigo-600" />
                      Verified Buyer Reviews (Streamed from
                      iceberg_customer_reviews)
                    </h3>
                    {reviews.sample_reviews.map((rev) => (
                      <div
                        key={rev.review_id}
                        className="space-y-1 rounded-xl border border-[#DFE6EA] bg-white p-3.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-bold text-slate-900">
                              {rev.review_title || "Verified Purchase Review"}
                            </span>
                            <span className="font-mono text-[11px] font-bold text-amber-600">
                              {"★".repeat(Math.max(1, Math.min(5, rev.rating)))}
                            </span>
                          </div>
                          <span className="font-mono text-[10px] text-slate-400">
                            {rev.review_date}
                          </span>
                        </div>
                        <p className="text-xs leading-relaxed text-slate-600">
                          {rev.review_text}
                        </p>
                      </div>
                    ))}
                  </div>

                  {reviews.sql_executed && (
                    <div className="overflow-hidden rounded-xl border border-slate-200">
                      <button
                        type="button"
                        onClick={() => setShowReviewsSql((prev) => !prev)}
                        className="flex w-full items-center justify-between bg-slate-50 px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100"
                      >
                        <span className="inline-flex items-center gap-1.5">
                          <Code2 className="h-3.5 w-3.5 text-[#D96B27]" />
                          <span>
                            Inspect Iceberg + ai.analyze_sentiment() +
                            ai.agg_summarize() SQL
                          </span>
                        </span>
                        {showReviewsSql ? (
                          <ChevronUp className="h-4 w-4" />
                        ) : (
                          <ChevronDown className="h-4 w-4" />
                        )}
                      </button>
                      {showReviewsSql && (
                        <pre className="max-h-64 overflow-auto bg-[#070D14] p-3 font-mono text-[11px] text-slate-200 xray-scroll">
                          {reviews.sql_executed}
                        </pre>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
