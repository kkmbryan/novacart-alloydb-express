"use client";

import React, { useRef, useState } from "react";
import {
  Camera,
  Cpu,
  Database,
  Layers,
  LogOut,
  Search,
  Sparkles,
  Store,
  Terminal,
  User,
  Wand2,
  X,
  Zap,
} from "lucide-react";
import type { WorkspaceTab } from "@/lib/types";
import { normalizeSmartQuotes } from "@/lib/formatters";

export interface TopNavHeaderProps {
  activeTab: WorkspaceTab;
  onSelectTab: (tab: WorkspaceTab) => void;
  query: string;
  onQueryChange: (val: string) => void;
  onSubmitSearch: (overrideQuery?: string) => void;
  aiIfPredicate: string;
  onAiIfPredicateChange: (val: string) => void;
  smartBatching: boolean;
  onSmartBatchingChange: (enabled: boolean) => void;
  visualPanelOpen: boolean;
  onToggleVisualPanel: () => void;
  xrayOpen: boolean;
  onToggleXRay: () => void;
  loading: boolean;
  totalSkus: number;
  authMode?: "iap" | "app_login";
  authUsername?: string | null;
  onLogout?: () => void;
  loggingOut?: boolean;
}

const AI_IF_SUGGESTIONS = [
  "Quiet enough for a nursery",
  "TSA carry-on compliant",
  "Gift-ready under $100",
  "Dorm-safe with no open coils",
];

