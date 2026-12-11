"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Cpu,
  Loader2,
  Rocket,
  Sparkles,
  Tag,
  Wand2,
} from "lucide-react";
import type { CatalogStudioResponse } from "@/lib/types";
import { runCatalogStudio } from "@/lib/apiClient";
import { formatMs, formatUsd } from "@/lib/formatters";

interface VendorPreset {
  id: string;
  label: string;
  title: string;
  priceUsd: number;
  l1CategoryId: number;
  l2CategoryId: number;
  rawText: string;
}

const VENDOR_PRESETS: VendorPreset[] = [
  {
    id: "humidifier",
    label: "Messy Nursery Humidifier Sheet",
    title: "AeroMist 4.5L Ultrasonic Quiet Nursery Humidifier",
    priceUsd: 64.99,
    l1CategoryId: 10,
    l2CategoryId: 1003,
    rawText:
      "WHOLESALE LOT #4412 - AERO-MIST ULTRASONIC COOL MIST HUMIDIFIER 4.5L TOP FILL!! whisper quiet 24dB sleep mode, auto shut off no filter needed BPA FREE matte white finish fits 450 sqft bedroom/nursery 360 nozzle nightlight optional 110v US plug",
  },
  {
    id: "espresso",
    label: "Messy Travel Espresso Kit",
    title: "AeroBrew Mini 18-Bar Portable Travel Espresso Maker",
    priceUsd: 89.5,
    l1CategoryId: 40,
    l2CategoryId: 4002,
    rawText:
      "VENDOR FEED: AeroBrew Mini Portable Hand-Press Espresso Maker - 18 bar pressure!! Food-grade 304 stainless steel + brushed matte black silicone grip, weighs only 380g, compatible w/ ground coffee & NS capsules, TSA carry-on friendly, zero electricity needed for camping/office",
  },
  {
    id: "backpack",
    label: "Messy Commuter Backpack Listing",
    title: "PeakLine 24L Weatherproof Rolltop Commuter Pack",
    priceUsd: 129.0,
    l1CategoryId: 30,
    l2CategoryId: 3002,
    rawText:
      "SKU-DROP-99: PeakLine 24L Weatherproof Rolltop Commuter Pack (Color: Slate Charcoal) recycled 900D ballistic nylon IPX4 rain resistant, padded 16-inch MacBook sleeve, hidden passport pocket, luggage pass-thru strap, YKK AquaGuard zippers",
  },
];

export interface AiCatalogStudioViewProps {
  onSkuPublished?: (productId: number, title: string) => void;
}

