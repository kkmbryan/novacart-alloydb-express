"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  Database,
  Flame,
  HardDrive,
  Layers,
  Loader2,
  MessageSquareText,
  RefreshCw,
  ShoppingBag,
  TrendingUp,
} from "lucide-react";
import type {
  CategoryMeta,
  IcebergRadarResponse,
  RadarRiskItem,
} from "@/lib/types";
import { fetchLakehouseRadar } from "@/lib/apiClient";
import {
  formatBytes,
  formatMs,
  formatPct,
  formatStockLabel,
  formatUsd,
  formatUsdCompact,
} from "@/lib/formatters";

export interface LakehouseRadarViewProps {
  categories: CategoryMeta[];
  onInspectSku: (item: RadarRiskItem) => void;
}

type RadarSortKey =
  | "stockout_risk_usd"
  | "gross_revenue_30d_usd"
  | "return_rate_12m_pct"
  | "stock_qty";

const ZERO_ETL_RADAR_SQL = `WITH iceberg_velocity AS (
  SELECT
    oh.product_id,
    SUM(oh.qty) AS units_sold_12m,
    ROUND(SUM(oh.qty * oh.unit_price_usd)::numeric, 2) AS gross_revenue_12m_usd,
    SUM(CASE WHEN oh.order_date >= CURRENT_DATE - 30 THEN oh.qty ELSE 0 END) AS units_sold_30d,
    ROUND(SUM(CASE WHEN oh.order_date >= CURRENT_DATE - 30 THEN oh.qty * oh.unit_price_usd ELSE 0 END)::numeric, 2) AS gross_revenue_30d_usd,
    ROUND((SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric / NULLIF(SUM(oh.qty)::numeric, 0)) * 100.0, 2) AS return_rate_12m_pct
  FROM iceberg_order_history AS oh
  WHERE oh.order_date >= CURRENT_DATE - 365
  GROUP BY oh.product_id
)
SELECT pc.product_id, pc.sku_code, pc.title, pls.price_usd, pls.stock_qty,
       pls.stock_status, iv.units_sold_30d, iv.gross_revenue_30d_usd, iv.return_rate_12m_pct,
       GREATEST(0, (iv.units_sold_30d - pls.stock_qty) * pls.price_usd) AS stockout_risk_usd
FROM product_live_signals AS pls
JOIN product_catalog AS pc ON pc.product_id = pls.product_id
LEFT JOIN iceberg_velocity AS iv ON iv.product_id = pls.product_id
WHERE pls.stock_status IN ('LOW_STOCK', 'OUT_OF_STOCK') OR pls.stock_qty <= $2 OR pls.flash_sale_flag = TRUE
ORDER BY stockout_risk_usd DESC, iv.gross_revenue_30d_usd DESC LIMIT 30;`;

