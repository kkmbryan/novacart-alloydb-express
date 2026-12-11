"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileSearch,
  Loader2,
  Play,
  ShieldCheck,
} from "lucide-react";
import type { ExplainResponse } from "@/lib/types";
import { formatMs } from "@/lib/formatters";

export interface ExplainPlanTabProps {
  querySessionId: string | null;
  explainResult: ExplainResponse | null;
  loading: boolean;
  error: string | null;
  onRunExplain: () => void;
}

export function ExplainPlanTab({
  querySessionId,
  explainResult,
  loading,
  error,
  onRunExplain,
}: ExplainPlanTabProps) {
  const [showRawJson, setShowRawJson] = useState(false);

  return (
    <div data-testid="xray-explain-tab" className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-white">
              <FileSearch className="h-4 w-4 text-cyan-400" />
              <span>Live EXPLAIN (ANALYZE, BUFFERS)</span>
            </h3>
            <p className="text-[10px] text-slate-400">
              Verifies Unified gemini-embedding-2 (768-d Multimodal) ScaNN SQ8
              index scan, inline filter pushdown, buffer hit ratio &amp; STORAGE
              EXTERNAL.
            </p>
          </div>
          <button
            type="button"
            disabled={loading}
            onClick={onRunExplain}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-1.5 text-xs font-extrabold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            <span>{loading ? "Running..." : "Run EXPLAIN"}</span>
          </button>
        </div>

        {querySessionId && (
          <div className="font-mono text-[10px] text-slate-400">
            Session: <span className="text-slate-200">{querySessionId}</span>
          </div>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {explainResult && (
        <div className="space-y-3">
          {/* Verification Badges */}
          <div className="flex flex-wrap gap-1.5">
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                explainResult.scann_used
                  ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                  : "bg-amber-500/20 text-amber-300 border border-amber-500/40"
              }`}
            >
              <CheckCircle2 className="h-3 w-3" />
              ScaNN Scan: {explainResult.scann_used ? "VERIFIED" : "CHECK"}
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                explainResult.inline_filter_verified
                  ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/40"
                  : "bg-slate-800 text-slate-300"
              }`}
            >
              <ShieldCheck className="h-3 w-3" />
              Inline Filter:{" "}
              {explainResult.inline_filter_verified ? "PUSHED" : "UNFILTERED"}
            </span>
          </div>

          {/* Key Plan Metrics */}
          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-2.5">
              <span className="block text-[10px] text-slate-400">Planning</span>
              <strong className="font-mono text-xs text-white tabular-nums">
                {formatMs(explainResult.planning_time_ms)}
              </strong>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-2.5">
              <span className="block text-[10px] text-slate-400">Execution</span>
              <strong className="font-mono text-xs text-emerald-300 tabular-nums">
                {formatMs(explainResult.execution_time_ms)}
              </strong>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-2.5">
              <span className="block text-[10px] text-slate-400">Buffer Hit</span>
              <strong className="font-mono text-xs text-cyan-300 tabular-nums">
                {explainResult.buffer_hit_ratio_pct.toFixed(1)}%
              </strong>
            </div>
          </div>

          {/* Scan Nodes */}
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-3 space-y-1.5">
            <h4 className="text-[11px] font-bold text-slate-300">
              Active Scan Nodes
            </h4>
            <ul className="space-y-1 font-mono text-[10px] text-cyan-200">
              {explainResult.scan_nodes.map((node, i) => (
                <li key={i} className="rounded bg-slate-950 px-2 py-1">
                  {node}
                </li>
              ))}
            </ul>
          </div>

          {/* SQL Statement */}
          <div className="rounded-xl border border-slate-800 bg-slate-950 overflow-hidden">
            <div className="border-b border-slate-800 px-3 py-1.5 font-mono text-[10px] text-slate-400">
              Executed SQL ({explainResult.sql_variant})
            </div>
            <pre className="max-h-52 overflow-auto p-3 font-mono text-[10px] text-slate-200 xray-scroll">
              {explainResult.sql_text}
            </pre>
          </div>

          {/* Raw JSON Plan Toggle */}
          <div className="rounded-xl border border-slate-800 bg-slate-950 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowRawJson((prev) => !prev)}
              className="flex w-full items-center justify-between px-3 py-2 text-[11px] font-bold text-slate-300 hover:bg-slate-900"
            >
              <span>Raw EXPLAIN (FORMAT JSON)</span>
              {showRawJson ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
            {showRawJson && (
              <pre className="max-h-64 overflow-auto border-t border-slate-800 p-3 font-mono text-[10px] text-slate-300 xray-scroll">
                {JSON.stringify(explainResult.raw_plan_json, null, 2)}
              </pre>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
