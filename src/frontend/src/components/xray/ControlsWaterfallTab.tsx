"use client";

import React from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Flame,
  Gauge,
  Globe,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Zap,
} from "lucide-react";
import type {
  ChaosMode,
  CirMode,
  FlashSaleResponse,
  ImageCirSearchResponse,
  LexicalMode,
  SmartBatchBenchmarkResponse,
  XRayTelemetry,
} from "@/lib/types";
import { formatMs, formatUsd, formatUsdMicro } from "@/lib/formatters";

export interface ControlsWaterfallTabProps {
  xray: XRayTelemetry | null;
  visualResponse: ImageCirSearchResponse | null;
  lexicalMode: LexicalMode;
  onLexicalModeChange: (mode: LexicalMode) => void;
  alpha: number;
  onAlphaChange: (alpha: number) => void;
  gateEnabled: boolean;
  onGateEnabledChange: (enabled: boolean) => void;
  selectiveGating: boolean;
  onSelectiveGatingChange: (enabled: boolean) => void;
  cirMode: CirMode;
  onCirModeChange: (mode: CirMode) => void;
  chaosMode: ChaosMode;
  onChaosModeChange: (mode: ChaosMode) => void;
  onRunFlashSaleAction: (
    action: "stockout" | "restock_flash_sale" | "reset"
  ) => void;
  flashSaleResult: FlashSaleResponse | null;
  flashSaleBusy: boolean;
  // Smart Batching Live Benchmark
  smartBatchResult: SmartBatchBenchmarkResponse | null;
  smartBatchLoading: boolean;
  smartBatchError: string | null;
  onRunSmartBatchBenchmark: () => void;
  searchBusy: boolean;
}

