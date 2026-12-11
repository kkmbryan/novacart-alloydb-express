"use client";

import React from "react";
import {
  FileSearch,
  Gauge,
  Scale,
  Target,
  Terminal,
  X,
} from "lucide-react";
import type {
  ChaosMode,
  CirMode,
  ExplainResponse,
  ExpressTelemetryResponse,
  FlashSaleResponse,
  ImageCirSearchResponse,
  LexicalMode,
  RecallRequest,
  RecallResponse,
  SmartBatchBenchmarkResponse,
  XRayTelemetry,
} from "@/lib/types";
import { ExpressTelemetryStrip } from "./xray/ExpressTelemetryStrip";
import { ControlsWaterfallTab } from "./xray/ControlsWaterfallTab";
import { ExplainPlanTab } from "./xray/ExplainPlanTab";
import { RecallBenchmarkTab } from "./xray/RecallBenchmarkTab";
import { GovernanceTab } from "./xray/GovernanceTab";

export type XRayTabId = "controls" | "explain" | "recall" | "governance";

export interface ArchitectXRayDrawerProps {
  open: boolean;
  onClose: () => void;
  activeTab: XRayTabId;
  onSelectTab: (tab: XRayTabId) => void;
  xray: XRayTelemetry | null;
  visualResponse: ImageCirSearchResponse | null;
  // Express Live Telemetry Strip & Governance
  expressTelemetry: ExpressTelemetryResponse | null;
  expressTelemetryLoading: boolean;
  expressTelemetryError: string | null;
  onRefreshExpressTelemetry: () => void;
  // Interactive Controls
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
  smartBatchResult: SmartBatchBenchmarkResponse | null;
  smartBatchLoading: boolean;
  smartBatchError: string | null;
  onRunSmartBatchBenchmark: () => void;
  searchBusy: boolean;
  // Tab 2: EXPLAIN
  explainResult: ExplainResponse | null;
  explainLoading: boolean;
  explainError: string | null;
  onRunExplain: () => void;
  // Tab 3: Recall
  recallResult: RecallResponse | null;
  recallLoading: boolean;
  recallError: string | null;
  onRunRecall: (params: RecallRequest) => void;
}

export function ArchitectXRayDrawer({
  open,
  onClose,
  activeTab,
  onSelectTab,
  xray,
  visualResponse,
  expressTelemetry,
  expressTelemetryLoading,
  expressTelemetryError,
  onRefreshExpressTelemetry,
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
  explainResult,
  explainLoading,
  explainError,
  onRunExplain,
  recallResult,
  recallLoading,
  recallError,
  onRunRecall,
}: ArchitectXRayDrawerProps) {
  if (!open) return null;

  const tabs: Array<{
    id: XRayTabId;
    label: string;
    icon: React.ReactNode;
  }> = [
    {
      id: "controls",
      label: "Waterfall",
      icon: <Gauge className="h-3.5 w-3.5" />,
    },
    {
      id: "explain",
      label: "EXPLAIN",
      icon: <FileSearch className="h-3.5 w-3.5" />,
    },
    {
      id: "recall",
      label: "Recall@50",
      icon: <Target className="h-3.5 w-3.5" />,
    },
    {
      id: "governance",
      label: "Governance",
      icon: <Scale className="h-3.5 w-3.5" />,
    },
  ];

  return (
    <aside
      data-testid="architect-xray-drawer"
      aria-label="Architect X-Ray Telemetry Console"
      className="flex w-full shrink-0 flex-col border-t border-slate-800 bg-[#0B1520] text-slate-100 shadow-2xl lg:sticky lg:top-[116px] lg:h-[calc(100vh-116px)] lg:w-[490px] lg:border-l lg:border-t-0 xl:w-[540px]"
    >
      {/* Drawer Header */}
      <div className="flex items-center justify-between border-b border-slate-800 bg-[#070D14] px-4 py-3">
        <div className="flex items-center gap-2.5">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-cyan-500/30 bg-cyan-500/15 text-cyan-300">
            <Terminal className="h-4 w-4" />
          </span>
          <div>
            <h2 className="text-xs font-extrabold tracking-wide text-white">
              Architect X-Ray Console
            </h2>
            <p className="font-mono text-[10px] text-slate-400">
              AlloyDB Express PG18 · Iceberg · Smart-Batched AI
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close Architect X-Ray Drawer"
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Always-Visible AlloyDB Express Live Telemetry Strip */}
      <ExpressTelemetryStrip
        telemetry={expressTelemetry}
        loading={expressTelemetryLoading}
        error={expressTelemetryError}
        onRefresh={onRefreshExpressTelemetry}
      />

      {/* 4 Dedicated Architect Tabs */}
      <div
        role="tablist"
        aria-label="Architect X-Ray Tabs"
        className="grid grid-cols-4 gap-1 border-b border-slate-800 bg-slate-950/60 p-1.5"
      >
        {tabs.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onSelectTab(tab.id)}
              className={`flex items-center justify-center gap-1 rounded-lg px-2 py-2 text-[11px] font-bold transition-all ${
                active
                  ? "bg-slate-800 text-cyan-300 shadow-sm ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
              }`}
            >
              {tab.icon}
              <span className="truncate">{tab.label}</span>
            </button>
          );
        })}
      </div>

      {/* Scrollable Tab Body */}
      <div className="flex-1 overflow-y-auto p-4 xray-scroll">
        {activeTab === "controls" && (
          <ControlsWaterfallTab
            xray={xray}
            visualResponse={visualResponse}
            lexicalMode={lexicalMode}
            onLexicalModeChange={onLexicalModeChange}
            alpha={alpha}
            onAlphaChange={onAlphaChange}
            gateEnabled={gateEnabled}
            onGateEnabledChange={onGateEnabledChange}
            selectiveGating={selectiveGating}
            onSelectiveGatingChange={onSelectiveGatingChange}
            cirMode={cirMode}
            onCirModeChange={onCirModeChange}
            chaosMode={chaosMode}
            onChaosModeChange={onChaosModeChange}
            onRunFlashSaleAction={onRunFlashSaleAction}
            flashSaleResult={flashSaleResult}
            flashSaleBusy={flashSaleBusy}
            smartBatchResult={smartBatchResult}
            smartBatchLoading={smartBatchLoading}
            smartBatchError={smartBatchError}
            onRunSmartBatchBenchmark={onRunSmartBatchBenchmark}
            searchBusy={searchBusy}
          />
        )}

        {activeTab === "explain" && (
          <ExplainPlanTab
            querySessionId={xray?.query_session_id ?? null}
            explainResult={explainResult}
            loading={explainLoading}
            error={explainError}
            onRunExplain={onRunExplain}
          />
        )}

        {activeTab === "recall" && (
          <RecallBenchmarkTab
            querySessionId={xray?.query_session_id ?? null}
            recallResult={recallResult}
            loading={recallLoading}
            error={recallError}
            onRunRecall={onRunRecall}
          />
        )}

        {activeTab === "governance" && (
          <GovernanceTab
            telemetry={expressTelemetry}
            loading={expressTelemetryLoading}
            error={expressTelemetryError}
            onRefresh={onRefreshExpressTelemetry}
          />
        )}
      </div>
    </aside>
  );
}
