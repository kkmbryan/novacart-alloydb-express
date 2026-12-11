"use client";

import React, { useState } from "react";
import {
  Check,
  CheckCircle2,
  Flame,
  ImageOff,
  Layers,
  Sparkles,
  Star,
  Truck,
} from "lucide-react";
import type { ProductSearchItem } from "@/lib/types";
import {
  formatDiscountLabel,
  formatPct,
  formatSalesCount,
  formatUsd,
  toImageProxyUrl,
} from "@/lib/formatters";

export interface ProductCardProps {
  item: ProductSearchItem;
  showXRayScores?: boolean;
  isSelectedForCompare?: boolean;
  compareDisabled?: boolean;
  onToggleCompare?: (item: ProductSearchItem) => void;
  onSelectProduct: (
    item: ProductSearchItem,
    initialTab?: "overview" | "iceberg" | "reviews"
  ) => void;
}

export function ProductCard({
  item,
  showXRayScores = false,
  isSelectedForCompare = false,
  compareDisabled = false,
  onToggleCompare,
  onSelectProduct,
}: ProductCardProps) {
  const [imgError, setImgError] = useState(false);

  const imageUrl = toImageProxyUrl(item.image_key || item.image_gcs_uri);
  const discount = formatDiscountLabel(item.price_usd, item.original_price_usd);
  const isOutOfStock =
    item.stock_status === "OUT_OF_STOCK" || item.stock_qty <= 0;
  const isLowStock = item.stock_status === "LOW_STOCK" && !isOutOfStock;

  const aiIfPassed = item.ai_if_passed ?? null;
  const icebergUnits30d = item.iceberg_units_30d ?? null;
  const returnRatePct = item.iceberg_return_rate_12m_pct ?? null;
  const reviewConsensus = item.ai_review_consensus ?? null;
  const hasComboMetrics =
    aiIfPassed !== null ||
    icebergUnits30d !== null ||
    returnRatePct !== null ||
    Boolean(reviewConsensus);

  return (
    <article
      data-testid={`product-card-${item.product_id}`}
      className={`group relative flex flex-col overflow-hidden rounded-2xl border bg-white shadow-card transition-all duration-200 hover:-translate-y-0.5 hover:shadow-card-hover ${
        isSelectedForCompare
          ? "border-[#0F5C6E] ring-2 ring-nova-400/40"
          : "border-[#DFE6EA]"
      } ${isOutOfStock ? "opacity-80" : ""}`}
    >
      {/* Image Canvas */}
      <div
        onClick={() => onSelectProduct(item, "overview")}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onSelectProduct(item, "overview");
          }
        }}
        className="relative aspect-square w-full cursor-pointer overflow-hidden border-b border-slate-100 bg-white p-4"
      >
        {!imgError ? (
          <img
            src={imageUrl}
            alt={item.title}
            loading="lazy"
            onError={() => setImgError(true)}
            className="h-full w-full object-contain transition-transform duration-300 group-hover:scale-105"
          />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center rounded-xl bg-slate-50 text-slate-400">
            <ImageOff className="mb-1.5 h-8 w-8" />
            <span className="text-[11px] font-medium">Studio Image</span>
          </div>
        )}

        {/* Top-left Promo & Flash Deal Badges */}
        <div className="absolute left-2.5 top-2.5 flex flex-col items-start gap-1">
          {item.flash_sale_flag && !isOutOfStock && (
            <span className="inline-flex items-center gap-1 rounded-full bg-[#D96B27] px-2 py-0.5 text-[10px] font-extrabold text-white shadow-sm">
              <Flame className="h-3 w-3" />
              Flash Deal
            </span>
          )}
          {item.promo_badge && !isOutOfStock && (
            <span className="inline-flex items-center rounded-full bg-[#0B3F4A] px-2 py-0.5 text-[10px] font-bold text-white shadow-sm">
              {item.promo_badge}
            </span>
          )}
          {isOutOfStock && (
            <span className="inline-flex items-center rounded-full bg-slate-800 px-2.5 py-0.5 text-[10px] font-extrabold text-white shadow-sm">
              Out of Stock
            </span>
          )}
          {isLowStock && (
            <span className="inline-flex items-center rounded-full border border-amber-300 bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900">
              Only {item.stock_qty} left
            </span>
          )}
        </div>

        {/* Top-right Compare Checkbox */}
        {onToggleCompare && (
          <button
            type="button"
            data-testid={`compare-checkbox-${item.product_id}`}
            disabled={compareDisabled && !isSelectedForCompare}
            onClick={(e) => {
              e.stopPropagation();
              onToggleCompare(item);
            }}
            aria-pressed={isSelectedForCompare}
            aria-label={`Compare ${item.title}`}
            className={`absolute right-2.5 top-2.5 inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[10px] font-bold shadow-sm transition-all ${
              isSelectedForCompare
                ? "border-[#0F5C6E] bg-[#0F5C6E] text-white"
                : "border-slate-200/90 bg-white/95 text-slate-600 hover:border-[#0F5C6E] hover:text-[#0B3F4A] disabled:opacity-40"
            }`}
          >
            <span
              className={`flex h-3.5 w-3.5 items-center justify-center rounded border ${
                isSelectedForCompare
                  ? "border-white bg-white/20"
                  : "border-slate-300 bg-white"
              }`}
            >
              {isSelectedForCompare && <Check className="h-2.5 w-2.5" />}
            </span>
            <span>Compare</span>
          </button>
        )}

        {/* Bottom-left Discount Badge */}
        {discount && !isOutOfStock && (
          <span className="absolute bottom-2.5 left-2.5 rounded-md border border-coral-200 bg-coral-50 px-1.5 py-0.5 font-mono text-[10px] font-extrabold text-coral-700">
            {discount}
          </span>
        )}
      </div>

      {/* Body Content */}
      <div className="flex flex-1 flex-col p-3.5">
        <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
          <span className="truncate font-bold uppercase tracking-wide text-[#0F5C6E]">
            {item.brand_name}
          </span>
          {item.fulfillment_badge && (
            <span className="inline-flex shrink-0 items-center gap-1 rounded bg-nova-50 px-1.5 py-0.5 text-[10px] font-semibold text-[#0B3F4A]">
              <Truck className="h-2.5 w-2.5" />
              {item.fulfillment_badge}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={() => onSelectProduct(item, "overview")}
          className="line-clamp-2 text-left text-xs font-bold leading-snug text-slate-900 transition-colors hover:text-[#0F5C6E] sm:text-[13px]"
        >
          {item.title}
        </button>

        <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1 font-semibold text-slate-700 tabular-nums">
            <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />
            <span>{item.rating_avg.toFixed(1)}</span>
            <span className="font-normal text-slate-400">
              ({item.rating_count.toLocaleString("en-US")})
            </span>
          </span>
          <span className="text-[10px] font-medium text-slate-400 tabular-nums">
            {formatSalesCount(item.sales_30d)}
          </span>
        </div>

        <div className="mt-2.5 flex items-baseline gap-2">
          <span
            data-testid={`product-price-${item.product_id}`}
            className="text-lg font-extrabold tracking-tight text-slate-900 tabular-nums"
          >
            {formatUsd(item.price_usd)}
          </span>
          {item.original_price_usd > item.price_usd && (
            <span className="text-xs text-slate-400 line-through tabular-nums">
              {formatUsd(item.original_price_usd)}
            </span>
          )}
        </div>

        {/* Optional Combo / Direct Iceberg + AI Functions Strip */}
        {hasComboMetrics && (
          <div
            data-testid={`combo-metrics-${item.product_id}`}
            className="mt-3 space-y-1.5 rounded-xl border border-nova-100 bg-nova-50/60 p-2.5"
          >
            <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-bold">
              {aiIfPassed && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-emerald-800">
                  <CheckCircle2 className="h-3 w-3" />
                  ai.if() Verified
                </span>
              )}
              {icebergUnits30d !== null && (
                <span className="inline-flex items-center gap-1 rounded-full border border-nova-200 bg-white px-2 py-0.5 text-[#0B3F4A] tabular-nums">
                  <Layers className="h-2.5 w-2.5 text-indigo-600" />
                  {icebergUnits30d} sold / 30d
                </span>
              )}
              {returnRatePct !== null && (
                <span
                  className={`rounded-full px-2 py-0.5 tabular-nums ${
                    returnRatePct > 8
                      ? "bg-rose-100 text-rose-800"
                      : "border border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  {formatPct(returnRatePct)} returns
                </span>
              )}
            </div>
            {reviewConsensus && (
              <p className="line-clamp-2 flex items-start gap-1 text-[11px] leading-snug text-slate-700">
                <Sparkles className="mt-0.5 h-3 w-3 shrink-0 text-[#D96B27]" />
                <span>{reviewConsensus}</span>
              </p>
            )}
          </div>
        )}

        {/* Quick Actions Footer */}
        <div className="mt-auto flex items-center justify-between gap-2 border-t border-slate-100 pt-3 mt-3">
          <button
            type="button"
            onClick={() => onSelectProduct(item, "iceberg")}
            className="text-[10px] font-bold text-indigo-700 hover:underline"
          >
            Iceberg Analytics
          </button>
          <button
            type="button"
            onClick={() => onSelectProduct(item, "reviews")}
            className="text-[10px] font-bold text-[#0F5C6E] hover:underline"
          >
            AI Review Pulse
          </button>
        </div>

        {/* Architect X-Ray Score Strip */}
        {showXRayScores && item.score_breakdown && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-1 rounded-lg bg-[#0B1520] px-2.5 py-1.5 font-mono text-[10px] text-cyan-200 tabular-nums">
            <span>#{item.rank}</span>
            <span>vec:{item.score_breakdown.vec_sim?.toFixed(2) ?? "—"}</span>
            <span>rrf:{item.score_breakdown.rrf_score?.toFixed(3) ?? "—"}</span>
            {item.score_breakdown.rank_delta !== null &&
              item.score_breakdown.rank_delta !== 0 && (
                <span
                  className={
                    item.score_breakdown.rank_delta > 0
                      ? "font-bold text-emerald-400"
                      : "text-amber-400"
                  }
                >
                  Δ{item.score_breakdown.rank_delta > 0 ? "+" : ""}
                  {item.score_breakdown.rank_delta}
                </span>
              )}
          </div>
        )}
      </div>
    </article>
  );
}
