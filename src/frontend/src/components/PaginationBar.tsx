"use client";

import React from "react";
import { ChevronLeft, ChevronRight, Zap } from "lucide-react";
import type { PaginationMeta, XRayTelemetry } from "@/lib/types";
import { formatMs } from "@/lib/formatters";

export interface PaginationBarProps {
  pagination: PaginationMeta | null;
  xray: XRayTelemetry | null;
  loading: boolean;
  onPageChange: (page: number) => void;
}

export function PaginationBar({
  pagination,
  xray,
  loading,
  onPageChange,
}: PaginationBarProps) {
  if (!pagination || pagination.max_semantic_pages <= 1) {
    return null;
  }

  const { page, max_semantic_pages, total_pool_size } = pagination;
  const pages: number[] = [];
  const start = Math.max(1, page - 2);
  const end = Math.min(max_semantic_pages, page + 2);
  for (let p = start; p <= end; p += 1) {
    pages.push(p);
  }

  const isPoolCacheHit =
    xray?.cache_status === "POOL_HIT" || xray?.cache_status === "L1_HIT";

  return (
    <div
      data-testid="pagination-bar"
      className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#DFE6EA] bg-white px-4 py-3 shadow-card"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
        <span>
          Page <strong className="text-slate-900">{page}</strong> of{" "}
          <strong className="text-slate-900">{max_semantic_pages}</strong> (
          {total_pool_size} cached candidates)
        </span>
        {isPoolCacheHit && xray && (
          <span
            data-testid="pagination-cache-badge"
            className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-emerald-700"
          >
            <Zap className="h-3 w-3" />
            Cache Hit · {formatMs(xray.waterfall_ms.cache_ms)} (0 AI Calls)
          </span>
        )}
      </div>

      <div className="flex items-center gap-1">
        <button
          type="button"
          disabled={loading || page <= 1}
          onClick={() => onPageChange(page - 1)}
          aria-label="Previous page"
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
          <span>Prev</span>
        </button>

        {pages.map((p) => (
          <button
            key={p}
            type="button"
            disabled={loading}
            onClick={() => onPageChange(p)}
            aria-current={p === page ? "page" : undefined}
            className={`min-w-[32px] rounded-lg px-2.5 py-1.5 text-xs font-bold tabular-nums transition-colors ${
              p === page
                ? "bg-[#0B3F4A] text-white shadow-sm"
                : "border border-slate-200 text-slate-700 hover:bg-slate-50"
            }`}
          >
            {p}
          </button>
        ))}

        <button
          type="button"
          disabled={loading || page >= max_semantic_pages}
          onClick={() => onPageChange(page + 1)}
          aria-label="Next page"
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <span>Next</span>
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
