"use client";

import React from "react";
import {
  CheckCircle2,
  Database,
  Loader2,
  RefreshCw,
  Scale,
  ShieldCheck,
} from "lucide-react";
import type { ExpressTelemetryResponse } from "@/lib/types";
import { formatBytes } from "@/lib/formatters";

export interface GovernanceTabProps {
  telemetry: ExpressTelemetryResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

const PROMOTION_ROADMAP = [
  {
    stage: "Stage 1 · AlloyDB Express (Current)",
    scope:
      "1–2 vCPU ZONAL PG18, 15m auto-pause ($0/hr idle), 2 GB Free / 20 GB cap, 400 MB Columnar Engine",
    trigger: "Prototypes, PoCs, Hackathon & Dev/Staging",
  },
  {
    stage: "Stage 2 · 1-Click Promote to AlloyDB Standard Edition",
    scope:
      "Zero SQL or schema rewrite — adds REGIONAL HA, Read Pools, Continuous Backup/PITR, CMEK & >20 GB scale",
    trigger: "Production traffic SLA, multi-million SKU catalogs",
  },
];

export function GovernanceTab({
  telemetry,
  loading,
  error,
  onRefresh,
}: GovernanceTabProps) {
  return (
    <div data-testid="xray-governance-tab" className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5 text-xs font-extrabold text-white">
          <Scale className="h-4 w-4 text-cyan-400" />
          <span>Express Audit, Storage &amp; Promotion</span>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
        >
          {loading ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <RefreshCw className="h-3 w-3" />
          )}
          <span>Refresh Audit</span>
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Vector STORAGE EXTERNAL + HOT Isolation Audit */}
      {telemetry && (
        <div className="space-y-3">
          <div className="space-y-2.5 rounded-xl border border-slate-800 bg-slate-900 p-3.5">
            <h4 className="flex items-center gap-1.5 text-xs font-bold text-cyan-300">
              <ShieldCheck className="h-3.5 w-3.5" />
              Live PostgreSQL 18 Vector &amp; HOT Schema Audit
            </h4>

            <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
              <span
                className={`rounded-md px-2 py-0.5 font-bold ${
                  telemetry.all_vectors_external
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-amber-500/20 text-amber-300"
                }`}
              >
                All Vectors External:{" "}
                {telemetry.all_vectors_external ? "VERIFIED" : "CHECK"}
              </span>
              {telemetry.vector_storage_audit.map((v) => (
                <span
                  key={`${v.table_name}.${v.column_name}`}
                  className="rounded-md border border-slate-800 bg-slate-950 px-2 py-0.5 text-slate-200"
                >
                  {v.column_name}:{" "}
                  <strong className="text-emerald-300">
                    attstorage=&apos;{v.attstorage}&apos;
                  </strong>
                </span>
              ))}
            </div>

            {telemetry.table_storage.length > 0 && (
              <div className="space-y-1 pt-1">
                <div className="text-[10px] font-bold uppercase text-slate-400">
                  Per-Table Storage Breakdown (0 B Iceberg Proof)
                </div>
                {telemetry.table_storage.map((tbl) => (
                  <div
                    key={tbl.relation_name}
                    className="flex items-center justify-between rounded-lg bg-slate-950 px-2.5 py-1.5 font-mono text-[10px]"
                  >
                    <span className="text-slate-300">
                      {tbl.relation_name}{" "}
                      <span className="text-slate-500">
                        ({tbl.access_method ?? "heap"})
                      </span>
                    </span>
                    <span
                      className={
                        tbl.total_bytes === 0
                          ? "font-bold text-emerald-300"
                          : "text-cyan-300"
                      }
                    >
                      {tbl.total_bytes === 0
                        ? formatBytes(0)
                        : tbl.total_pretty}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Active PG18 Flags */}
          {Object.keys(telemetry.active_flags).length > 0 && (
            <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-900 p-3.5">
              <h4 className="text-xs font-bold text-white">
                Active AlloyDB Express PG18 Flags
              </h4>
              <div className="space-y-1 font-mono text-[10px]">
                {Object.entries(telemetry.active_flags).map(([k, v]) => (
                  <div
                    key={k}
                    className="flex items-center justify-between rounded bg-slate-950 px-2 py-1"
                  >
                    <span className="truncate pr-2 text-slate-300">{k}</span>
                    <span className="shrink-0 font-bold text-emerald-300">
                      {v}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Unified Single-Model Embedding Summary */}
      <div
        data-testid="governance-unified-embedding-card"
        className="space-y-1.5 rounded-xl border border-cyan-500/40 bg-cyan-950/30 p-3.5 text-[11px]"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-bold text-white">
            Unified gemini-embedding-2 (768-d Multimodal)
          </span>
          <span className="shrink-0 rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[9px] text-cyan-300">
            ScaNN SQ8 (Multimodal + Visual)
          </span>
        </div>
        <p className="text-[10px] leading-relaxed text-slate-300">
          Single-model{" "}
          <code className="font-mono text-cyan-200">gemini-embedding-2</code>{" "}
          unifies Text, Visual &amp; Dual-Track CIR in one 768-d vector space —
          eliminating dual-model drift while keeping all 10,000 SKUs compact
          inside AlloyDB Express (&lt;15% of 2 GB Free Tier).
        </p>
      </div>

      {/* Express -> Standard Edition Upgrade Path */}
      <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-900 p-3.5">
        <h4 className="flex items-center gap-1.5 text-xs font-bold text-emerald-300">
          <Database className="h-3.5 w-3.5" />
          AlloyDB Express → Standard Edition Upgrade Path
        </h4>
        <div className="space-y-2">
          {PROMOTION_ROADMAP.map((step) => (
            <div key={step.stage} className="flex items-start gap-2 text-[11px]">
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
              <div>
                <div className="font-bold text-white">{step.stage}</div>
                <div className="text-[10px] text-slate-400">
                  {step.scope} — <em>{step.trigger}</em>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