export function AiCatalogStudioView({
  onSkuPublished,
}: AiCatalogStudioViewProps) {
  const [selectedPreset, setSelectedPreset] = useState<VendorPreset>(
    VENDOR_PRESETS[0]
  );
  const [titleInput, setTitleInput] = useState(VENDOR_PRESETS[0].title);
  const [rawText, setRawText] = useState(VENDOR_PRESETS[0].rawText);
  const [priceUsd, setPriceUsd] = useState(String(VENDOR_PRESETS[0].priceUsd));
  const [initialStock, setInitialStock] = useState("40");
  const [publishLive, setPublishLive] = useState(false);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CatalogStudioResponse | null>(null);
  const [showSql, setShowSql] = useState(false);

  const applyPreset = (preset: VendorPreset) => {
    setSelectedPreset(preset);
    setTitleInput(preset.title);
    setRawText(preset.rawText);
    setPriceUsd(String(preset.priceUsd));
    setError(null);
  };

  const handleRunStudio = async (e: React.FormEvent) => {
    e.preventDefault();
    const numericPrice = Number(priceUsd);
    if (
      !rawText.trim() ||
      !Number.isFinite(numericPrice) ||
      numericPrice <= 0
    ) {
      setError("Please provide vendor listing text and a valid USD price.");
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const resp = await runCatalogStudio({
        raw_blurb: rawText.trim(),
        title: titleInput.trim() || undefined,
        price_usd: numericPrice,
        publish_live_sku: publishLive,
        l1_category_id: selectedPreset.l1CategoryId,
        l2_category_id: selectedPreset.l2CategoryId,
        stock_qty: Math.max(1, Number(initialStock) || 40),
      });
      setResult(resp);
      if (resp.published_sku) {
        onSkuPublished?.(
          resp.published_sku.product_id,
          resp.published_sku.title
        );
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to run in-SQL AI Catalog Studio."
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      data-testid="ai-catalog-studio-view"
      aria-label="AI Catalog Studio"
      className="space-y-5"
    >
      {/* Header Banner */}
      <div className="rounded-2xl border border-[#DFE6EA] bg-white p-5 shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-coral-200 bg-coral-50 px-2.5 py-0.5 text-[11px] font-extrabold text-coral-700">
                <Cpu className="h-3.5 w-3.5" />
                In-SQL AI Functions · Zero Python LLM Glue
              </span>
              <span className="font-mono text-[11px] font-semibold text-slate-500">
                ai.classify() + ai.extract() + ai.generate()
              </span>
            </div>
            <h1 className="mt-1 text-lg font-extrabold tracking-tight text-[#0B3F4A]">
              AI Catalog Studio — Live Vendor SKU Onboarding
            </h1>
            <p className="max-w-3xl text-xs text-slate-500">
              Paste raw, messy supplier copy and watch PostgreSQL 18
              automatically classify department &amp; occasion tags, extract
              structured JSON specs, generate a grounded storefront tagline, and
              optionally publish live into NovaCart.
            </p>
          </div>
        </div>
      </div>

      {/* Main Split Grid */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Left: Raw Vendor Copy Input */}
        <form
          onSubmit={handleRunStudio}
          className="flex flex-col space-y-4 rounded-2xl border border-[#DFE6EA] bg-white p-5 shadow-card xl:col-span-5"
        >
          <div>
            <span className="mb-2 block text-xs font-extrabold uppercase tracking-wider text-slate-500">
              1. Pick a Messy Vendor Sample (or Paste Custom)
            </span>
            <div className="flex flex-wrap gap-1.5">
              {VENDOR_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => applyPreset(preset)}
                  className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-bold transition-colors ${
                    selectedPreset.id === preset.id
                      ? "border-[#0F5C6E] bg-[#0F5C6E] text-white"
                      : "border-nova-200 bg-nova-50/70 text-[#0B3F4A] hover:bg-nova-100"
                  }`}
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label
              htmlFor="studio-title"
              className="mb-1 block text-xs font-bold text-slate-800"
            >
              Working SKU Title
            </label>
            <input
              id="studio-title"
              type="text"
              value={titleInput}
              onChange={(e) => setTitleInput(e.target.value)}
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-900 focus:border-[#0F5C6E] focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="studio-raw-vendor"
              className="mb-1.5 block text-xs font-bold text-slate-800"
            >
              Raw Supplier Feed / Unstructured Listing
            </label>
            <textarea
              id="studio-raw-vendor"
              rows={5}
              value={rawText}
              onChange={(e) => setRawText(e.target.value)}
              placeholder="Paste raw vendor product text..."
              className="w-full rounded-xl border border-slate-200 bg-[#F7FAFB] p-3 font-mono text-xs leading-relaxed text-slate-800 focus:border-[#0F5C6E] focus:bg-white focus:outline-none focus:ring-2 focus:ring-nova-100"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="studio-price-usd"
                className="mb-1 block text-xs font-bold text-slate-800"
              >
                Proposed Retail Price (USD)
              </label>
              <input
                id="studio-price-usd"
                type="number"
                step="0.01"
                min="1"
                value={priceUsd}
                onChange={(e) => setPriceUsd(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 font-mono text-xs font-bold text-slate-900 focus:border-[#0F5C6E] focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="studio-stock-qty"
                className="mb-1 block text-xs font-bold text-slate-800"
              >
                Initial Stock Units
              </label>
              <input
                id="studio-stock-qty"
                type="number"
                min="1"
                value={initialStock}
                onChange={(e) => setInitialStock(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 font-mono text-xs font-bold text-slate-900 focus:border-[#0F5C6E] focus:outline-none"
              />
            </div>
          </div>

          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-nova-200 bg-nova-50/50 p-3">
            <input
              type="checkbox"
              checked={publishLive}
              onChange={(e) => setPublishLive(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-[#D96B27] focus:ring-[#D96B27]"
            />
            <div>
              <span className="flex items-center gap-1.5 text-xs font-extrabold text-[#0B3F4A]">
                <Rocket className="h-3.5 w-3.5 text-[#D96B27]" />
                Publish Live to NovaCart
              </span>
              <span className="block text-[11px] text-slate-500">
                Atomically inserts into product_catalog, product_vectors, and
                product_live_signals so the SKU is immediately searchable.
              </span>
            </div>
          </label>

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              {error}
            </div>
          )}

          <button
            type="submit"
            data-testid="run-catalog-studio-btn"
            disabled={loading}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-[#D96B27] px-4 py-2.5 text-xs font-extrabold text-white shadow-sm transition-colors hover:bg-[#c0581b] disabled:opacity-60"
          >
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Wand2 className="h-4 w-4" />
            )}
            <span>
              {loading
                ? "Executing ai.classify + ai.extract + ai.generate in SQL..."
                : publishLive
                  ? "Enrich in SQL & Publish Live SKU"
                  : "Enrich in AlloyDB SQL (Preview)"}
            </span>
          </button>
        </form>

        {/* Right: Structured Output + Storefront Preview Card */}
        <div className="space-y-4 xl:col-span-7">
          {!result && !loading && (
            <div className="flex h-full min-h-[340px] flex-col items-center justify-center rounded-2xl border-2 border-dashed border-[#DFE6EA] bg-white p-8 text-center">
              <Sparkles className="mb-3 h-9 w-9 text-[#0F5C6E]/60" />
              <h2 className="text-sm font-extrabold text-slate-800">
                Ready for In-SQL Merchandising Enrichment
              </h2>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                Click <strong>Enrich in AlloyDB SQL</strong> to execute{" "}
                <code className="font-mono text-[#0F5C6E]">ai.classify()</code>,{" "}
                <code className="font-mono text-[#0F5C6E]">ai.extract()</code>,
                and{" "}
                <code className="font-mono text-[#0F5C6E]">ai.generate()</code>{" "}
                in a single PostgreSQL 18 statement.
              </p>
            </div>
          )}

          {loading && (
            <div className="flex min-h-[340px] flex-col items-center justify-center rounded-2xl border border-[#DFE6EA] bg-white p-8 text-slate-500">
              <Loader2 className="mb-3 h-8 w-8 animate-spin text-[#D96B27]" />
              <p className="text-xs font-bold text-slate-700">
                AlloyDB Express PG18 invoking Vertex AI Functions inside SQL...
              </p>
            </div>
          )}

          {result && !loading && (
            <div data-testid="catalog-studio-result" className="space-y-4">
              {result.published_sku && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-3 text-xs font-bold text-emerald-900">
                  <span className="inline-flex items-center gap-1.5">
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                    Published Live to NovaCart! SKU{" "}
                    <code className="font-mono">
                      {result.published_sku.sku_code}
                    </code>{" "}
                    (ID: {result.published_sku.product_id}) written to{" "}
                    {result.published_sku.tables_written.join(", ")}.
                  </span>
                </div>
              )}

              {/* Generated Storefront Preview Card */}
              <div className="space-y-3 rounded-2xl border border-nova-200 bg-white p-5 shadow-card">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-[#0F5C6E]">
                    <Sparkles className="h-4 w-4 text-[#D96B27]" />
                    Generated Storefront Preview Card
                  </span>
                  <span className="rounded-full border border-nova-200 bg-nova-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-[#0B3F4A] tabular-nums">
                    {formatMs(result.sql_latency_ms)} total SQL ·{" "}
                    {result.ai_functions_model_id}
                  </span>
                </div>

                <div className="space-y-2.5 rounded-xl border border-[#DFE6EA] bg-[#F7FAFB] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="rounded-full bg-[#0B3F4A] px-2.5 py-0.5 text-[11px] font-bold text-white">
                      {result.predicted_category || "Auto-Classified"}
                    </span>
                    <span className="text-xl font-black text-slate-900 tabular-nums">
                      {formatUsd(result.price_usd)}
                    </span>
                  </div>

                  <h3 className="text-base font-extrabold text-slate-900">
                    {result.title || titleInput}
                  </h3>

                  {result.buyer_pitch && (
                    <p className="rounded-lg border border-slate-200/80 bg-white p-3 text-xs leading-relaxed text-slate-700">
                      <span className="mr-1 font-bold text-[#D96B27]">
                        ai.generate() Tagline:
                      </span>
                      {result.buyer_pitch}
                    </p>
                  )}

                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    <span className="mr-1 inline-flex items-center gap-1 text-[10px] font-bold uppercase text-slate-400">
                      <Tag className="h-3 w-3" />
                      ai.classify() Occasions:
                    </span>
                    {result.occasion_tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full border border-coral-200 bg-coral-50 px-2.5 py-0.5 text-[11px] font-bold text-coral-700"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              {/* ai.extract() Structured JSON Specs */}
              <div className="space-y-2 rounded-2xl border border-[#DFE6EA] bg-white p-4 shadow-card">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-extrabold text-[#0B3F4A]">
                    ai.extract() Structured JSON Specifications
                  </h3>
                  <span className="font-mono text-[10px] text-slate-400">
                    Direct PostgreSQL JSONB output
                  </span>
                </div>
                <pre className="overflow-auto rounded-xl bg-[#070D14] p-3.5 font-mono text-[11px] leading-relaxed text-cyan-200 xray-scroll">
                  {JSON.stringify(result.extracted_specs, null, 2)}
                </pre>
              </div>

              {/* Expandable SQL */}
              {result.sql_executed && (
                <div className="overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-card">
                  <button
                    type="button"
                    onClick={() => setShowSql((prev) => !prev)}
                    className="flex w-full items-center justify-between px-4 py-3 text-xs font-extrabold text-[#0B3F4A] hover:bg-slate-50"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <Code2 className="h-4 w-4 text-[#D96B27]" />
                      <span>Inspect In-SQL AI Catalog Studio Query</span>
                    </span>
                    {showSql ? (
                      <ChevronUp className="h-4 w-4" />
                    ) : (
                      <ChevronDown className="h-4 w-4" />
                    )}
                  </button>
                  {showSql && (
                    <pre className="max-h-64 overflow-auto bg-[#070D14] p-4 font-mono text-[11px] leading-relaxed text-slate-200 xray-scroll">
                      {result.sql_executed}
                    </pre>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