export function LakehouseRadarView({
  categories,
  onInspectSku,
}: LakehouseRadarViewProps) {
  const [selectedCategory, setSelectedCategory] = useState<number | null>(null);
  const [lowStockThreshold, setLowStockThreshold] = useState(25);
  const [sortBy, setSortBy] = useState<RadarSortKey>("stockout_risk_usd");
  const [sortAsc, setSortAsc] = useState(false);
  const [subView, setSubView] = useState<"risk" | "leaderboard">("risk");

  const [data, setData] = useState<IcebergRadarResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSql, setShowSql] = useState(false);

  const loadRadar = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const resp = await fetchLakehouseRadar(
        {
          l1_category_id: selectedCategory,
          low_stock_threshold: lowStockThreshold,
          limit: 30,
        },
        signal
      );
      setData(resp);
    } catch (err: unknown) {
      if (!signal?.aborted) {
        setError(
          err instanceof Error
            ? err.message
            : "Failed to query Direct Iceberg Lakehouse Radar."
        );
      }
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    const ctrl = new AbortController();
    void loadRadar(ctrl.signal);
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCategory, lowStockThreshold]);

  const sortedRiskItems = useMemo(() => {
    if (!data?.risk_items) return [];
    const copy = [...data.risk_items];
    copy.sort((a, b) => {
      const av = a[sortBy] ?? 0;
      const bv = b[sortBy] ?? 0;
      return sortAsc ? Number(av) - Number(bv) : Number(bv) - Number(av);
    });
    return copy;
  }, [data, sortBy, sortAsc]);

  const avgReturnPct = useMemo(() => {
    const rows = data?.risk_items ?? [];
    if (rows.length === 0) return 0;
    const sum = rows.reduce((acc, r) => acc + r.return_rate_12m_pct, 0);
    return sum / rows.length;
  }, [data]);

  const toggleSort = (key: RadarSortKey) => {
    if (sortBy === key) {
      setSortAsc((prev) => !prev);
    } else {
      setSortBy(key);
      setSortAsc(key === "stock_qty");
    }
  };

  return (
    <section
      data-testid="lakehouse-radar-view"
      aria-label="Direct Iceberg Lakehouse Merchandising Radar"
      className="space-y-5"
    >
      {/* Header Banner */}
      <div className="rounded-2xl border border-[#DFE6EA] bg-white p-5 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-extrabold text-indigo-800">
                <Layers className="h-3.5 w-3.5" />
                Direct Iceberg Access · Zero-ETL HTAP
              </span>
              <span
                data-testid="radar-columnar-badge"
                className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                400 MB Columnar Engine Accelerated
              </span>
              {data && (
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-[11px] font-bold text-slate-700 tabular-nums">
                  {formatMs(data.sql_latency_ms)} SQL
                </span>
              )}
            </div>
            <h1 className="text-lg font-extrabold tracking-tight text-[#0B3F4A]">
              Lakehouse Merchandising Radar (OLTP Live Stock × 12-Month GCS
              Iceberg)
            </h1>
            <p className="max-w-3xl text-xs text-slate-500">
              Joins live operational inventory &amp; flash-sale signals in{" "}
              <code className="font-mono text-[#0F5C6E]">
                product_live_signals
              </code>{" "}
              directly against 250,000 historical Apache Iceberg v2 Parquet
              orders in private GCS — consuming <strong>0 B</strong> of AlloyDB
              Express disk.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedCategory ?? ""}
              onChange={(e) =>
                setSelectedCategory(
                  e.target.value ? Number(e.target.value) : null
                )
              }
              aria-label="Filter radar by department"
              className="rounded-xl border border-slate-200 bg-[#F7FAFB] px-3 py-2 text-xs font-semibold text-slate-800 focus:border-[#0F5C6E] focus:outline-none"
            >
              <option value="">All Departments</option>
              {categories.map((cat) => (
                <option key={cat.category_id} value={cat.category_id}>
                  {cat.name}
                </option>
              ))}
            </select>

            <label className="flex items-center gap-1.5 rounded-xl border border-slate-200 bg-[#F7FAFB] px-3 py-1.5 text-xs font-semibold text-slate-700">
              <span>Low Stock &le;</span>
              <input
                type="number"
                min={5}
                max={200}
                value={lowStockThreshold}
                onChange={(e) =>
                  setLowStockThreshold(Math.max(1, Number(e.target.value) || 25))
                }
                className="w-14 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-center font-mono text-xs font-bold"
              />
            </label>

            <button
              type="button"
              onClick={() => void loadRadar()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F5C6E] px-3.5 py-2 text-xs font-bold text-white hover:bg-[#0B3F4A] disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              />
              <span>Refresh HTAP</span>
            </button>
          </div>
        </div>
      </div>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-2xl border border-[#DFE6EA] bg-white p-4 shadow-card">
          <div className="flex items-center justify-between text-xs font-bold text-slate-500">
            <span>GCS Iceberg Orders</span>
            <ShoppingBag className="h-4 w-4 text-indigo-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-slate-900 tabular-nums">
            250,000
          </div>
          <p className="mt-1 text-[11px] text-slate-500">
            Apache Iceberg v2 Parquet (iceberg_order_history)
          </p>
        </div>

        <div className="rounded-2xl border border-[#DFE6EA] bg-white p-4 shadow-card">
          <div className="flex items-center justify-between text-xs font-bold text-slate-500">
            <span>GCS Iceberg Reviews</span>
            <MessageSquareText className="h-4 w-4 text-[#0F5C6E]" />
          </div>
          <div className="mt-2 text-2xl font-black text-slate-900 tabular-nums">
            50,000
          </div>
          <p className="mt-1 text-[11px] text-slate-500">
            Zero-ETL buyer reviews (iceberg_customer_reviews)
          </p>
        </div>

        <div className="rounded-2xl border border-emerald-200 bg-emerald-50/40 p-4 shadow-card">
          <div className="flex items-center justify-between text-xs font-bold text-emerald-800">
            <span>AlloyDB Local Disk Used</span>
            <HardDrive className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-2 text-2xl font-black text-emerald-700 tabular-nums">
            {formatBytes(data?.iceberg_orders_local_disk_bytes ?? 0)}
          </div>
          <p className="mt-1 text-[11px] text-emerald-800/80">
            Protects 2 GB Free Tier &amp; 20 GB Express cap
          </p>
        </div>

        <div className="rounded-2xl border border-coral-200 bg-coral-50/40 p-4 shadow-card">
          <div className="flex items-center justify-between text-xs font-bold text-coral-800">
            <span>High-Risk / Low-Stock SKUs</span>
            <AlertTriangle className="h-4 w-4 text-[#D96B27]" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-black text-coral-700 tabular-nums">
              {data?.flagged_sku_count ?? 0}
            </span>
            <span className="font-mono text-xs font-bold text-slate-600 tabular-nums">
              ({formatUsdCompact(data?.total_stockout_risk_usd ?? 0)} risk)
            </span>
          </div>
          <p className="mt-1 text-[11px] text-coral-800/80">
            Avg 12m return rate: {formatPct(avgReturnPct)}
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-800">
          {error}
        </div>
      )}

      {/* Sortable Risk Table / 90d Revenue Leaderboard Switch */}
      <div className="overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#DFE6EA] bg-slate-50/70 px-4 py-3">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSubView("risk")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-colors ${
                subView === "risk"
                  ? "bg-[#0B3F4A] text-white"
                  : "text-slate-600 hover:bg-slate-200/70"
              }`}
            >
              <Database className="h-3.5 w-3.5" />
              <span>Stockout &amp; Return Risk ({sortedRiskItems.length})</span>
            </button>
            <button
              type="button"
              onClick={() => setSubView("leaderboard")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-colors ${
                subView === "leaderboard"
                  ? "bg-[#0B3F4A] text-white"
                  : "text-slate-600 hover:bg-slate-200/70"
              }`}
            >
              <TrendingUp className="h-3.5 w-3.5" />
              <span>
                {data?.lookback_days ?? 90}-Day Top Revenue (
                {data?.revenue_leaderboard.length ?? 0})
              </span>
            </button>
          </div>
          <span className="text-[11px] text-slate-500">
            Click any SKU to inspect 12m Iceberg chart &amp; AI Review Pulse
          </span>
        </div>

        {loading && !data ? (
          <div className="flex flex-col items-center justify-center py-14 text-slate-500">
            <Loader2 className="mb-2 h-7 w-7 animate-spin text-[#0F5C6E]" />
            <p className="text-xs font-semibold">
              Executing Zero-ETL HTAP join across AlloyDB Express &amp; GCS
              Iceberg...
            </p>
          </div>
        ) : subView === "risk" ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#DFE6EA] bg-white text-[11px] font-bold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-3">Product / SKU</th>
                  <th className="px-3 py-3">Price (USD)</th>
                  <th className="px-3 py-3">
                    <button
                      type="button"
                      onClick={() => toggleSort("stock_qty")}
                      className="inline-flex items-center gap-1 hover:text-[#0B3F4A]"
                    >
                      <span>Live OLTP Stock</span>
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-3 py-3">
                    <button
                      type="button"
                      onClick={() => toggleSort("gross_revenue_30d_usd")}
                      className="inline-flex items-center gap-1 hover:text-[#0B3F4A]"
                    >
                      <span>30d Iceberg Rev</span>
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-3 py-3">12m Units</th>
                  <th className="px-3 py-3">
                    <button
                      type="button"
                      onClick={() => toggleSort("return_rate_12m_pct")}
                      className="inline-flex items-center gap-1 hover:text-[#0B3F4A]"
                    >
                      <span>12m Return %</span>
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                  <th className="px-3 py-3">Days Cover</th>
                  <th className="px-4 py-3 text-right">
                    <button
                      type="button"
                      onClick={() => toggleSort("stockout_risk_usd")}
                      className="inline-flex items-center gap-1 hover:text-[#0B3F4A]"
                    >
                      <span>30d Stockout Risk</span>
                      <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {sortedRiskItems.map((row) => {
                  const highReturn = row.return_rate_12m_pct >= 8;
                  const urgentStock =
                    row.stock_status === "OUT_OF_STOCK" ||
                    row.stock_qty <= 10 ||
                    (row.days_of_supply_est !== null &&
                      row.days_of_supply_est <= 10);

                  return (
                    <tr
                      key={row.product_id}
                      onClick={() => onInspectSku(row)}
                      className="cursor-pointer transition-colors hover:bg-nova-50/40"
                    >
                      <td className="px-4 py-3">
                        <div className="line-clamp-1 font-bold text-slate-900">
                          {row.title}
                        </div>
                        <div className="flex items-center gap-1.5 font-mono text-[10px] text-slate-400">
                          <span>{row.brand_name}</span>
                          <span>·</span>
                          <span>{row.sku_code}</span>
                          {row.flash_sale_flag && (
                            <span className="inline-flex items-center gap-0.5 rounded bg-coral-100 px-1.5 font-sans font-bold text-coral-700">
                              <Flame className="h-2.5 w-2.5" />
                              Flash
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3 font-bold text-slate-900 tabular-nums">
                        {formatUsd(row.price_usd)}
                      </td>
                      <td className="px-3 py-3">
                        <span
                          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                            urgentStock
                              ? "bg-rose-100 text-rose-800"
                              : "bg-amber-100 text-amber-900"
                          }`}
                        >
                          {formatStockLabel(row.stock_status, row.stock_qty)}
                        </span>
                      </td>
                      <td className="px-3 py-3 font-mono font-bold text-[#0B3F4A] tabular-nums">
                        {formatUsdCompact(row.gross_revenue_30d_usd)}
                        <span className="block text-[10px] font-normal text-slate-400">
                          {row.units_sold_30d} units
                        </span>
                      </td>
                      <td className="px-3 py-3 font-mono text-slate-700 tabular-nums">
                        {row.units_sold_12m.toLocaleString("en-US")}
                      </td>
                      <td className="px-3 py-3 font-mono font-bold tabular-nums">
                        <span
                          className={
                            highReturn ? "text-rose-600" : "text-emerald-700"
                          }
                        >
                          {formatPct(row.return_rate_12m_pct)}
                        </span>
                      </td>
                      <td className="px-3 py-3 font-mono text-slate-700 tabular-nums">
                        {row.days_of_supply_est !== null
                          ? `${row.days_of_supply_est.toFixed(1)}d`
                          : "—"}
                      </td>
                      <td className="px-4 py-3 text-right font-mono font-extrabold text-[#D96B27] tabular-nums">
                        {formatUsd(row.stockout_risk_usd)}
                      </td>
                    </tr>
                  );
                })}
                {sortedRiskItems.length === 0 && !loading && (
                  <tr>
                    <td
                      colSpan={8}
                      className="px-4 py-10 text-center text-xs text-slate-400"
                    >
                      No at-risk SKUs found for this filter threshold.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#DFE6EA] bg-white text-[11px] font-bold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-3">Product / SKU</th>
                  <th className="px-3 py-3">Price (USD)</th>
                  <th className="px-3 py-3">Live Stock</th>
                  <th className="px-3 py-3">Orders</th>
                  <th className="px-3 py-3">Units Sold</th>
                  <th className="px-3 py-3">Gross Revenue</th>
                  <th className="px-4 py-3 text-right">Return Rate</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.revenue_leaderboard ?? []).map((item) => (
                  <tr
                    key={item.product_id}
                    className="hover:bg-nova-50/40 transition-colors"
                  >
                    <td className="px-4 py-3">
                      <div className="font-bold text-slate-900 line-clamp-1">
                        {item.title}
                      </div>
                      <div className="font-mono text-[10px] text-slate-400">
                        {item.brand_name} · {item.sku_code}
                      </div>
                    </td>
                    <td className="px-3 py-3 font-bold tabular-nums">
                      {formatUsd(item.price_usd)}
                    </td>
                    <td className="px-3 py-3 text-slate-700">
                      {formatStockLabel(item.stock_status, item.stock_qty)}
                    </td>
                    <td className="px-3 py-3 font-mono tabular-nums">
                      {item.order_count.toLocaleString("en-US")}
                    </td>
                    <td className="px-3 py-3 font-mono tabular-nums">
                      {item.units_sold.toLocaleString("en-US")}
                    </td>
                    <td className="px-3 py-3 font-mono font-extrabold text-[#0B3F4A] tabular-nums">
                      {formatUsdCompact(item.gross_revenue_usd)}
                    </td>
                    <td className="px-4 py-3 text-right font-mono font-bold tabular-nums">
                      <span
                        className={
                          item.return_rate_pct > 7
                            ? "text-rose-600"
                            : "text-emerald-700"
                        }
                      >
                        {formatPct(item.return_rate_pct)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Expandable Zero-ETL SQL Proof */}
      <div className="overflow-hidden rounded-2xl border border-[#DFE6EA] bg-white shadow-card">
        <button
          type="button"
          onClick={() => setShowSql((prev) => !prev)}
          className="flex w-full items-center justify-between px-4 py-3 text-xs font-extrabold text-[#0B3F4A] hover:bg-slate-50"
        >
          <span className="inline-flex items-center gap-2">
            <Code2 className="h-4 w-4 text-indigo-600" />
            <span>Inspect Zero-ETL OLTP × Apache Iceberg SQL</span>
          </span>
          {showSql ? (
            <ChevronUp className="h-4 w-4" />
          ) : (
            <ChevronDown className="h-4 w-4" />
          )}
        </button>
        {showSql && (
          <pre className="max-h-72 overflow-auto bg-[#070D14] p-4 font-mono text-[11px] leading-relaxed text-slate-200 xray-scroll">
            {ZERO_ETL_RADAR_SQL}
          </pre>
        )}
      </div>
    </section>
  );
}
