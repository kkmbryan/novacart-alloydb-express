"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Database,
  Flame,
  Layers,
  Sparkles,
  Zap,
} from "lucide-react";
import type { ComboSearchResponse } from "@/lib/types";
import { formatBytes, formatMs, formatUsd } from "@/lib/formatters";

export interface ComboProofBannerProps {
  combo: ComboSearchResponse;
  onExitCombo: () => void;
}

export function ComboProofBanner({ combo, onExitCombo }: ComboProofBannerProps) {
  const [sqlExpanded, setSqlExpanded] = useState(false);
  const pt = combo.pillar_telemetry;

  return (
    <section
      data-testid="combo-proof-banner"
      aria-label="Ultimate Best Combo Single-SQL Proof"
      className="mb-4 overflow-hidden rounded-2xl border border-nova-200 bg-gradient-to-br from-[#0B3F4A] via-[#0F5C6E] to-[#114e5d] text-white shadow-md"
    >
      <div className="p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 rounded-full bg-[#D96B27] px-2.5 py-0.5 text-[11px] font-extrabold uppercase tracking-wide text-white">
                <Flame className="h-3 w-3" />
                Ultimate Best Combo ·{" "}
                {combo.execution_mode === "SINGLE_COMPOSITE_SQL"
                  ? "1 SQL Roundtrip"
                  : "Graceful Fallback"}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-300/30 bg-emerald-400/20 px-2.5 py-0.5 text-[11px] font-bold text-emerald-200">
                <Zap className="h-3 w-3" />
                Smart Batching {pt.smart_batching_enabled ? "ON" : "OFF"}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-nova-100 tabular-nums">
                {formatMs(combo.composite_sql_ms)} SQL ·{" "}
                {formatMs(combo.total_backend_ms)} total
              </span>
            </div>

            <h2 className="text-sm sm:text-base font-extrabold tracking-tight text-white">
              &ldquo;{combo.query}&rdquo;
              {combo.max_price_usd ? (
                <span className="ml-2 text-xs font-semibold text-coral-200">
                  (Budget &le; {formatUsd(combo.max_price_usd)})
                </span>
              ) : null}
            </h2>
            <p className="text-xs text-nova-100/90">
              <span className="font-semibold text-white">
                ai.if() predicate:
              </span>{" "}
              {combo.ai_filter_prompt}
            </p>
          </div>

          <div className="flex items-center gap-2">
            {combo.sql_executed && (
              <button
                type="button"
                onClick={() => setSqlExpanded((prev) => !prev)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/25 bg-white/10 px-3 py-1.5 text-xs font-bold text-white hover:bg-white/20 transition-colors"
              >
                <Code2 className="h-3.5 w-3.5" />
                <span>{sqlExpanded ? "Hide SQL" : "Inspect Composite SQL"}</span>
                {sqlExpanded ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
            )}
            <button
              type="button"
              onClick={onExitCombo}
              className="rounded-lg border border-white/20 px-2.5 py-1.5 text-xs font-semibold text-nova-100 hover:bg-white/10"
            >
              Standard Search
            </button>
          </div>
        </div>

        {/* 4-Pillar Execution Telemetry Strip */}
        <div className="mt-4 grid grid-cols-2 gap-2.5 lg:grid-cols-4">
          <div className="rounded-xl border border-white/15 bg-white/10 px-3 py-2">
            <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-nova-200">
              <Database className="h-3 w-3 text-cyan-300" />
              Pillar 1 · AI Search + OLTP
            </div>
            <div className="mt-1 text-xs font-bold text-white">
              ScaNN SQ8 + BM25 · {pt.ai_search_status} / {pt.oltp_live_stock_status}
            </div>
          </div>

          <div className="rounded-xl border border-white/15 bg-white/10 px-3 py-2">
            <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-nova-200">
              <Layers className="h-3 w-3 text-indigo-300" />
              Pillar 2 · Direct Iceberg
            </div>
            <div className="mt-1 text-xs font-bold text-white">
              {formatBytes(pt.iceberg_local_disk_bytes)} Local Disk ·{" "}
              {pt.direct_iceberg_status}
            </div>
          </div>

          <div className="rounded-xl border border-white/15 bg-white/10 px-3 py-2">
            <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-nova-200">
              <CheckCircle2 className="h-3 w-3 text-emerald-300" />
              Pillar 3 · ai.if() + ai.rank()
            </div>
            <div className="mt-1 text-xs font-bold text-white">
              {pt.ai_if_smart_batch_status} · {pt.ranker_model}
            </div>
          </div>

          <div className="rounded-xl border border-white/15 bg-white/10 px-3 py-2">
            <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wide text-nova-200">
              <Sparkles className="h-3 w-3 text-coral-300" />
              Pillar 4 · ai.agg_summarize()
            </div>
            <div className="mt-1 text-xs font-bold text-white">
              {combo.items.length} Winners Synthesized ({pt.ai_functions_model_id})
            </div>
          </div>
        </div>

        {/* Expandable Composite SQL Proof */}
        {sqlExpanded && combo.sql_executed && (
          <div className="mt-3 overflow-hidden rounded-xl border border-white/15 bg-[#070D14]">
            <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 font-mono text-[11px] text-cyan-300">
              <span>AlloyDB Express PG18 · Single Composite CTE Query</span>
              <span className="text-slate-400">
                Intent: {combo.intent} · Router {formatMs(combo.intent_router_ms)}
              </span>
            </div>
            <pre className="max-h-72 overflow-auto p-3 font-mono text-[11px] leading-relaxed text-slate-200 xray-scroll">
              {combo.sql_executed}
            </pre>
          </div>
        )}
      </div>
    </section>
  );
}