export function ControlsWaterfallTab({
  xray,
  visualResponse,
  lexicalMode,
  onLexicalModeChange,
  alpha,
  onAlphaChange,
  gateEnabled,
  onGateEnabledChange,
  selectiveGating,
  onSelectiveGatingChange,
  cirMode,
  onCirModeChange,
  chaosMode,
  onChaosModeChange,
  onRunFlashSaleAction,
  flashSaleResult,
  flashSaleBusy,
  smartBatchResult,
  smartBatchLoading,
  smartBatchError,
  onRunSmartBatchBenchmark,
  searchBusy,
}: ControlsWaterfallTabProps) {
  const wf = xray?.waterfall_ms;
  const totalMs = Math.max(1, wf?.total_backend_ms ?? 1);

  const waterfallRows: Array<{
    label: string;
    ms: number;
    color: string;
    note?: string;
  }> = wf
    ? [
        {
          label: "Aho-Corasick Intent Router",
          ms: wf.intent_router_ms,
          color: "bg-cyan-400",
          note: "< 1 ms O(n)",
        },
        {
          label: "Embedding RTT (Unified gemini-embedding-2)",
          ms: wf.embedding_wan_rtt_ms,
          color: "bg-sky-400",
        },
        {
          label: "AlloyDB Hybrid SQL (ScaNN + Lexical)",
          ms: wf.alloydb_hybrid_sql_ms,
          color: "bg-emerald-400",
        },
        ...(wf.ai_if_ms && wf.ai_if_ms > 0
          ? [
              {
                label: `In-SQL ai.if() (${xray?.ai_filter?.smart_batching !== false ? "Smart Batched" : "Unbatched"})`,
                ms: wf.ai_if_ms,
                color: "bg-amber-400",
              },
            ]
          : []),
        {
          label: `In-SQL ai.rank() (${xray?.ai_rank_status ?? "—"})`,
          ms: wf.ai_rank_ms,
          color: "bg-coral-400",
        },
        {
          label: `Cache Layer (${xray?.cache_status ?? "MEMORY"})`,
          ms: wf.cache_ms,
          color: "bg-indigo-400",
        },
      ]
    : [];

  return (
    <div className="space-y-4">
      {/* 1. Segmented Latency Waterfall */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-extrabold text-white">
            <Gauge className="h-4 w-4 text-cyan-400" />
            <span>End-to-End Latency Waterfall</span>
          </div>
          {wf && (
            <span className="font-mono text-xs font-extrabold text-cyan-300 tabular-nums">
              {formatMs(wf.total_backend_ms)} total
            </span>
          )}
        </div>

        {wf ? (
          <>
            <div className="space-y-2">
              {waterfallRows.map((row) => {
                const widthPct = Math.min(
                  100,
                  Math.max(2, (row.ms / totalMs) * 100)
                );
                return (
                  <div key={row.label} className="space-y-1">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-slate-300 truncate pr-2">
                        {row.label}
                      </span>
                      <span className="font-mono font-bold text-white tabular-nums shrink-0">
                        {formatMs(row.ms)}
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className={`h-full rounded-full ${row.color}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="grid grid-cols-3 gap-2 border-t border-slate-800 pt-2.5 font-mono text-[10px]">
              <div>
                <span className="block text-slate-400">Pure DB + Cache</span>
                <strong className="text-emerald-300">
                  {formatMs(wf.pure_db_and_cache_ms)}
                </strong>
              </div>
              <div>
                <span className="block text-slate-400">External AI WAN</span>
                <strong className="text-sky-300">
                  {formatMs(wf.external_ai_wan_ms)}
                </strong>
              </div>
              <div>
                <span className="block text-slate-400">Est. ai.rank Cost</span>
                <strong className="text-coral-300">
                  {formatUsdMicro(xray?.ai_rank_estimated_cost_usd)}
                </strong>
              </div>
            </div>
          </>
        ) : (
          <p className="text-xs text-slate-400">
            Run any search or demo preset to populate live waterfall telemetry.
          </p>
        )}
      </div>

      {/* 2. Smart Batching Live Benchmark Card (UC-04: ai.if ON vs OFF) */}
      <div
        data-testid="smart-batch-benchmark-card"
        className="rounded-xl border border-emerald-500/30 bg-gradient-to-br from-emerald-950/40 to-slate-900 p-3.5 space-y-3"
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-emerald-300">
              <Zap className="h-4 w-4" />
              <span>Smart Batching Live Benchmark (ai.if)</span>
            </h3>
            <p className="mt-0.5 text-[10px] text-slate-400">
              Compares{" "}
              <code className="font-mono text-slate-200">
                enable_ai_function_acceleration = OFF vs ON
              </code>{" "}
              on identical Top-K candidates.
            </p>
          </div>
          <button
            type="button"
            data-testid="xray-run-smart-batch-btn"
            disabled={smartBatchLoading}
            onClick={onRunSmartBatchBenchmark}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-1.5 text-[11px] font-extrabold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            {smartBatchLoading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            <span>{smartBatchLoading ? "Running..." : "Run A/B"}</span>
          </button>
        </div>

        {smartBatchError && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-2.5 py-2 text-[11px] text-rose-200">
            {smartBatchError}
          </div>
        )}

        {smartBatchResult && (
          <div
            data-testid="smart-batch-benchmark-results"
            className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/70 p-3"
          >
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold text-slate-300">
                {smartBatchResult.candidate_count} candidates ·{" "}
                {smartBatchResult.passed_count_batched} passed
              </span>
              <span className="rounded-full border border-emerald-400/40 bg-emerald-500/20 px-2.5 py-0.5 font-mono text-xs font-black text-emerald-300 tabular-nums">
                {(smartBatchResult.speedup_ratio ?? 1).toFixed(1)}× Faster
              </span>
            </div>

            {/* Horizontal Bar Comparison */}
            <div className="space-y-2">
              <div>
                <div className="flex justify-between font-mono text-[10px]">
                  <span className="text-amber-300">
                    Smart Batching OFF (
                    {smartBatchResult.estimated_rpc_calls_unbatched} RPCs)
                  </span>
                  <span className="font-bold text-white tabular-nums">
                    {formatMs(smartBatchResult.unbatched_ms)}
                  </span>
                </div>
                <div className="mt-1 h-2 w-full rounded-full bg-slate-800">
                  <div className="h-full w-full rounded-full bg-amber-500/80" />
                </div>
              </div>

              <div>
                <div className="flex justify-between font-mono text-[10px]">
                  <span className="text-emerald-300">
                    Smart Batching ON (
                    {smartBatchResult.estimated_rpc_calls_batched} RPCs · Saved{" "}
                    {Math.max(
                      0,
                      smartBatchResult.estimated_rpc_calls_unbatched -
                        smartBatchResult.estimated_rpc_calls_batched
                    )}
                    )
                  </span>
                  <span className="font-bold text-emerald-300 tabular-nums">
                    {formatMs(smartBatchResult.batched_ms)}
                  </span>
                </div>
                <div className="mt-1 h-2 w-full rounded-full bg-slate-800">
                  <div
                    className="h-full rounded-full bg-emerald-400"
                    style={{
                      width: `${Math.max(
                        8,
                        Math.min(
                          100,
                          (smartBatchResult.batched_ms /
                            Math.max(1, smartBatchResult.unbatched_ms)) *
                            100
                        )
                      )}%`,
                    }}
                  />
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* 3. Live Architecture Controls (Unified Embedding Status, Lexical BM25 vs GA, Business Fusion, CIR) */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-3.5">
        <div className="flex items-center gap-1.5 text-xs font-extrabold text-white">
          <Sliders className="h-4 w-4 text-cyan-400" />
          <span>Live Search &amp; Ranking Controls</span>
        </div>

        {/* Unified Single-Model Embedding Status Card */}
        <div
          data-testid="unified-embedding-card"
          className="rounded-lg border border-cyan-500/35 bg-cyan-950/35 px-3 py-2.5 space-y-1"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-extrabold text-cyan-200">
              <Globe className="h-3.5 w-3.5 text-cyan-400" />
              <span>Unified gemini-embedding-2</span>
            </span>
            <span className="rounded-full border border-cyan-400/30 bg-cyan-500/15 px-2 py-0.5 font-mono text-[9px] font-bold text-cyan-200">
              768-d Multimodal
            </span>
          </div>
          <p className="text-[10px] text-slate-300">
            Unified gemini-embedding-2 (768-d Multimodal — Text, Visual &amp;
            CIR in One Vector Space)
          </p>
        </div>

        {/* Lexical Toggle: pg_textsearch BM25 vs [GA] tsvector + pg_trgm */}
        <div className="space-y-1.5">
          <span className="block text-[11px] font-semibold text-slate-300">
            Lexical Retrieval Track
          </span>
          <div className="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              disabled={searchBusy}
              onClick={() => onLexicalModeChange("bm25")}
              className={`rounded-lg border px-2.5 py-1.5 text-left text-[11px] font-bold transition-all ${
                lexicalMode === "bm25"
                  ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                  : "border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200"
              }`}
            >
              <div>pg_textsearch BM25</div>
              <div className="font-mono text-[9px] font-normal opacity-80">
                &apos;english&apos; IDF scoring
              </div>
            </button>
            <button
              type="button"
              disabled={searchBusy}
              onClick={() => onLexicalModeChange("ga")}
              className={`rounded-lg border px-2.5 py-1.5 text-left text-[11px] font-bold transition-all ${
                lexicalMode === "ga"
                  ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                  : "border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200"
              }`}
            >
              <div>[GA] tsvector + pg_trgm</div>
              <div className="font-mono text-[9px] font-normal opacity-80">
                Trigram typo recovery
              </div>
            </button>
          </div>
        </div>

        {/* Business Fusion Alpha + Floor Gate + Selective Gating */}
        <div className="space-y-2 border-t border-slate-800 pt-2.5">
          <div className="flex items-center justify-between text-[11px]">
            <span className="font-semibold text-slate-300">
              Business Fusion Weight (α)
            </span>
            <span className="font-mono font-bold text-cyan-300 tabular-nums">
              α = {alpha.toFixed(2)}
            </span>
          </div>
          <input
            type="range"
            min={0}
            max={0.3}
            step={0.05}
            value={alpha}
            onChange={(e) => onAlphaChange(Number(e.target.value))}
            aria-label="Business fusion alpha weight"
            className="w-full accent-cyan-400"
          />

          <div className="flex flex-wrap gap-3 pt-1">
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
              <input
                type="checkbox"
                checked={gateEnabled}
                onChange={(e) => onGateEnabledChange(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400"
              />
              <span>Relevance Floor Gate</span>
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
              <input
                type="checkbox"
                checked={selectiveGating}
                onChange={(e) => onSelectiveGatingChange(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-cyan-400"
              />
              <span>Selective ai.rank() Gating</span>
            </label>
          </div>
        </div>

        {/* Dual-Track vs Pure Vector CIR Toggle */}
        <div className="flex items-center justify-between gap-2 border-t border-slate-800 pt-2.5 text-[11px]">
          <span className="font-semibold text-slate-300 flex items-center gap-1">
            <Layers className="h-3.5 w-3.5 text-indigo-400" />
            Visual CIR Strategy
          </span>
          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[10px] font-bold">
            <button
              type="button"
              onClick={() => onCirModeChange("dual_track")}
              className={`rounded px-2 py-1 ${
                cirMode === "dual_track"
                  ? "bg-indigo-500 text-white"
                  : "text-slate-400"
              }`}
            >
              Dual-Track
            </button>
            <button
              type="button"
              onClick={() => onCirModeChange("pure_vector")}
              className={`rounded px-2 py-1 ${
                cirMode === "pure_vector"
                  ? "bg-indigo-500 text-white"
                  : "text-slate-400"
              }`}
            >
              Pure Vector
            </button>
          </div>
        </div>
      </div>

      {/* Visual CIR Telemetry Snapshot (when visual search active) */}
      {visualResponse && (
        <div className="rounded-xl border border-indigo-500/30 bg-indigo-950/30 p-3.5 space-y-2 text-[11px]">
          <div className="flex items-center justify-between font-bold text-indigo-200">
            <span>Visual Centroid Routing ({visualResponse.centroid_routing.tier})</span>
            <span className="font-mono text-cyan-300">
              {formatMs(visualResponse.centroid_routing.centroid_query_ms)}
            </span>
          </div>
          <div className="text-slate-300">
            Top-1 Confidence:{" "}
            <strong className="font-mono text-white">
              {(visualResponse.centroid_routing.p_top1 * 100).toFixed(1)}%
            </strong>{" "}
            · Color+Price Compliance:{" "}
            <strong className="font-mono text-emerald-300">
              {visualResponse.color_price_accuracy.combined_pass_pct !== null
                ? `${visualResponse.color_price_accuracy.combined_pass_pct.toFixed(0)}%`
                : "N/A"}
            </strong>
          </div>
        </div>
      )}

      {/* 4. Live OMS Flash-Sale HOT Update Mutator (UC-11) */}
      <div
        data-testid="xray-hot-update-card"
        className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-2.5"
      >
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-white">
            <Flame className="h-4 w-4 text-[#D96B27]" />
            <span>Flash-Sale HOT Update Isolation (UC-11)</span>
          </h3>
          <span className="font-mono text-[10px] text-slate-400">
            SKU #9843211
          </span>
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          <button
            type="button"
            disabled={flashSaleBusy}
            onClick={() => onRunFlashSaleAction("restock_flash_sale")}
            className="rounded-lg bg-[#D96B27] px-2 py-1.5 text-[11px] font-bold text-white hover:bg-[#c0581b] disabled:opacity-50"
          >
            Flash Deal
          </button>
          <button
            type="button"
            disabled={flashSaleBusy}
            onClick={() => onRunFlashSaleAction("stockout")}
            className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-2 py-1.5 text-[11px] font-bold text-rose-200 hover:bg-rose-500/25 disabled:opacity-50"
          >
            Stockout
          </button>
          <button
            type="button"
            disabled={flashSaleBusy}
            onClick={() => onRunFlashSaleAction("reset")}
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-[11px] font-bold text-slate-300 hover:bg-slate-800 disabled:opacity-50"
          >
            <RefreshCw className="h-3 w-3" />
            Reset
          </button>
        </div>

        {flashSaleResult && (
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-950/30 p-2.5 font-mono text-[10px] space-y-1">
            <div className="flex items-center justify-between text-emerald-300">
              <span className="inline-flex items-center gap-1 font-bold">
                <CheckCircle2 className="h-3 w-3" />
                product_live_signals HOT Δ: +
                {flashSaleResult.product_live_signals_stats.delta_hot_upd}
              </span>
              <span>{formatMs(flashSaleResult.update_latency_ms)}</span>
            </div>
            <div className="flex items-center justify-between text-cyan-300">
              <span>
                product_vectors writes Δ:{" "}
                <strong>{flashSaleResult.product_vectors_stats.delta_tup_upd}</strong>{" "}
                (Zero ScaNN Churn)
              </span>
              <span>{formatUsd(flashSaleResult.updated_signal.price_usd)}</span>
            </div>
          </div>
        )}
      </div>

      {/* 5. 429 / 500ms Chaos Circuit Breaker (UC-05) */}
      <div
        data-testid="xray-chaos-card"
        className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5 space-y-2.5"
      >
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-1.5 text-xs font-extrabold text-white">
            <ShieldAlert className="h-4 w-4 text-amber-400" />
            <span>429 / Timeout Circuit Breaker (UC-05)</span>
          </h3>
          <span
            className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-bold ${
              xray?.circuit_breaker_state === "OPEN"
                ? "bg-amber-500/20 text-amber-300"
                : "bg-emerald-500/20 text-emerald-300"
            }`}
          >
            CB: {xray?.circuit_breaker_state ?? "CLOSED"}
          </span>
        </div>

        <div className="grid grid-cols-3 gap-1.5">
          {(
            [
              { id: "normal", label: "Normal" },
              { id: "429", label: "Inject 429" },
              { id: "timeout_500ms", label: "500ms Timeout" },
            ] as const
          ).map((mode) => (
            <button
              key={mode.id}
              type="button"
              onClick={() => onChaosModeChange(mode.id)}
              className={`rounded-lg border px-2 py-1.5 text-[11px] font-bold transition-colors ${
                chaosMode === mode.id
                  ? mode.id === "normal"
                    ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                    : "border-amber-400 bg-amber-500/20 text-amber-200"
                  : "border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200"
              }`}
            >
              {mode.label}
            </button>
          ))}
        </div>

        {chaosMode !== "normal" && (
          <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-950/30 p-2 text-[10px] text-amber-200">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>
              Chaos fault active ({chaosMode}). Backend trips circuit breaker in
              &lt;200 ms and serves deterministic Hybrid RRF with 0% HTTP 5xx.
            </span>
          </div>
        )}

        {xray?.sql_summary && (
          <div className="border-t border-slate-800 pt-2">
            <div className="mb-1 flex items-center gap-1 text-[10px] font-bold text-slate-400">
              <Cpu className="h-3 w-3 text-cyan-400" />
              Last SQL Fingerprint
            </div>
            <div className="rounded-lg bg-slate-950 p-2 font-mono text-[10px] text-slate-300 break-words">
              {xray.sql_summary}
            </div>
          </div>
        )}

        {xray?.governance_alert && (
          <div className="flex items-center gap-1.5 text-[10px] text-amber-300">
            <Activity className="h-3 w-3" />
            <span>{xray.governance_alert}</span>
          </div>
        )}
      </div>
    </div>
  );
}
