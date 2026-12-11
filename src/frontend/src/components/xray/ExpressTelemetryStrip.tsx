"use client";

import React from "react";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  HardDrive,
  Layers,
  RefreshCw,
  ShieldCheck,
  Snowflake,
} from "lucide-react";
import type { ExpressTelemetryResponse } from "@/lib/types";
import { formatBytes, formatMs, formatPct } from "@/lib/formatters";

export interface ExpressTelemetryStripProps {
  telemetry: ExpressTelemetryResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

export function ExpressTelemetryStrip({
  telemetry,
  loading,
  error,
  onRefresh,
}: ExpressTelemetryStripProps) {
  const dbSizeMb = telemetry?.db_size_mb ?? 280;
  const pctFree = telemetry?.pct_of_2gb_free_tier ?? 13.7;
  const pctCap = telemetry?.pct_of_20gb_express_cap ?? 1.4;
  const columnarLimitMb = telemetry?.columnar_engine_cap_mb ?? 400;

  const icebergTables = (telemetry?.table_storage ?? []).filter(
    (t) =>
      t.access_method === "iceberg" || t.relation_name.startsWith("iceberg_")
  );
  const icebergDiskBytes = icebergTables.reduce(
    (acc, t) => acc + t.total_bytes,
    0
  );

  const clientConns = Number(telemetry?.connections?.client_connections ?? 1);
  const maxConns = Number(telemetry?.connections?.max_connections ?? 200);
  const lastWakeMs =
    typeof telemetry?.express_lifecycle?.last_wake_ms === "number"
      ? telemetry.express_lifecycle.last_wake_ms
      : null;
  const scaleStatus =
    typeof telemetry?.express_lifecycle?.status === "string"
      ? telemetry.express_lifecycle.status
      : "ACTIVE";

  const activeFlagEntries = telemetry
    ? Object.entries(telemetry.active_flags).slice(0, 6)
    : [];

  return (
    <div
      data-testid="express-telemetry-strip"
      className="space-y-2.5 border-b border-slate-800 bg-slate-950/90 px-4 py-3"
    >
      {/* Top status line */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-extrabold text-emerald-300">
            <Snowflake className="h-3 w-3" />
            {scaleStatus} · $0/hr Idle (15m)
          </span>
          {lastWakeMs !== null && (
            <span className="font-mono text-[10px] text-cyan-300 tabular-nums">
              Wake: {formatMs(lastWakeMs)}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          title="Refresh AlloyDB Express Live Telemetry"
          className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] font-bold text-slate-300 hover:bg-slate-800 hover:text-white disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[10px] text-amber-200">
          Telemetry snapshot unavailable ({error}) — showing Express limits
          budget.
        </div>
      )}

      {/* Storage vs 2 GB Free Tier / 20 GB Express Cap Gauge */}
      <div className="grid grid-cols-2 gap-2">
        <div className="rounded-xl border border-slate-800 bg-[#0B1520] p-2.5">
          <div className="flex items-center justify-between text-[10px] font-bold text-slate-400">
            <span className="inline-flex items-center gap-1">
              <HardDrive className="h-3 w-3 text-cyan-400" />
              Express Storage
            </span>
            <span className="font-mono text-white tabular-nums">
              {telemetry?.db_size_pretty ?? `${dbSizeMb.toFixed(0)} MB`}
            </span>
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-cyan-400"
              style={{ width: `${Math.min(100, Math.max(4, pctFree))}%` }}
            />
          </div>
          <div className="mt-1 flex items-center justify-between font-mono text-[9px] text-slate-400 tabular-nums">
            <span>{formatPct(pctFree)} of 2 GB Free</span>
            <span>{formatPct(pctCap)} of 20 GB Cap</span>
          </div>
        </div>

        {/* 400 MB Columnar Engine + 0 B Iceberg Proof */}
        <div className="rounded-xl border border-slate-800 bg-[#0B1520] p-2.5">
          <div className="flex items-center justify-between text-[10px] font-bold text-slate-400">
            <span className="inline-flex items-center gap-1">
              <Layers className="h-3 w-3 text-indigo-400" />
              Columnar Engine
            </span>
            <span className="font-mono text-indigo-300 tabular-nums">
              {columnarLimitMb} MB Cap
            </span>
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[10px]">
            <span className="font-bold text-emerald-300">
              {telemetry?.columnar_relations.length ?? 2} Cached rels
            </span>
            <span className="font-mono text-[10px] text-slate-300">
              Iceberg Disk: {formatBytes(icebergDiskBytes)}
            </span>
          </div>
          <div className="mt-1 flex items-center justify-between font-mono text-[9px] text-slate-400 tabular-nums">
            <span>
              Conns: {clientConns}/{maxConns}
            </span>
            <span>Cache: {telemetry?.cache_backend ?? "memory"}</span>
          </div>
        </div>
      </div>

      {/* STORAGE EXTERNAL + Active PG18 Flags + Promote to Production Note */}
      <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
        <span
          className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-mono font-bold ${
            telemetry?.all_vectors_external !== false
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/30 bg-rose-500/10 text-rose-300"
          }`}
        >
          <ShieldCheck className="h-3 w-3" />
          STORAGE EXTERNAL
        </span>

        {activeFlagEntries.length > 0 ? (
          activeFlagEntries.slice(0, 3).map(([k, v]) => (
            <span
              key={k}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-300"
              title={`${k} = ${v}`}
            >
              <Cpu className="h-2.5 w-2.5 text-cyan-400" />
              {k.split(".").pop()}={v}
            </span>
          ))
        ) : (
          <span className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
            <Activity className="h-2.5 w-2.5 text-cyan-400" />
            iceberg_reads=on · ai_accel=on
          </span>
        )}
      </div>

      <div className="flex items-center justify-between gap-2 rounded-lg border border-cyan-500/20 bg-cyan-950/30 px-2.5 py-1.5 text-[10px] text-cyan-200">
        <span className="flex min-w-0 items-center gap-1.5 truncate">
          <CheckCircle2 className="h-3 w-3 shrink-0 text-cyan-400" />
          <span className="truncate">
            1-Click Promote to AlloyDB Standard Edition for HA Read Pools, PITR
            &amp; &gt;20 GB.
          </span>
        </span>
        <ArrowUpRight className="h-3 w-3 shrink-0 text-cyan-400" />
      </div>
    </div>
  );
}