export function TopNavHeader({
  activeTab,
  onSelectTab,
  query,
  onQueryChange,
  onSubmitSearch,
  aiIfPredicate,
  onAiIfPredicateChange,
  smartBatching,
  onSmartBatchingChange,
  visualPanelOpen,
  onToggleVisualPanel,
  xrayOpen,
  onToggleXRay,
  loading,
  totalSkus,
  authMode = "iap",
  authUsername = null,
  onLogout,
  loggingOut = false,
}: TopNavHeaderProps) {
  const isComposingRef = useRef(false);
  const [showSemanticBar, setShowSemanticBar] = useState(
    Boolean(aiIfPredicate.trim())
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (isComposingRef.current) return;
    const normalized = normalizeSmartQuotes(query);
    if (normalized !== query) {
      onQueryChange(normalized);
    }
    if (activeTab !== "storefront") {
      onSelectTab("storefront");
    }
    onSubmitSearch(normalized);
  };

  const handleApplySuggestion = (suggestion: string) => {
    onAiIfPredicateChange(suggestion);
    setShowSemanticBar(true);
  };

  const formattedTotalSkus = (totalSkus || 10000).toLocaleString("en-US");

  return (
    <header className="sticky top-0 z-30 border-b border-nova-900/30 bg-[#0B3F4A] text-white shadow-md">
      {/* Row 1: Wordmark + AlloyDB Express Pill + 4 Workspace Controls */}
      <div className="mx-auto flex max-w-[1920px] flex-wrap items-center justify-between gap-3 px-4 py-2.5 lg:px-6">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={() => onSelectTab("storefront")}
            className="flex items-center gap-2.5 text-left group shrink-0"
          >
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-white/12 border border-white/20 text-base font-black tracking-tight text-white shadow-inner group-hover:bg-white/20 transition-colors">
              N
              <span className="ml-0.5 h-1.5 w-1.5 rounded-full bg-[#D96B27]" />
            </span>
            <div className="flex flex-col leading-tight">
              <span className="text-lg font-extrabold tracking-tight text-white">
                NovaCart
              </span>
              <span className="text-[10px] font-medium text-nova-200 tracking-wide uppercase">
                AI-Native Commerce
              </span>
            </div>
          </button>

          <span
            data-testid="express-header-badge"
            className="hidden xl:inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/10 px-3 py-1 text-[11px] font-semibold text-nova-50 backdrop-blur-sm"
          >
            <Database className="h-3.5 w-3.5 text-emerald-300" />
            <span>
              AlloyDB Express · PG18 · {formattedTotalSkus} SKUs ·{" "}
              <strong className="text-emerald-300 font-bold">$0/hr Idle</strong>
            </span>
          </span>
        </div>

        {/* 4 Primary Workspace Controls */}
        <nav
          aria-label="NovaCart Workspaces"
          className="flex flex-wrap items-center gap-1.5"
        >
          <button
            type="button"
            onClick={() => onSelectTab("storefront")}
            aria-current={activeTab === "storefront" ? "page" : undefined}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all ${
              activeTab === "storefront"
                ? "bg-white text-[#0B3F4A] shadow-sm"
                : "text-nova-100 hover:bg-white/10 hover:text-white"
            }`}
          >
            <Store className="h-3.5 w-3.5" />
            <span>Storefront &amp; Combo Search</span>
          </button>

          <button
            type="button"
            onClick={() => onSelectTab("radar")}
            aria-current={activeTab === "radar" ? "page" : undefined}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all ${
              activeTab === "radar"
                ? "bg-white text-[#0B3F4A] shadow-sm"
                : "text-nova-100 hover:bg-white/10 hover:text-white"
            }`}
          >
            <Layers className="h-3.5 w-3.5" />
            <span>Lakehouse Radar</span>
          </button>

          <button
            type="button"
            onClick={() => onSelectTab("studio")}
            aria-current={activeTab === "studio" ? "page" : undefined}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-all ${
              activeTab === "studio"
                ? "bg-white text-[#0B3F4A] shadow-sm"
                : "text-nova-100 hover:bg-white/10 hover:text-white"
            }`}
          >
            <Wand2 className="h-3.5 w-3.5" />
            <span>AI Catalog Studio</span>
          </button>

          <div className="mx-1 hidden h-5 w-px bg-white/15 sm:block" />

          <button
            type="button"
            data-testid="toggle-xray-btn"
            onClick={onToggleXRay}
            aria-pressed={xrayOpen}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-bold transition-all ${
              xrayOpen
                ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-100 shadow-sm"
                : "border-white/20 bg-[#0F5C6E] text-white hover:bg-nova-500"
            }`}
          >
            <Terminal className="h-3.5 w-3.5 text-cyan-300" />
            <span>Architect X-Ray</span>
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                xrayOpen ? "bg-emerald-400 animate-pulse" : "bg-white/40"
              }`}
            />
          </button>

          {authMode === "app_login" && authUsername && onLogout && (
            <div className="ml-1 flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/10 px-2.5 py-1 text-[11px]">
              <User className="h-3 w-3 text-nova-200" />
              <span className="max-w-[100px] truncate font-semibold text-white">
                {authUsername}
              </span>
              <button
                type="button"
                onClick={onLogout}
                disabled={loggingOut}
                title="Sign out"
                className="ml-1 rounded p-0.5 text-nova-200 hover:bg-white/15 hover:text-white disabled:opacity-50"
              >
                <LogOut className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </nav>
      </div>

      {/* Row 2: Smart Search Bar + Visual CIR Camera + Optional AI Semantic Filter (ai.if) */}
      <div className="border-t border-white/10 bg-[#0F5C6E]/95">
        <div className="mx-auto max-w-[1920px] px-4 py-2.5 lg:px-6">
          <form
            onSubmit={handleSubmit}
            className="flex flex-wrap items-center gap-2"
          >
            <div className="relative flex min-w-[260px] flex-1 items-center rounded-xl bg-white shadow-sm ring-1 ring-black/5 focus-within:ring-2 focus-within:ring-[#D96B27]">
              <Search className="ml-3.5 h-4 w-4 shrink-0 text-slate-400" />
              <input
                type="text"
                value={query}
                onChange={(e) => onQueryChange(e.target.value)}
                onCompositionStart={() => {
                  isComposingRef.current = true;
                }}
                onCompositionEnd={() => {
                  isComposingRef.current = false;
                }}
                placeholder="Search 10,000 SKUs with hybrid ScaNN + BM25 (e.g. 'quiet espresso machine under $400', 'Dyson V15')..."
                aria-label="Search NovaCart catalog"
                className="w-full bg-transparent px-3 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => onQueryChange("")}
                  aria-label="Clear search query"
                  className="mr-1 rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                >
                  <X className="h-4 w-4" />
                </button>
              )}

              {/* Camera Icon: Visual Search & Dual-Track CIR */}
              <button
                type="button"
                data-testid="visual-cir-toggle-btn"
                onClick={() => {
                  if (activeTab !== "storefront") {
                    onSelectTab("storefront");
                  }
                  onToggleVisualPanel();
                }}
                title="Visual Search & Dual-Track Composed Image Retrieval (CIR)"
                aria-pressed={visualPanelOpen}
                className={`mr-1.5 inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                  visualPanelOpen
                    ? "bg-nova-100 text-[#0B3F4A] ring-1 ring-nova-300"
                    : "text-slate-600 hover:bg-slate-100 hover:text-[#0B3F4A]"
                }`}
              >
                <Camera className="h-4 w-4" />
                <span className="hidden sm:inline">Visual CIR</span>
              </button>

              {/* Toggle AI Semantic Filter pill */}
              <button
                type="button"
                data-testid="toggle-ai-if-btn"
                onClick={() => setShowSemanticBar((prev) => !prev)}
                aria-expanded={showSemanticBar}
                className={`mr-1.5 inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                  showSemanticBar || aiIfPredicate.trim()
                    ? "bg-coral-50 text-coral-700 ring-1 ring-coral-200"
                    : "text-slate-600 hover:bg-slate-100 hover:text-[#0B3F4A]"
                }`}
                title="Add in-SQL ai.if() natural-language semantic filter"
              >
                <Sparkles className="h-3.5 w-3.5 text-[#D96B27]" />
                <span className="hidden md:inline">ai.if() Filter</span>
                {aiIfPredicate.trim() && (
                  <span className="h-1.5 w-1.5 rounded-full bg-[#D96B27]" />
                )}
              </button>

              <button
                type="submit"
                disabled={loading}
                className="mr-1.5 inline-flex items-center gap-1.5 rounded-lg bg-[#D96B27] px-4 py-1.5 text-xs font-bold text-white shadow-sm hover:bg-[#c0581b] disabled:opacity-60 transition-colors"
              >
                <span>{loading ? "Searching..." : "Search"}</span>
              </button>
            </div>

            {/* Smart Batching Live Toggle Chip */}
            <button
              type="button"
              data-testid="smart-batching-toggle-chip"
              onClick={() => onSmartBatchingChange(!smartBatching)}
              aria-pressed={smartBatching}
              title="Toggle AlloyDB AI Function Smart Batching (enable_ai_function_acceleration)"
              className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-bold transition-all shrink-0 ${
                smartBatching
                  ? "border-emerald-400/50 bg-emerald-500/15 text-emerald-100"
                  : "border-amber-400/50 bg-amber-500/15 text-amber-100"
              }`}
            >
              <Zap
                className={`h-3.5 w-3.5 ${
                  smartBatching ? "text-emerald-300" : "text-amber-300"
                }`}
              />
              <span>Smart Batching: {smartBatching ? "ON" : "OFF"}</span>
            </button>
          </form>

          {/* Expandable AI Semantic Filter (ai.if) Natural-Language Constraint Row */}
          {(showSemanticBar || aiIfPredicate.trim()) && (
            <div
              data-testid="ai-semantic-filter-bar"
              className="mt-2 flex flex-wrap items-center gap-2 rounded-xl border border-white/15 bg-[#0B3F4A]/90 px-3 py-2"
            >
              <div className="flex items-center gap-1.5 text-[11px] font-bold text-coral-200 shrink-0">
                <Cpu className="h-3.5 w-3.5 text-[#D96B27]" />
                <span>In-SQL ai.if() Constraint:</span>
              </div>

              <div className="relative flex min-w-[240px] flex-1 items-center">
                <input
                  type="text"
                  value={aiIfPredicate}
                  onChange={(e) => onAiIfPredicateChange(e.target.value)}
                  placeholder="Optional natural-language boolean filter (e.g., 'Quiet enough for a nursery' or 'TSA carry-on compliant')"
                  aria-label="AI Semantic Filter predicate"
                  className="w-full rounded-lg border border-white/20 bg-white/10 px-3 py-1 text-xs text-white placeholder:text-nova-200/70 focus:border-coral-400 focus:outline-none focus:ring-2 focus:ring-coral-400/30"
                />
                {aiIfPredicate && (
                  <button
                    type="button"
                    onClick={() => onAiIfPredicateChange("")}
                    aria-label="Clear AI semantic filter"
                    className="absolute right-2 rounded p-0.5 text-nova-200 hover:bg-white/10 hover:text-white"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {AI_IF_SUGGESTIONS.map((chip) => {
                  const active = aiIfPredicate === chip;
                  return (
                    <button
                      key={chip}
                      type="button"
                      onClick={() => handleApplySuggestion(chip)}
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                        active
                          ? "bg-[#D96B27] text-white"
                          : "border border-white/20 bg-white/5 text-nova-100 hover:bg-white/15"
                      }`}
                    >
                      {chip}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
