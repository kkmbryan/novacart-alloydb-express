import React from "react";
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ProductCard } from "@/components/ProductCard";
import type { ProductSearchItem } from "@/lib/types";

const SAMPLE_COMBO_SKU: ProductSearchItem = {
  rank: 1,
  product_id: 9843211,
  sku_code: "DYSON-V15-DETECT",
  title: "Dyson V15 Detect Submarine Wet & Dry Cordless Vacuum",
  specs_short: "240AW suction, laser dust detection, HEPA",
  image_gcs_uri: "gs://example-bucket/catalog-images/9843211.jpg",
  image_key: "catalog-images/9843211.jpg",
  l1_category_id: 10,
  l1_category_name: "Electronics & Appliances",
  l2_category_id: 1001,
  brand_id: 1,
  brand_name: "Dyson",
  color_group: "silver",
  fulfillment_badge: "Express Delivery",
  price_usd: 749.0,
  original_price_usd: 849.0,
  promo_badge: "Best Seller",
  stock_qty: 45,
  stock_status: "IN_STOCK",
  stock_factor: 1.0,
  sales_30d: 420,
  rating_avg: 4.9,
  rating_count: 312,
  flash_sale_flag: true,
  ai_if_passed: true,
  iceberg_units_30d: 185,
  iceberg_return_rate_12m_pct: 2.4,
  ai_review_consensus:
    "Buyers praise whisper-quiet eco mode and laser dust visibility on hardwood.",
};

describe("ProductCard (English USD + Combo Enrichment + Smart Compare)", () => {
  it("renders USD price, discount badge, English tags, and Combo Iceberg/AI strip", () => {
    const onSelect = vi.fn();
    const onToggleCompare = vi.fn();

    render(
      <ProductCard
        item={SAMPLE_COMBO_SKU}
        onSelectProduct={onSelect}
        onToggleCompare={onToggleCompare}
      />
    );

    expect(screen.getByTestId("product-price-9843211")).toHaveTextContent(
      "$749.00"
    );
    expect(screen.getByText("$849.00")).toBeInTheDocument();
    expect(screen.getByText("-12%")).toBeInTheDocument();
    expect(screen.getByText("Best Seller")).toBeInTheDocument();
    expect(screen.getByText("Flash Deal")).toBeInTheDocument();
    expect(screen.getByText("Express Delivery")).toBeInTheDocument();

    // Combo enrichment strip (ai.if() + Iceberg + ai.agg_summarize())
    const comboStrip = screen.getByTestId("combo-metrics-9843211");
    expect(comboStrip).toHaveTextContent("ai.if() Verified");
    expect(comboStrip).toHaveTextContent("185 sold / 30d");
    expect(comboStrip).toHaveTextContent("2.4% returns");
    expect(comboStrip).toHaveTextContent("whisper-quiet eco mode");

    // Compare button triggers selection without opening product modal
    fireEvent.click(screen.getByTestId("compare-checkbox-9843211"));
    expect(onToggleCompare).toHaveBeenCalledWith(SAMPLE_COMBO_SKU);
    expect(onSelect).not.toHaveBeenCalled();

    // Quick links open specific modal tabs
    fireEvent.click(screen.getByText("Iceberg Analytics"));
    expect(onSelect).toHaveBeenCalledWith(SAMPLE_COMBO_SKU, "iceberg");
  });
});
