"use client";

import React from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  CheckCircle2,
  Database,
  Sparkles,
  Zap,
} from "lucide-react";
import type {
  PaginationMeta,
  RewriteNotice,
  SortMode,
  XRayTelemetry,
} from "@/lib/types";
import { formatMs } from "@/lib/formatters";

export interface ResultsHeaderProps {
  query: string;
  itemCount: number;
  pagination: PaginationMeta | null;
  rewriteNotice: RewriteNotice | null;
  xray: XRayTelemetry | null;
  sortMode: SortMode;
  onSortChange: (mode: SortMode) => void;
  isVisualMode: boolean;
  isComboMode: boolean;
  onOpenXRay: () => void;
}

export function ResultsHeader({
  query,
  itemCount,
  pagination,
  rewriteNotice,
  xray,
  sortMode,
  onSortChange,
  isVisualMode,
  isComboMode,
  onOpenXRay,
}: ResultsHeaderProps) {
  const isCacheHit =
    xray?.cache_status === "L1_HIT" || xray?.cache_status === "POOL_HIT";

  return (
    <div className="mb-4 space-y-2.5">
      {/* Main summary bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#DFE6EA] bg-white px-4 py-3 shadow-card">
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-sm font-extrabold text-slate-900">
              {isComboMode
                ? "Ultimate Best Combo Results"
                : isVisualMode
                  ? "Visual & Dual-Track CIR Results"
                  : query
                    ? `Results for "${query}"`
                    : "Featured NovaCart Catalog"}
            </h1>
            <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-600 tabular-nums">
              {pagination?.count_banner || `${itemCount} SKUs`}
            </span>
          </div>

          {xray && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
              <span className="inline-flex items-center gap-1 font-medium text-[#0F5C6E]">
                <Database className="h-3 w-3" />
                {xray.lexical_badge}
              </span>
              <span>·</span>
              <span className="font-mono tabular-nums">
                Intent:{" "}
                <strong className="text-slate-700">{xray.intent}</strong>
              </span>
              <span>·</span>
              <span className="font-mono tabular-nums">
                DB+Cache:{" "}
                <strong className="text-slate-800">
                  {formatMs(xray.waterfall_ms.pure_db_and_cache_ms)}
                </strong>
              </span>
              {isCacheHit && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 font-mono text-[10px] font-bold text-emerald-700">
                  <Zap className="h-3 w-3" />
                  {xray.cache_status} ({formatMs(xray.waterfall_ms.cache_ms)})
                </span>
              )}
              {xray.ai_rank_status === "SKIPPED_SELECTIVE_GATING" && (
                <span className="inline-flex items-center gap-1 rounded-full bg-nova-50 border border-nova-200 px-2 py-0.5 text-[10px] font-bold text-[#0B3F4A]">
                  <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                  ai.rank() Skipped (Selective Gating)
                </span>
              )}
              {xray.ai_rank_status === "FALLBACK_RRF" && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 border border-amber-200 px-2 py-0.5 text-[10px] font-bold text-amber-800">
                  <AlertTriangle className="h-3 w-3 text-amber-600" />
                  Fast RRF Fallback Active (0% 5xx)
                </span>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
            <ArrowUpDown className="h-3.5 w-3.5 text-slate-400" />
            <span className="hidden sm:inline">Sort:</span>
            <select
              value={sortMode}
              onChange={(e) => onSortChange(e.target.value as SortMode)}
              aria-label="Sort results"
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-800 focus:border-[#0F5C6E] focus:outline-none"
            >
              <option value="relevance">AI Relevance</option>
              <option value="price_asc">Price: Low to High</option>
              <option value="price_desc">Price: High to Low</option>
              <option value="sales_desc">Best Selling</option>
            </select>
          </label>

          <button
            type="button"
            onClick={onOpenXRay}
            className="hidden md:inline-flex items-center gap-1 rounded-lg border border-nova-200 bg-nova-50 px-2.5 py-1.5 text-xs font-bold text-[#0B3F4A] hover:bg-nova-100 transition-colors"
          >
            <span>Inspect SQL &amp; Telemetry</span>
          </button>
        </div>
      </div>

      {/* Zero-result / Typo Rewrite Notice */}
      {rewriteNotice?.triggered && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50/80 px-4 py-2.5 text-xs text-amber-900">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-amber-600 shrink-0" />
            <span>{rewriteNotice.banner}</span>
          </div>
          <span className="font-mono text-[10px] text-amber-700">
            {rewriteNotice.model_id} · {formatMs(rewriteNotice.latency_ms)}
          </span>
        </div>
      )}
    </div>
  );
}
