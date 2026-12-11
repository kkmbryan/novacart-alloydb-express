"use client";

import React from "react";
import {
  Camera,
  Flame,
  Layers,
  Search,
  Sparkles,
  Zap,
} from "lucide-react";

export interface DemoPresetAction {
  id: string;
  pillar: "combo" | "search" | "ai_functions" | "iceberg";
  label: string;
  sublabel: string;
}

export interface DemoScenariosBarProps {
  activePresetId: string | null;
  busy: boolean;
  onRunBestCombo: () => void;
  onRunSearchPreset: (preset: {
    id: string;
    query: string;
    lexicalMode?: "bm25" | "ga";
    l1CategoryId?: number | null;
    maxPriceUsd?: number | null;
    aiIfPredicate?: string;
  }) => void;
  onRunVisualCirPreset: () => void;
  onRunSmartBatchBenchmark: () => void;
  onOpenLakehouseRadar: () => void;
}

export function DemoScenariosBar({
  activePresetId,
  busy,
  onRunBestCombo,
  onRunSearchPreset,
  onRunVisualCirPreset,
  onRunSmartBatchBenchmark,
  onOpenLakehouseRadar,
}: DemoScenariosBarProps) {
  return (
    <section
      data-testid="demo-scenarios-bar"
      aria-label="1-Click Hackathon Pillar Showcase"
      className="border-b border-[#DFE6EA] bg-white"
    >
      <div className="mx-auto flex max-w-[1920px] items-center gap-2 overflow-x-auto px-4 py-2.5 strip-scroll lg:px-6">
        <span className="shrink-0 text-[11px] font-extrabold uppercase tracking-wider text-slate-400">
          4-Pillar Quick Demos:
        </span>

        {/* 1. HERO BEST COMBO CTA */}
        <button
          type="button"
          data-testid="preset-best-combo"
          disabled={busy}
          onClick={onRunBestCombo}
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-extrabold transition-all shadow-sm ${
            activePresetId === "best-combo"
              ? "bg-gradient-to-r from-[#D96B27] to-[#0F5C6E] text-white ring-2 ring-coral-300"
              : "bg-gradient-to-r from-[#D96B27] to-[#e27a34] text-white hover:from-[#c0581b] hover:to-[#d96b27]"
          } disabled:opacity-60`}
        >
          <Flame className="h-3.5 w-3.5" />
          <span>Ultimate Best Combo</span>
          <span className="rounded-full bg-white/20 px-1.5 py-0.5 text-[10px] font-bold">
            1 SQL · 4 Pillars
          </span>
        </button>

        <div className="h-4 w-px shrink-0 bg-slate-200" />

        {/* 2. AI SEARCH PRESETS */}
        <button
          type="button"
          data-testid="preset-dyson-v15"
          disabled={busy}
          onClick={() =>
            onRunSearchPreset({
              id: "dyson-v15",
              query: "Dyson V15",
              lexicalMode: "bm25",
            })
          }
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all ${
            activePresetId === "dyson-v15"
              ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A]"
              : "border-[#DFE6EA] bg-[#F7FAFB] text-slate-700 hover:border-nova-300 hover:bg-nova-50/60"
          }`}
        >
          <Search className="h-3 w-3 text-[#0F5C6E]" />
          <span>Dyson V15</span>
          <span className="text-[10px] text-slate-400">Exact / Skip ai.rank</span>
        </button>

        <button
          type="button"
          data-testid="preset-dehumidifier"
          disabled={busy}
          onClick={() =>
            onRunSearchPreset({
              id: "dehumidifier-nl",
              query: "quiet energy saving dehumidifier for small apartment",
              lexicalMode: "bm25",
            })
          }
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all ${
            activePresetId === "dehumidifier-nl"
              ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A]"
              : "border-[#DFE6EA] bg-[#F7FAFB] text-slate-700 hover:border-nova-300 hover:bg-nova-50/60"
          }`}
        >
          <Sparkles className="h-3 w-3 text-[#0F5C6E]" />
          <span>Quiet Dehumidifier</span>
          <span className="text-[10px] text-slate-400">Pain-Point + BM25</span>
        </button>

        <button
          type="button"
          data-testid="preset-nike-shoes"
          disabled={busy}
          onClick={() =>
            onRunSearchPreset({
              id: "nike-shoes",
              query: "Nike running shoes",
              lexicalMode: "bm25",
              l1CategoryId: 30,
            })
          }
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all ${
            activePresetId === "nike-shoes"
              ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A]"
              : "border-[#DFE6EA] bg-[#F7FAFB] text-slate-700 hover:border-nova-300 hover:bg-nova-50/60"
          }`}
        >
          <Search className="h-3 w-3 text-[#0F5C6E]" />
          <span>Nike Running Shoes</span>
          <span className="text-[10px] text-slate-400">ScaNN Inline Filter</span>
        </button>

        <button
          type="button"
          data-testid="preset-visual-cir"
          disabled={busy}
          onClick={onRunVisualCirPreset}
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all ${
            activePresetId === "visual-cir"
              ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A]"
              : "border-[#DFE6EA] bg-[#F7FAFB] text-slate-700 hover:border-nova-300 hover:bg-nova-50/60"
          }`}
        >
          <Camera className="h-3 w-3 text-[#0F5C6E]" />
          <span>Visual CIR: Sneaker → Red &lt;$100</span>
        </button>

        <div className="h-4 w-px shrink-0 bg-slate-200" />

        {/* 3. AI FUNCTIONS PRESET */}
        <button
          type="button"
          data-testid="preset-smart-batch-benchmark"
          disabled={busy}
          onClick={onRunSmartBatchBenchmark}
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all ${
            activePresetId === "smart-batch"
              ? "border-emerald-600 bg-emerald-50 text-emerald-900"
              : "border-emerald-200 bg-emerald-50/60 text-emerald-800 hover:bg-emerald-100/70"
          }`}
        >
          <Zap className="h-3 w-3 text-emerald-600" />
          <span>Smart Batching Benchmark (ai.if ON vs OFF)</span>
        </button>

        {/* 4. DIRECT ICEBERG PRESET */}
        <button
          type="button"
          data-testid="preset-lakehouse-radar"
          disabled={busy}
          onClick={onOpenLakehouseRadar}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50/60 px-3 py-1.5 text-xs font-semibold text-indigo-800 hover:bg-indigo-100/70 transition-all"
        >
          <Layers className="h-3 w-3 text-indigo-600" />
          <span>Open Lakehouse Radar</span>
        </button>
      </div>
    </section>
  );
}
