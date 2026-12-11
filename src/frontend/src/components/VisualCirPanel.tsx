"use client";

import React, { useRef } from "react";
import {
  Camera,
  Check,
  Filter,
  ImagePlus,
  Layers,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import type {
  ActiveFilterPill,
  CirMode,
  PresetPhotoMeta,
} from "@/lib/types";
import { normalizeSmartQuotes, toImageProxyUrl } from "@/lib/formatters";

export interface VisualCirPanelProps {
  open: boolean;
  presetPhotos: PresetPhotoMeta[];
  selectedPresetKey: string | null;
  uploadedFile: File | null;
  uploadedPreviewUrl: string | null;
  modifierText: string;
  onModifierTextChange: (val: string) => void;
  cirMode: CirMode;
  onCirModeChange: (mode: CirMode) => void;
  onSelectPresetPhoto: (
    preset: PresetPhotoMeta,
    applySuggestedModifier: boolean
  ) => void;
  onUploadFile: (file: File) => void;
  onRunVisualSearch: () => void;
  onClosePanel: () => void;
  onExitVisualMode: () => void;
  isVisualMode: boolean;
  activeFilterPills: ActiveFilterPill[];
  loading: boolean;
}

const MODIFIER_SHORTCUTS = [
  "Change to red, under $100",
  "Matte black brushed metal under $120",
  "Switch to beige, waterproof",
  "Find in navy blue, under $80",
];

export function VisualCirPanel({
  open,
  presetPhotos,
  selectedPresetKey,
  uploadedFile,
  uploadedPreviewUrl,
  modifierText,
  onModifierTextChange,
  cirMode,
  onCirModeChange,
  onSelectPresetPhoto,
  onUploadFile,
  onRunVisualSearch,
  onClosePanel,
  onExitVisualMode,
  isVisualMode,
  activeFilterPills,
  loading,
}: VisualCirPanelProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const isComposingRef = useRef(false);

  if (!open) return null;

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    const dropped = e.dataTransfer.files?.[0];
    if (dropped && dropped.type.startsWith("image/")) {
      onUploadFile(dropped);
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = e.target.files?.[0];
    if (picked) {
      onUploadFile(picked);
    }
  };

  const handleSubmitModifier = (e: React.FormEvent) => {
    e.preventDefault();
    if (isComposingRef.current) return;
    onModifierTextChange(normalizeSmartQuotes(modifierText));
    onRunVisualSearch();
  };

  const canRun = Boolean(selectedPresetKey || uploadedFile);

  return (
    <section
      data-testid="visual-cir-panel"
      aria-label="Visual Search & Dual-Track CIR"
      className="border-b border-nova-200 bg-gradient-to-b from-nova-50/70 to-white shadow-inner"
    >
      <div className="mx-auto max-w-[1920px] px-4 py-4 lg:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#0B3F4A] text-white">
              <Camera className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-extrabold text-slate-900">
                Visual Search &amp; Dual-Track Composed Image Retrieval (CIR)
              </h2>
              <p className="text-xs text-slate-500">
                &lt;2 ms Category Centroid Routing →{" "}
                <span className="font-mono">gemini-embedding-2</span> Interleaved
                Vector + AlloyDB ScaNN Inline Filtering (Color &amp; USD Ceiling)
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {isVisualMode && (
              <button
                type="button"
                onClick={onExitVisualMode}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-50"
              >
                Back to Text Search
              </button>
            )}
            <button
              type="button"
              onClick={onClosePanel}
              aria-label="Collapse visual panel"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          {/* Left: Custom Upload + 6 Preset Messy-Background Thumbnails */}
          <div className="xl:col-span-7 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-bold text-slate-700">
                1. Choose Messy-Background Preset Photo (Private GCS Proxy) or
                Upload Custom
              </span>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-nova-300 bg-white px-2.5 py-1 text-xs font-semibold text-[#0B3F4A] hover:bg-nova-50"
              >
                <Upload className="h-3.5 w-3.5" />
                <span>Upload Photo</span>
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                onChange={handleFileChange}
                className="hidden"
              />
            </div>

            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-7">
              {/* Drag & drop tile */}
              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ")
                    fileInputRef.current?.click();
                }}
                className={`group relative flex min-h-[118px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-2 text-center transition-all ${
                  uploadedFile
                    ? "border-[#0F5C6E] bg-nova-50/50"
                    : "border-slate-300 bg-white hover:border-[#0F5C6E] hover:bg-nova-50/30"
                }`}
              >
                {uploadedPreviewUrl ? (
                  <>
                    <img
                      src={uploadedPreviewUrl}
                      alt={uploadedFile?.name ?? "Uploaded query"}
                      className="h-16 w-16 rounded-lg object-cover shadow-sm"
                    />
                    <span className="mt-1.5 line-clamp-1 text-[10px] font-semibold text-[#0B3F4A]">
                      {uploadedFile?.name}
                    </span>
                  </>
                ) : (
                  <>
                    <ImagePlus className="h-6 w-6 text-slate-400 group-hover:text-[#0F5C6E]" />
                    <span className="mt-1.5 text-[11px] font-semibold text-slate-600">
                      Drop / Upload
                    </span>
                    <span className="text-[10px] text-slate-400">
                      JPG / PNG / WebP
                    </span>
                  </>
                )}
              </div>

              {/* 6 Preset Messy Photos */}
              {presetPhotos.map((preset) => {
                const isSelected =
                  !uploadedFile && selectedPresetKey === preset.key;
                const tierShort =
                  preset.expected_tier === "TIER_1_INLINE_FILTER"
                    ? "Tier 1"
                    : preset.expected_tier === "TIER_2_SOFT_BOOST_1.20X"
                      ? "Tier 2"
                      : "Tier 3";

                return (
                  <button
                    key={preset.key}
                    type="button"
                    onClick={() => onSelectPresetPhoto(preset, true)}
                    className={`group relative flex flex-col overflow-hidden rounded-xl border bg-white text-left transition-all ${
                      isSelected
                        ? "border-[#0F5C6E] ring-2 ring-nova-500/30 shadow-md"
                        : "border-slate-200 hover:border-nova-300 hover:shadow-sm"
                    }`}
                  >
                    <div className="relative aspect-square w-full overflow-hidden bg-slate-100">
                      <img
                        src={toImageProxyUrl(preset.image_proxy_path)}
                        alt={preset.label}
                        loading="lazy"
                        className="h-full w-full object-cover"
                      />
                      <span className="absolute left-1 top-1 rounded bg-slate-900/75 px-1.5 py-0.5 font-mono text-[9px] font-bold text-white">
                        {tierShort}
                      </span>
                      {isSelected && (
                        <span className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-[#D96B27] text-white shadow">
                          <Check className="h-3 w-3" />
                        </span>
                      )}
                    </div>
                    <div className="p-1.5">
                      <span className="line-clamp-2 text-[10px] font-semibold leading-tight text-slate-700">
                        {preset.label}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Right: Text Refinement Modifier + Dual-Track vs Pure Vector Toggle */}
          <div className="xl:col-span-5 flex flex-col justify-between rounded-xl border border-[#DFE6EA] bg-white p-3.5 shadow-card">
            <form onSubmit={handleSubmitModifier} className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-800">
                  2. Optional CIR Refinement (Color, Material, USD Budget)
                </label>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={modifierText}
                    onChange={(e) => onModifierTextChange(e.target.value)}
                    onCompositionStart={() => {
                      isComposingRef.current = true;
                    }}
                    onCompositionEnd={() => {
                      isComposingRef.current = false;
                    }}
                    placeholder="e.g., Change to red, under $100 (leave blank for pure visual search)"
                    className="flex-1 rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-[#0F5C6E] focus:outline-none focus:ring-2 focus:ring-nova-100"
                  />
                  <button
                    type="submit"
                    disabled={!canRun || loading}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#D96B27] px-3.5 py-2 text-xs font-extrabold text-white shadow-sm hover:bg-[#c0581b] disabled:opacity-50"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    <span>{loading ? "Running..." : "Run CIR"}</span>
                  </button>
                </div>
              </div>

              {/* Shortcut Modifier Pills */}
              <div className="flex flex-wrap gap-1.5">
                {MODIFIER_SHORTCUTS.map((sc) => (
                  <button
                    key={sc}
                    type="button"
                    onClick={() => onModifierTextChange(sc)}
                    className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-slate-600 hover:border-nova-300 hover:bg-nova-50 hover:text-[#0B3F4A]"
                  >
                    {sc}
                  </button>
                ))}
              </div>

              {/* Dual-Track vs Pure Vector A/B Toggle */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5">
                <span className="inline-flex items-center gap-1 text-[11px] font-bold text-slate-600">
                  <Layers className="h-3.5 w-3.5 text-[#0F5C6E]" />
                  CIR Retrieval Mode:
                </span>
                <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px] font-bold">
                  <button
                    type="button"
                    onClick={() => onCirModeChange("dual_track")}
                    className={`rounded-md px-2.5 py-1 transition-colors ${
                      cirMode === "dual_track"
                        ? "bg-[#0B3F4A] text-white"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Dual-Track (Inline Color/USD)
                  </button>
                  <button
                    type="button"
                    onClick={() => onCirModeChange("pure_vector")}
                    className={`rounded-md px-2.5 py-1 transition-colors ${
                      cirMode === "pure_vector"
                        ? "bg-[#0B3F4A] text-white"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Pure Vector Baseline
                  </button>
                </div>
              </div>
            </form>

            {activeFilterPills.length > 0 && (
              <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5">
                <span className="inline-flex items-center gap-1 text-[10px] font-bold uppercase text-slate-400">
                  <Filter className="h-3 w-3" />
                  Track-B Extracted:
                </span>
                {activeFilterPills.map((pill, idx) => (
                  <span
                    key={`${pill.type}-${idx}`}
                    className="rounded-full bg-nova-50 border border-nova-200 px-2 py-0.5 text-[10px] font-bold text-[#0B3F4A]"
                  >
                    {pill.label}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
