import { describe, expect, it } from "vitest";
import {
  formatBytes,
  formatDiscountLabel,
  formatMs,
  formatPct,
  formatSalesCount,
  formatStockLabel,
  formatUsd,
  formatUsdCompact,
  formatUsdMicro,
  toImageProxyUrl,
} from "@/lib/formatters";

describe("NovaCart English & USD ($) Formatters", () => {
  it("formats USD prices accurately with $ symbol and two decimals", () => {
    expect(formatUsd(749)).toBe("$749.00");
    expect(formatUsd(1249.5)).toBe("$1,249.50");
    expect(formatUsd(-15.2)).toBe("-$15.20");
    expect(formatUsd(null)).toBe("$0.00");
    expect(formatUsd(399, { decimals: 0 })).toBe("$399");
  });

  it("formats compact USD analytics & micro AI costs", () => {
    expect(formatUsdCompact(142500)).toBe("$142.5k");
    expect(formatUsdCompact(1_250_000)).toBe("$1.25M");
    expect(formatUsdMicro(0.0004)).toBe("$0.0004");
  });

  it("formats discounts, sales velocity, latencies, bytes, and percentages", () => {
    expect(formatDiscountLabel(749, 849)).toBe("-12%");
    expect(formatDiscountLabel(100, 100)).toBeNull();
    expect(formatSalesCount(420)).toBe("420 sold/mo");
    expect(formatSalesCount(1450)).toBe("1.4k sold/mo");
    expect(formatSalesCount(0)).toBe("New Arrival");
    expect(formatMs(4.25)).toBe("4.25 ms");
    expect(formatMs(48.3)).toBe("48.3 ms");
    expect(formatMs(1420)).toBe("1.42 s");
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(280 * 1024 * 1024)).toBe("280.0 MB");
    expect(formatPct(4.32)).toBe("4.3%");
  });

  it("normalizes GCS URIs and relative keys to /api/images/ proxy URLs", () => {
    expect(
      toImageProxyUrl("gs://example-bucket/catalog-images/9843211.jpg")
    ).toBe("/api/images/catalog-images/9843211.jpg");
    expect(toImageProxyUrl("catalog-images/9843211.jpg")).toBe(
      "/api/images/catalog-images/9843211.jpg"
    );
    expect(formatStockLabel("LOW_STOCK", 6)).toBe("Low Stock (6 left)");
    expect(formatStockLabel("OUT_OF_STOCK", 0)).toBe("Out of Stock");
  });
});
