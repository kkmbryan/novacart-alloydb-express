"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Layers,
  Loader2,
  Scale,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type { ProductSearchItem, SmartCompareResponse } from "@/lib/types";
import {
  formatMs,
  formatPct,
  formatStockLabel,
  formatUsd,
  toImageProxyUrl,
} from "@/lib/formatters";
import { runSmartCompare } from "@/lib/apiClient";

export interface SmartCompareDrawerProps {
  selectedItems: ProductSearchItem[];
  onRemoveItem: (productId: number) => void;
  onClearAll: () => void;
}

export function SmartCompareDrawer({
  selectedItems,
  onRemoveItem,
  onClearAll,
}: SmartCompareDrawerProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [priority, setPriority] = useState(
    "Best overall value, low 12-month Iceberg return rate, and everyday reliability"
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SmartCompareResponse | null>(null);
  const [showSql, setShowSql] = useState(false);

  if (selectedItems.length === 0) {
    return null;
  }

  const canCompare = selectedItems.length >= 2 && selectedItems.length <= 4;

  const executeCompare = async () => {
    if (!canCompare) return;
    setModalOpen(true);
    setLoading(true);
    setError(null);
    try {
      const resp = await runSmartCompare({
        product_ids: selectedItems.map((i) => i.product_id),
        shopper_priority: priority.trim() || undefined,
      });
      setResult(resp);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Smart Compare failed to execute in-SQL ai.generate()."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      {/* Floating Bottom Comparison Bar */}
      <div
        data-testid="smart-compare-bar"
        className="fixed bottom-4 left-1/2 z-40 w-[calc(100%-2rem)] max-w-3xl -translate-x-1/2 rounded-2xl border border-nova-300 bg-[#0B3F4A] px-4 py-3 text-white shadow-2xl"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 overflow-x-auto">
            <div className="flex items-center gap-1.5 text-xs font-extrabold text-nova-100 shrink-0">
              <Scale className="h-4 w-4 text-[#D96B27]" />
              <span>Compare ({selectedItems.length}/4)</span>
            </div>

            <div className="flex items-center gap-1.5">
              {selectedItems.map((item) => (
                <div
                  key={item.product_id}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-white/10 border border-white/15 pl-1.5 pr-2 py-1"
                >
                  <img
                    src={toImageProxyUrl(item.image_key || item.image_gcs_uri)}
                    alt={item.title}
                    className="h-6 w-6 rounded bg-white object-contain"
                  />
                  <span className="max-w-[100px] truncate text-[11px] font-semibold">
                    {item.title}
                  </span>
                  <button
                    type="button"
                    onClick={() => onRemoveItem(item.product_id)}
                    aria-label={`Remove ${item.title}`}
                    className="rounded p-0.5 text-nova-200 hover:bg-white/15 hover:text-white"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={onClearAll}
              className="inline-flex items-center gap-1 rounded-lg border border-white/20 px-2.5 py-1.5 text-xs font-semibold text-nova-100 hover:bg-white/10"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Clear</span>
            </button>
            <button
              type="button"
              data-testid="open-smart-compare-btn"
              disabled={!canCompare}
              onClick={executeCompare}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#D96B27] px-3.5 py-1.5 text-xs font-extrabold text-white shadow-sm hover:bg-[#c0581b] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>
                {canCompare
                  ? "Smart Compare (ai.generate)"
                  : "Select 2–4 SKUs"}
              </span>
            </button>
          </div>
        </div>
      </div>

      {/* Smart Compare Modal */}
      {modalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="In-SQL Smart Compare"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm"
        >
          <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-2xl">
            {/* Header */}
            <div className="flex items-center justify-between bg-[#0B3F4A] px-5 py-4 text-white">
              <div className="flex items-center gap-2.5">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-white/15">
                  <Scale className="h-4 w-4 text-coral-300" />
                </span>
                <div>
                  <h2 className="text-sm font-extrabold">
                    Smart Compare · In-SQL ai.generate() + Direct Iceberg Quality
                  </h2>
                  <p className="text-[11px] text-nova-200">
                    Joins live OLTP price/stock with 12-month GCS Iceberg return
                    rates inside one PostgreSQL 18 query
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                aria-label="Close Smart Compare modal"
                className="rounded-lg p-1.5 text-nova-200 hover:bg-white/10 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              {/* Shopper priority re-run bar */}
              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-[#DFE6EA] bg-[#F7FAFB] p-3">
                <label className="text-xs font-bold text-slate-700 shrink-0">
                  Shopper Priority:
                </label>
                <input
                  type="text"
                  value={priority}
                  onChange={(e) => setPriority(e.target.value)}
                  className="min-w-[220px] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-[#0F5C6E] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={executeCompare}
                  disabled={loading || !canCompare}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F5C6E] px-3 py-1.5 text-xs font-bold text-white hover:bg-[#0B3F4A] disabled:opacity-50"
                >
                  {loading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  <span>Re-Compare in SQL</span>
                </button>
              </div>

              {loading && (
                <div className="flex flex-col items-center justify-center py-12 text-slate-500">
                  <Loader2 className="h-7 w-7 animate-spin text-[#0F5C6E] mb-2" />
                  <p className="text-xs font-semibold">
                    Joining OLTP + GCS Iceberg 12m orders and calling in-SQL
                    ai.generate()...
                  </p>
                </div>
              )}

              {error && !loading && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-800">
                  {error}
                </div>
              )}

              {result && !loading && (
                <>
                  {/* AI Verdict Card */}
                  <div className="rounded-2xl border border-coral-200 bg-gradient-to-br from-coral-50/70 to-white p-4">
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-xs font-extrabold text-[#0B3F4A]">
                        <Sparkles className="h-4 w-4 text-[#D96B27]" />
                        <span>AlloyDB In-SQL ai.generate() Trade-off Verdict</span>
                      </div>
                      <span className="rounded-full bg-white border border-coral-200 px-2.5 py-0.5 font-mono text-[10px] font-bold text-coral-700 tabular-nums">
                        {formatMs(result.sql_latency_ms)} SQL
                      </span>
                    </div>
                    <div className="whitespace-pre-line text-xs leading-relaxed text-slate-800">
                      {result.ai_comparison_verdict}
                    </div>
                  </div>

                  {/* Side-by-side Metrics Table */}
                  <div className="overflow-x-auto rounded-xl border border-[#DFE6EA]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-[11px] font-bold uppercase tracking-wide text-slate-500 border-b border-[#DFE6EA]">
                        <tr>
                          <th className="px-3.5 py-2.5">Product</th>
                          <th className="px-3.5 py-2.5">Price (USD)</th>
                          <th className="px-3.5 py-2.5">Live OLTP Stock</th>
                          <th className="px-3.5 py-2.5">Rating</th>
                          <th className="px-3.5 py-2.5">
                            <span className="inline-flex items-center gap-1">
                              <Layers className="h-3 w-3 text-indigo-600" />
                              12m Units (Iceberg)
                            </span>
                          </th>
                          <th className="px-3.5 py-2.5">
                            12m Return Rate (Iceberg)
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {result.skus.map((sku) => (
                          <tr key={sku.product_id} className="hover:bg-slate-50/60">
                            <td className="px-3.5 py-2.5">
                              <div className="font-bold text-slate-900">
                                {sku.title}
                              </div>
                              <div className="font-mono text-[10px] text-slate-400">
                                {sku.brand_name} · {sku.sku_code}
                              </div>
                            </td>
                            <td className="px-3.5 py-2.5 font-bold text-slate-900 tabular-nums">
                              {formatUsd(sku.price_usd)}
                            </td>
                            <td className="px-3.5 py-2.5">
                              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                                <CheckCircle2 className="h-3 w-3" />
                                {formatStockLabel(sku.stock_status, sku.stock_qty)}
                              </span>
                            </td>
                            <td className="px-3.5 py-2.5 font-semibold text-slate-700 tabular-nums">
                              {sku.rating_avg.toFixed(1)} ★
                            </td>
                            <td className="px-3.5 py-2.5 font-mono font-bold text-indigo-700 tabular-nums">
                              {sku.units_sold_12m.toLocaleString("en-US")}
                            </td>
                            <td className="px-3.5 py-2.5 font-mono font-bold tabular-nums">
                              <span
                                className={
                                  sku.return_rate_12m_pct > 7
                                    ? "text-rose-600"
                                    : "text-emerald-700"
                                }
                              >
                                {formatPct(sku.return_rate_12m_pct)}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Expandable SQL */}
                  <div className="rounded-xl border border-slate-200 overflow-hidden">
                    <button
                      type="button"
                      onClick={() => setShowSql((prev) => !prev)}
                      className="flex w-full items-center justify-between bg-slate-50 px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-100"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <Code2 className="h-3.5 w-3.5 text-[#0F5C6E]" />
                        <span>Inspect In-SQL ai.generate() + Iceberg Query</span>
                      </span>
                      {showSql ? (
                        <ChevronUp className="h-4 w-4" />
                      ) : (
                        <ChevronDown className="h-4 w-4" />
                      )}
                    </button>
                    {showSql && (
                      <pre className="max-h-60 overflow-auto bg-[#070D14] p-3 font-mono text-[11px] text-slate-200 xray-scroll">
                        {result.sql_executed}
                      </pre>
                    )}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
