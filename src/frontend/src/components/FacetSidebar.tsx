"use client";

import React, { useState } from "react";
import { Check, Filter, RotateCcw, Tag } from "lucide-react";
import type { BrandMeta, CategoryMeta, ColorMeta } from "@/lib/types";
import { formatUsd } from "@/lib/formatters";

export interface FacetFilters {
  l1_category_id: number | null;
  brand_id: number | null;
  colors: string[];
  min_price_usd: number | null;
  max_price_usd: number | null;
  in_stock_only: boolean;
}

export interface FacetSidebarProps {
  categories: CategoryMeta[];
  brands: BrandMeta[];
  colors: ColorMeta[];
  filters: FacetFilters;
  onChangeFilters: (next: FacetFilters) => void;
  onResetFilters: () => void;
}

const USD_PRICE_RANGES: Array<{
  label: string;
  min: number | null;
  max: number | null;
}> = [
  { label: "Under $50", min: null, max: 50 },
  { label: "$50 – $150", min: 50, max: 150 },
  { label: "$150 – $400", min: 150, max: 400 },
  { label: "$400+", min: 400, max: null },
];

export function FacetSidebar({
  categories,
  brands,
  colors,
  filters,
  onChangeFilters,
  onResetFilters,
}: FacetSidebarProps) {
  const [minInput, setMinInput] = useState(
    filters.min_price_usd ? String(filters.min_price_usd) : ""
  );
  const [maxInput, setMaxInput] = useState(
    filters.max_price_usd ? String(filters.max_price_usd) : ""
  );

  const hasActiveFilters = Boolean(
    filters.l1_category_id !== null ||
      filters.brand_id !== null ||
      filters.colors.length > 0 ||
      filters.min_price_usd !== null ||
      filters.max_price_usd !== null ||
      filters.in_stock_only
  );

  const toggleColor = (colorGroup: string) => {
    const exists = filters.colors.includes(colorGroup);
    const nextColors = exists
      ? filters.colors.filter((c) => c !== colorGroup)
      : [...filters.colors, colorGroup];
    onChangeFilters({ ...filters, colors: nextColors });
  };

  const applyCustomPrice = (e: React.FormEvent) => {
    e.preventDefault();
    const minVal = minInput.trim() ? Number(minInput) : null;
    const maxVal = maxInput.trim() ? Number(maxInput) : null;
    onChangeFilters({
      ...filters,
      min_price_usd:
        minVal !== null && Number.isFinite(minVal) && minVal >= 0
          ? minVal
          : null,
      max_price_usd:
        maxVal !== null && Number.isFinite(maxVal) && maxVal > 0
          ? maxVal
          : null,
    });
  };

  return (
    <aside
      aria-label="Catalog Filters"
      className="w-full shrink-0 lg:w-[252px] space-y-4"
    >
      <div className="rounded-2xl border border-[#DFE6EA] bg-white p-4 shadow-card">
        <div className="flex items-center justify-between pb-3 border-b border-slate-100">
          <div className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-[#0B3F4A]">
            <Filter className="h-3.5 w-3.5 text-[#0F5C6E]" />
            <span>Refine Results</span>
          </div>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={() => {
                setMinInput("");
                setMaxInput("");
                onResetFilters();
              }}
              className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#D96B27] hover:underline"
            >
              <RotateCcw className="h-3 w-3" />
              <span>Reset</span>
            </button>
          )}
        </div>

        {/* Availability Toggle */}
        <div className="py-3 border-b border-slate-100">
          <label className="flex cursor-pointer items-center justify-between gap-2">
            <div>
              <span className="block text-xs font-bold text-slate-800">
                In Stock Only
              </span>
              <span className="block text-[10px] text-slate-400">
                Live OLTP product_live_signals
              </span>
            </div>
            <input
              type="checkbox"
              checked={filters.in_stock_only}
              onChange={(e) =>
                onChangeFilters({
                  ...filters,
                  in_stock_only: e.target.checked,
                })
              }
              className="h-4 w-4 rounded border-slate-300 text-[#0F5C6E] focus:ring-[#0F5C6E]"
            />
          </label>
        </div>

        {/* 8 English L1 Categories (ScaNN Inline Filter) */}
        <div className="py-3 border-b border-slate-100">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-xs font-bold text-slate-800">Department</h3>
            <span className="rounded bg-nova-50 px-1.5 py-0.5 font-mono text-[9px] font-bold text-[#0F5C6E]">
              ScaNN Inline
            </span>
          </div>
          <ul className="space-y-1">
            <li>
              <button
                type="button"
                onClick={() =>
                  onChangeFilters({ ...filters, l1_category_id: null })
                }
                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                  filters.l1_category_id === null
                    ? "bg-nova-50 font-bold text-[#0B3F4A]"
                    : "text-slate-600 hover:bg-slate-50"
                }`}
              >
                <span>All Departments</span>
              </button>
            </li>
            {categories.map((cat) => {
              const active = filters.l1_category_id === cat.category_id;
              return (
                <li key={cat.category_id}>
                  <button
                    type="button"
                    onClick={() =>
                      onChangeFilters({
                        ...filters,
                        l1_category_id: active ? null : cat.category_id,
                      })
                    }
                    className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                      active
                        ? "bg-nova-50 font-bold text-[#0B3F4A]"
                        : "text-slate-600 hover:bg-slate-50"
                    }`}
                  >
                    <span className="truncate pr-2">{cat.name}</span>
                    <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                      {cat.sku_count.toLocaleString("en-US")}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        {/* USD Price Range */}
        <div className="py-3 border-b border-slate-100">
          <h3 className="mb-2 text-xs font-bold text-slate-800">Price (USD)</h3>
          <div className="grid grid-cols-2 gap-1.5 mb-2.5">
            {USD_PRICE_RANGES.map((range) => {
              const active =
                filters.min_price_usd === range.min &&
                filters.max_price_usd === range.max;
              return (
                <button
                  key={range.label}
                  type="button"
                  onClick={() => {
                    if (active) {
                      setMinInput("");
                      setMaxInput("");
                      onChangeFilters({
                        ...filters,
                        min_price_usd: null,
                        max_price_usd: null,
                      });
                    } else {
                      setMinInput(range.min !== null ? String(range.min) : "");
                      setMaxInput(range.max !== null ? String(range.max) : "");
                      onChangeFilters({
                        ...filters,
                        min_price_usd: range.min,
                        max_price_usd: range.max,
                      });
                    }
                  }}
                  className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition-colors ${
                    active
                      ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A]"
                      : "border-slate-200 text-slate-600 hover:border-nova-300"
                  }`}
                >
                  {range.label}
                </button>
              );
            })}
          </div>

          <form onSubmit={applyCustomPrice} className="flex items-center gap-1.5">
            <input
              type="number"
              min={0}
              step="1"
              value={minInput}
              onChange={(e) => setMinInput(e.target.value)}
              placeholder="Min $"
              aria-label="Minimum price USD"
              className="w-full rounded-lg border border-slate-200 px-2 py-1 text-xs text-slate-800 focus:border-[#0F5C6E] focus:outline-none"
            />
            <span className="text-slate-400">–</span>
            <input
              type="number"
              min={0}
              step="1"
              value={maxInput}
              onChange={(e) => setMaxInput(e.target.value)}
              placeholder="Max $"
              aria-label="Maximum price USD"
              className="w-full rounded-lg border border-slate-200 px-2 py-1 text-xs text-slate-800 focus:border-[#0F5C6E] focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-lg bg-[#0F5C6E] px-2.5 py-1 text-[11px] font-bold text-white hover:bg-[#0B3F4A]"
            >
              Go
            </button>
          </form>
          {(filters.min_price_usd !== null || filters.max_price_usd !== null) && (
            <p className="mt-1.5 text-[10px] font-medium text-[#0F5C6E]">
              Active:{" "}
              {filters.min_price_usd !== null
                ? formatUsd(filters.min_price_usd, { decimals: 0 })
                : "$0"}{" "}
              –{" "}
              {filters.max_price_usd !== null
                ? formatUsd(filters.max_price_usd, { decimals: 0 })
                : "Any"}
            </p>
          )}
        </div>

        {/* Color Swatches */}
        {colors.length > 0 && (
          <div className="py-3 border-b border-slate-100">
            <h3 className="mb-2 text-xs font-bold text-slate-800">Color</h3>
            <div className="flex flex-wrap gap-1.5">
              {colors.map((c) => {
                const selected = filters.colors.includes(c.color_group);
                return (
                  <button
                    key={c.color_group}
                    type="button"
                    onClick={() => toggleColor(c.color_group)}
                    title={`${c.label} (${c.sku_count})`}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-1 text-[11px] font-medium transition-all ${
                      selected
                        ? "border-[#0F5C6E] bg-nova-50 text-[#0B3F4A] ring-1 ring-[#0F5C6E]"
                        : "border-slate-200 bg-white text-slate-600 hover:border-slate-300"
                    }`}
                  >
                    <span
                      className="flex h-3 w-3 items-center justify-center rounded-full border border-black/15"
                      style={{ backgroundColor: c.hex_swatch }}
                    >
                      {selected && (
                        <Check
                          className={`h-2 w-2 ${
                            c.color_group === "white" ||
                            c.color_group === "beige" ||
                            c.color_group === "yellow"
                              ? "text-slate-900"
                              : "text-white"
                          }`}
                        />
                      )}
                    </span>
                    <span>{c.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Top Brands */}
        {brands.length > 0 && (
          <div className="pt-3">
            <div className="mb-2 flex items-center gap-1.5">
              <Tag className="h-3.5 w-3.5 text-slate-400" />
              <h3 className="text-xs font-bold text-slate-800">Top Brands</h3>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {brands.slice(0, 14).map((brand) => {
                const active = filters.brand_id === brand.brand_id;
                return (
                  <button
                    key={brand.brand_id}
                    type="button"
                    onClick={() =>
                      onChangeFilters({
                        ...filters,
                        brand_id: active ? null : brand.brand_id,
                      })
                    }
                    className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition-colors ${
                      active
                        ? "border-[#0F5C6E] bg-[#0F5C6E] text-white"
                        : "border-slate-200 bg-slate-50 text-slate-700 hover:border-nova-300"
                    }`}
                  >
                    {brand.brand_name}
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </aside>
  );
}
