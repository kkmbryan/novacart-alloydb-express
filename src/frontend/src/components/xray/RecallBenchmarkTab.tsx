"use client";

import React, { useState } from "react";
import { CheckCircle2, Loader2, Play, Target } from "lucide-react";
import type {
  RecallRequest,
  RecallResponse,
  RecallVectorColumn,
} from "@/lib/types";
import { formatMs } from "@/lib/formatters";

export interface RecallBenchmarkTabProps {
  querySessionId: string | null;
  recallResult: RecallResponse | null;
  loading: boolean;
  error: string | null;
  onRunRecall: (params: RecallRequest) => void;
}

export function RecallBenchmarkTab({
  querySessionId,
  recallResult,
  loading,
  error,
  onRunRecall,
}: RecallBenchmarkTabProps) {
  const [vectorColumn, setVectorColumn] = useState<RecallVectorColumn>(
    "multimodal_embedding"
  );
  const [numLeavesToSearch, setNumLeavesToSearch] = useState(25);
  const [preReorderNeighbors, setPreReorderNeighbors] = useState(250);

  const handleRun = () => {
    onRunRecall({
      query_session_id: querySessionId,
      vector_column: vectorColumn,
      top_k: 50,
      num_leaves_to_search: numLeavesToSearch,
      pre_reordering_num_neighbors: preReorderNeighbors,
    });
  };

  return (
    <div data-testid="xray-recall-tab" className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-white">
              <Target className="h-4 w-4 text-emerald-400" />
              <span>Native evaluate_query_recall()</span>
            </h3>
            <p className="text-[10px] text-slate-400">
              Benchmarks ScaNN SQ8 ANN against exact brute-force KNN on 10,000
              SKUs (Target Recall@50 &ge; 95%).
            </p>
          </div>
        </div>

        <div className="space-y-2 text-[11px]">
          <label className="block">
            <span className="mb-1 block font-semibold text-slate-300">
              Vector Column
            </span>
            <select
              value={vectorColumn}
              onChange={(e) =>
                setVectorColumn(e.target.value as RecallVectorColumn)
              }
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white"
            >
              <option value="multimodal_embedding">
                multimodal_embedding (Unified gemini-embedding-2 · Text &amp; CIR · 768-d)
              </option>
              <option value="image_embedding">
                image_embedding (Unified gemini-embedding-2 · Visual · 768-d)
              </option>
            </select>
          </label>

          <div className="grid grid-cols-2 gap-2">
            <label className="block">
              <span className="mb-1 block text-slate-400">
                num_leaves_to_search
              </span>
              <input
                type="number"
                min={1}
                max={100}
                value={numLeavesToSearch}
                onChange={(e) =>
                  setNumLeavesToSearch(Math.max(1, Number(e.target.value) || 25))
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-400">
                pre_reordering_neighbors
              </span>
              <input
                type="number"
                min={20}
                max={1000}
                value={preReorderNeighbors}
                onChange={(e) =>
                  setPreReorderNeighbors(
                    Math.max(20, Number(e.target.value) || 250)
                  )
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white"
              />
            </label>
          </div>
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={handleRun}
          className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-xs font-extrabold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
        >
          {loading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          <span>{loading ? "Benchmarking..." : "Run Recall@50 Audit"}</span>
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {recallResult && (
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <span className="block text-[10px] font-bold uppercase text-slate-400">
                Measured Recall@{recallResult.top_k}
              </span>
              <span className="text-2xl font-black text-emerald-300 font-mono tabular-nums">
                {recallResult.recall_pct.toFixed(1)}%
              </span>
            </div>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-extrabold ${
                recallResult.target_met
                  ? "bg-emerald-500/20 text-emerald-300 border border-emerald-400/40"
                  : "bg-amber-500/20 text-amber-300 border border-amber-400/40"
              }`}
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              {recallResult.target_met ? "PASS (>= 95%)" : "TUNE LEAVES"}
            </span>
          </div>

          <div className="grid grid-cols-3 gap-2 font-mono text-[10px]">
            <div className="rounded-lg bg-slate-950 p-2">
              <span className="block text-slate-400">ScaNN ANN</span>
              <strong className="text-cyan-300">
                {formatMs(recallResult.ann_execution_time_ms)}
              </strong>
            </div>
            <div className="rounded-lg bg-slate-950 p-2">
              <span className="block text-slate-400">Exact KNN</span>
              <strong className="text-slate-200">
                {formatMs(recallResult.ground_truth_execution_time_ms)}
              </strong>
            </div>
            <div className="rounded-lg bg-slate-950 p-2">
              <span className="block text-slate-400">Speedup</span>
              <strong className="text-emerald-300">
                {recallResult.speedup_x
                  ? `${recallResult.speedup_x.toFixed(1)}×`
                  : "—"}
              </strong>
            </div>
          </div>

          <p className="text-[10px] leading-relaxed text-slate-400">
            {recallResult.dba_best_practice_notice}
          </p>
        </div>
      )}
    </div>
  );
}
