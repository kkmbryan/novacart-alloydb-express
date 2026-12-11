/**
 * Pure English + USD ($) formatting and URL utilities for NovaCart.
 */

/**
 * Format US Dollar storefront prices cleanly: e.g. 749 -> "$749.00", 1249.5 -> "$1,249.50".
 */
export function formatUsd(
  amount: number | string | null | undefined,
  options?: { decimals?: number }
): string {
  const num =
    typeof amount === "string"
      ? Number(amount)
      : typeof amount === "number"
      ? amount
      : NaN;
  const decimals = options?.decimals ?? 2;
  if (!Number.isFinite(num)) {
    return `$${(0).toFixed(decimals)}`;
  }
  const abs = Math.abs(num);
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return num < 0 ? `-$${formatted}` : `$${formatted}`;
}

/**
 * Format compact USD analytics totals: e.g. 142500 -> "$142.5k", 1250000 -> "$1.25M".
 */
export function formatUsdCompact(amount: number | string | null | undefined): string {
  const num =
    typeof amount === "string"
      ? Number(amount)
      : typeof amount === "number"
      ? amount
      : NaN;
  if (!Number.isFinite(num)) {
    return "$0";
  }
  const sign = num < 0 ? "-" : "";
  const abs = Math.abs(num);
  if (abs >= 1_000_000) {
    return `${sign}$${(abs / 1_000_000).toFixed(2)}M`;
  }
  if (abs >= 1_000) {
    return `${sign}$${(abs / 1_000).toFixed(1)}k`;
  }
  return `${sign}$${abs.toFixed(0)}`;
}

/**
 * Format USD micro-costs cleanly for AI telemetry (e.g., "$0.0004").
 */
export function formatUsdMicro(amount: number | null | undefined): string {
  const safe =
    typeof amount === "number" && Number.isFinite(amount) ? amount : 0;
  return `$${safe.toFixed(4)}`;
}

/**
 * Format compact 30-day sales counts (e.g., 1450 -> "1.4k sold/mo", 420 -> "420 sold/mo").
 */
export function formatSalesCount(count: number | null | undefined): string {
  if (typeof count !== "number" || !Number.isFinite(count) || count <= 0) {
    return "New Arrival";
  }
  if (count >= 1000) {
    const k = Math.floor(count / 100) / 10;
    return `${k.toFixed(1)}k sold/mo`;
  }
  return `${Math.round(count).toLocaleString("en-US")} sold/mo`;
}

/**
 * Compute English percentage discount badge (e.g., 749 vs 849 -> "-12%").
 */
export function formatDiscountLabel(
  priceUsd: number,
  originalPriceUsd: number
): string | null {
  if (
    !Number.isFinite(priceUsd) ||
    !Number.isFinite(originalPriceUsd) ||
    originalPriceUsd <= priceUsd ||
    priceUsd <= 0
  ) {
    return null;
  }
  const offPct = Math.round((1 - priceUsd / originalPriceUsd) * 100);
  return offPct >= 2 ? `-${offPct}%` : null;
}

/**
 * Format millisecond latencies consistently with tabular readability.
 */
export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) {
    return "0.0 ms";
  }
  if (ms < 10) {
    return `${ms.toFixed(2)} ms`;
  }
  if (ms >= 1000) {
    return `${(ms / 1000).toFixed(2)} s`;
  }
  return `${ms.toFixed(1)} ms`;
}

/**
 * Format byte sizes cleanly (e.g., 0 -> "0 B", 293601280 -> "280.0 MB").
 */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes >= 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  if (bytes >= 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${Math.round(bytes)} B`;
}

/**
 * Format percentage cleanly (e.g., 4.32 -> "4.3%").
 */
export function formatPct(pct: number | null | undefined, decimals = 1): string {
  if (pct === null || pct === undefined || !Number.isFinite(pct)) {
    return "0.0%";
  }
  return `${pct.toFixed(decimals)}%`;
}

/**
 * Normalize typographic/curly smart quotes to straight ASCII quotes.
 */
export function normalizeSmartQuotes(input: string): string {
  return input
    .replace(/[\u201C\u201D\u201E\u201F\u300C\u300D\u300E\u300F\uFF02]/g, '"')
    .replace(/[\u2018\u2019\u201A\u201B\uFF07]/g, "'");
}

/**
 * Build safe frontend proxy URL (/api/images/<key>) from either a relative GCS object key,
 * an existing proxy path, or a gs://<bucket>/<key> URI.
 */
export function toImageProxyUrl(imageKeyOrUri: string | null | undefined): string {
  if (!imageKeyOrUri) {
    return "/api/images/catalog-images/9843211.jpg";
  }
  let cleaned = imageKeyOrUri.trim();
  if (cleaned.startsWith("gs://")) {
    const withoutScheme = cleaned.slice(5);
    const slashIdx = withoutScheme.indexOf("/");
    cleaned = slashIdx >= 0 ? withoutScheme.slice(slashIdx + 1) : "";
  }
  cleaned = cleaned.replace(/^\/+/, "");
  if (cleaned.startsWith("api/images/")) {
    return `/${cleaned}`;
  }
  return `/api/images/${cleaned}`;
}

/**
 * Convert canonical stock status enum to crisp English badge copy.
 */
export function formatStockLabel(stockStatus: string, stockQty?: number): string {
  switch (stockStatus) {
    case "IN_STOCK":
      return typeof stockQty === "number" && stockQty > 0
        ? `In Stock (${stockQty})`
        : "In Stock";
    case "LOW_STOCK":
      return typeof stockQty === "number" && stockQty > 0
        ? `Low Stock (${stockQty} left)`
        : "Low Stock";
    case "PREORDER":
      return "Pre-Order";
    case "OUT_OF_STOCK":
      return "Out of Stock";
    default:
      return stockStatus || "In Stock";
  }
}
