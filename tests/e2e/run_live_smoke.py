#!/usr/bin/env python3
"""NovaCart AlloyDB Express — Live End-to-End API Smoke & Pillar Verification Suite.

100% Public-Only & Parameterized (ZERO hardcoded GCP project IDs, URLs, emails, or secrets).

Verifies all 12 NovaCart Use Cases (UC-01 through UC-12) and all 4 Hackathon Pillars live
against a deployed private Cloud Run backend via OIDC identity tokens:
  1.  Deep Health Probe (`GET /api/v1/health?deep=true`)
  2.  Catalog Facets & Curated Demo Presets
  3.  UC-01 Exact SKU / Model Routing & Selective Gating (`Dyson V15`, `RTX 5080`, `9843211`)
  4.  UC-02 Pain-Point Natural Language + BM25 vs GA Toggle + Split Profile A
  5.  UC-03 Filtered Hybrid Search (100% Facet Precision) + Live EXPLAIN ANALYZE
  6.  UC-04 Business Fusion (`alpha=0.0` vs `alpha=0.20`) & Anti-Hijack Floor Gate
  7.  UC-05 Live Flash-Sale HOT-Update Isolation (`delta_hot_upd >= 1`, `delta_vectors_upd == 0`)
  8.  UC-06 & UC-07 Visual Search (Tier 1) + Dual-Track CIR vs Pure Vector CIR
  9.  UC-08 In-SQL AI Semantic Filter (`ai.if()`) + Live Smart Batching A/B Benchmark (OFF vs ON)
  10. UC-09 Direct Iceberg Product Analytics + AI Review Pulse (Cold + Cached < 50 ms)
  11. UC-10 Lakehouse Merchandising Radar (Zero-ETL HTAP, 0 B Local Disk)
  12. UC-11 AI Catalog Studio (`ai.classify`/`ai.extract`/`ai.generate`) + Smart Compare
  13. UC-12 Ultimate Best Combo + Recall@50 + Express Telemetry + 429/Timeout Chaos CB
            + Cached Top-300 Pagination + 10 Consecutive Uncached Searches

Usage:
  GCP_PROJECT_ID=<your-project-id> \\
  BACKEND_URL=https://<your-backend-service>.a.run.app \\
  IMPERSONATE_SA=sa-novacart-frontend@<your-project-id>.iam.gserviceaccount.com \\
    python3 tests/e2e/run_live_smoke.py
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CheckResult:
    check_id: str
    name: str
    passed: bool
    duration_ms: float
    summary: str
    metrics: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


class LiveSmokeClient:
    """Zero-dependency stdlib HTTP client authenticated via Cloud Run OIDC ID token."""

    def __init__(
        self,
        backend_url: str,
        id_token: str,
        timeout_s: float = 90.0,
    ) -> None:
        self.backend_url = backend_url.rstrip("/")
        self.id_token = id_token
        self.timeout_s = timeout_s

    def request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> tuple[int, dict[str, Any], float]:
        url = f"{self.backend_url}{path}"
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        headers = {
            "Authorization": f"Bearer {self.id_token}",
            "Accept": "application/json",
        }
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method.upper())
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s or self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                body = json.loads(raw) if raw.strip() else {}
                return resp.status, body, elapsed_ms
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            try:
                body = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                body = {"raw_body": raw[:500]}
            return exc.code, body, elapsed_ms


def _run_gcloud(args: list[str]) -> str:
    env = dict(os.environ)
    env["CLOUDSDK_CORE_DISABLE_PROMPTS"] = "1"
    proc = subprocess.run(
        ["gcloud", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"gcloud {' '.join(args[:4])} failed (rc={proc.returncode}): {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def resolve_backend_url(args: argparse.Namespace) -> str:
    url = (args.backend_url or os.environ.get("BACKEND_URL", "")).strip()
    if url:
        return url.rstrip("/")
    project_id = (args.project_id or os.environ.get("GCP_PROJECT_ID", "")).strip()
    region = (args.region or os.environ.get("GCP_REGION", "us-west1")).strip()
    if not project_id:
        raise RuntimeError(
            "BACKEND_URL is not set and GCP_PROJECT_ID is missing. "
            "Pass --backend-url / BACKEND_URL or set GCP_PROJECT_ID."
        )
    return _run_gcloud(
        [
            "run",
            "services",
            "describe",
            "novacart-backend",
            f"--project={project_id}",
            f"--region={region}",
            "--format=value(status.url)",
        ]
    ).rstrip("/")


def resolve_id_token(args: argparse.Namespace, backend_url: str) -> str:
    token = (args.id_token or os.environ.get("ID_TOKEN", "")).strip()
    if token:
        return token

    impersonate_sa = (args.impersonate_sa or os.environ.get("IMPERSONATE_SA", "")).strip()
    project_id = (args.project_id or os.environ.get("GCP_PROJECT_ID", "")).strip()

    if not impersonate_sa and project_id:
        impersonate_sa = f"sa-novacart-frontend@{project_id}.iam.gserviceaccount.com"

    if impersonate_sa:
        try:
            return _run_gcloud(
                [
                    "auth",
                    "print-identity-token",
                    f"--impersonate-service-account={impersonate_sa}",
                    f"--audiences={backend_url}",
                ]
            )
        except Exception as exc:
            print(
                f"[WARN] Impersonated OIDC mint for {impersonate_sa} failed ({exc}); "
                "falling back to active gcloud identity token.",
                file=sys.stderr,
            )

    return _run_gcloud(["auth", "print-identity-token", f"--audiences={backend_url}"])


class NovaCartSmokeRunner:
    """Executes all 13 live NovaCart E2E verification journeys with strict reporting."""

    def __init__(self, client: LiveSmokeClient) -> None:
        self.client = client
        self.results: list[CheckResult] = []
        self.shared: dict[str, Any] = {}

    def run_check(self, check_id: str, name: str, fn) -> CheckResult:
        t0 = time.perf_counter()
        try:
            summary, metrics = fn()
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            res = CheckResult(
                check_id=check_id,
                name=name,
                passed=True,
                duration_ms=elapsed,
                summary=summary,
                metrics=metrics,
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            res = CheckResult(
                check_id=check_id,
                name=name,
                passed=False,
                duration_ms=elapsed,
                summary=f"FAILED: {exc}",
                error=str(exc),
            )
        self.results.append(res)
        tag = "PASS" if res.passed else "FAIL"
        print(f"[{tag}] {res.check_id} | {res.name} ({res.duration_ms:.1f} ms)")
        print(f"       {res.summary}")
        return res

    # ------------------------------------------------------------------
    # 1. Deep Health Probe
    # ------------------------------------------------------------------
    def check_01_deep_health(self) -> tuple[str, dict[str, Any]]:
        status, body, rtt_ms = self.client.request_json(
            "GET", "/api/v1/health", params={"deep": "true"}
        )
        assert status == 200, f"HTTP {status}: {body}"
        assert body.get("status") == "OK", f"status={body.get('status')}"
        assert body.get("cache_backend") == "memory", f"cache_backend={body.get('cache_backend')}"
        alloydb = body.get("alloydb") or {}
        assert alloydb.get("status") == "OK", f"alloydb.status={alloydb.get('status')}"
        prod_cnt = int((alloydb.get("details") or {}).get("product_count") or 0)
        assert prod_cnt == 10000, f"expected product_count=10000, got {prod_cnt}"
        ir = body.get("intent_router") or {}
        total_terms = int(ir.get("total_terms") or 0)
        assert ir.get("initialized") is True, f"intent_router not initialized: {ir}"
        assert total_terms >= 600, f"expected intent_router.total_terms >= 600, got {total_terms}"
        metrics = {
            "http_rtt_ms": rtt_ms,
            "alloydb_latency_ms": alloydb.get("latency_ms"),
            "product_count": prod_cnt,
            "cache_backend": body.get("cache_backend"),
            "intent_router_terms": total_terms,
            "pg_version": (alloydb.get("details") or {}).get("pg_version"),
            "auth_mode": (alloydb.get("details") or {}).get("auth_mode"),
            "embedding_profile": (body.get("active_embedding_profile") or {}).get("model_id"),
        }
        return (
            f"status=OK, products={prod_cnt}, cache=memory, router_terms={total_terms}, "
            f"db_ms={alloydb.get('latency_ms')}, rtt_ms={rtt_ms}",
            metrics,
        )

    # ------------------------------------------------------------------
    # 2. Catalog Facets & Curated Presets
    # ------------------------------------------------------------------
    def check_02_facets_and_presets(self) -> tuple[str, dict[str, Any]]:
        s1, facets, rtt1 = self.client.request_json("GET", "/api/v1/catalog/facets")
        assert s1 == 200, f"facets HTTP {s1}: {facets}"
        assert int(facets.get("total_skus") or 0) == 10000, f"total_skus={facets.get('total_skus')}"
        cats = facets.get("categories") or []
        brands = facets.get("top_brands") or []
        colors = facets.get("colors") or []
        assert len(cats) >= 8, f"expected >= 8 L1 categories, got {len(cats)}"
        assert len(brands) >= 10, f"expected >= 10 top_brands, got {len(brands)}"
        assert len(colors) >= 5, f"expected >= 5 color groups, got {len(colors)}"
        self.shared["facets"] = facets

        s2, photos_resp, rtt2 = self.client.request_json("GET", "/api/v1/presets/query-photos")
        assert s2 == 200, f"query-photos HTTP {s2}: {photos_resp}"
        photos = photos_resp.get("photos") or []
        assert len(photos) >= 6, f"expected >= 6 preset query photos, got {len(photos)}"

        s3, scen_resp, rtt3 = self.client.request_json("GET", "/api/v1/presets/demo-scenarios")
        assert s3 == 200, f"demo-scenarios HTTP {s3}: {scen_resp}"
        for group in ("best_combo", "ai_search", "ai_functions", "direct_iceberg"):
            assert len(scen_resp.get(group) or []) >= 1, f"empty demo scenario group: {group}"

        metrics = {
            "total_skus": facets.get("total_skus"),
            "in_stock_skus": facets.get("in_stock_skus"),
            "l1_categories": len(cats),
            "top_brands": len(brands),
            "colors": len(colors),
            "preset_photos": len(photos),
            "demo_scenarios": len(scen_resp.get("all_scenarios") or []),
            "facets_rtt_ms": rtt1,
            "photos_rtt_ms": rtt2,
            "scenarios_rtt_ms": rtt3,
        }
        return (
            f"facets={len(cats)} L1 / {len(brands)} brands / {len(colors)} colors, "
            f"photos={len(photos)}, scenarios={metrics['demo_scenarios']}",
            metrics,
        )

    # ------------------------------------------------------------------
    # 3. UC-01 Exact SKU / Model Routing & Selective Gating
    # ------------------------------------------------------------------
    def check_03_uc01_exact_sku(self) -> tuple[str, dict[str, Any]]:
        cases = [
            ("Dyson V15", lambda top: "dyson" in top["title"].lower() and "v15" in top["title"].lower()),
            ("RTX 5080", lambda top: "rtx" in (top["title"] + " " + top["sku_code"]).lower() and "5080" in (top["title"] + " " + top["sku_code"]).lower()),
            ("9843211", lambda top: int(top["product_id"]) == 9843211),
        ]
        per_query: dict[str, Any] = {}
        for query, matcher in cases:
            status, body, rtt_ms = self.client.request_json(
                "POST",
                "/api/v1/search/text",
                payload={
                    "query": query,
                    "lexical_mode": "bm25",
                    "selective_gating": True,
                    "bypass_cache": True,
                },
            )
            assert status == 200, f"query={query!r} HTTP {status}: {body}"
            items = body.get("items") or []
            assert len(items) >= 1, f"query={query!r} returned 0 items"
            top1 = items[0]
            assert matcher(top1), (
                f"query={query!r} rank #1 mismatch: pid={top1.get('product_id')} "
                f"sku={top1.get('sku_code')} title={top1.get('title')!r}"
            )
            xray = body.get("xray") or {}
            wf = xray.get("waterfall_ms") or {}
            assert xray.get("intent") == "EXACT_SKU_MODEL", (
                f"query={query!r} expected EXACT_SKU_MODEL, got {xray.get('intent')}"
            )
            router_ms = float(wf.get("intent_router_ms") or 0.0)
            assert router_ms < 5.0, f"query={query!r} intent_router_ms={router_ms} >= 5 ms"
            assert xray.get("ai_rank_status") == "SKIPPED_SELECTIVE_GATING", (
                f"query={query!r} expected ai_rank SKIPPED_SELECTIVE_GATING, got {xray.get('ai_rank_status')}"
            )
            per_query[query] = {
                "rank1_pid": top1["product_id"],
                "rank1_title": top1["title"],
                "intent": xray["intent"],
                "router_ms": router_ms,
                "sql_ms": wf.get("alloydb_hybrid_sql_ms"),
                "backend_ms": wf.get("total_backend_ms"),
                "ai_rank_status": xray["ai_rank_status"],
                "rtt_ms": rtt_ms,
            }

        summary = "; ".join(
            f"{q}->#{d['rank1_pid']} (router={d['router_ms']}ms, sql={d['sql_ms']}ms)"
            for q, d in per_query.items()
        )
        return summary, per_query

    # ------------------------------------------------------------------
    # 4. UC-02 Pain-Point Natural Language + BM25 vs GA Toggle
    # ------------------------------------------------------------------
    def check_04_uc02_pain_point_bm25_vs_ga(self) -> tuple[str, dict[str, Any]]:
        query = "quiet energy saving dehumidifier for small apartment"
        mode_metrics: dict[str, Any] = {}

        for lex_mode in ("bm25", "ga"):
            status, body, rtt_ms = self.client.request_json(
                "POST",
                "/api/v1/search/text",
                payload={
                    "query": query,
                    "lexical_mode": lex_mode,
                    "selective_gating": True,
                    "bypass_cache": True,
                },
            )
            assert status == 200, f"mode={lex_mode} HTTP {status}: {body}"
            items = body.get("items") or []
            assert len(items) >= 3, f"mode={lex_mode} returned < 3 items ({len(items)})"
            xray = body.get("xray") or {}
            wf = xray.get("waterfall_ms") or {}
            assert xray.get("lexical_mode") == lex_mode, f"expected lexical_mode={lex_mode}"
            assert xray.get("active_embedding_model") == "gemini-embedding-2", (
                f"Unified Gemini Embedding 2 mismatch: {xray.get('active_embedding_model')}"
            )
            assert xray.get("ai_rank_status") == "TRIGGERED", (
                f"mode={lex_mode} expected ai_rank TRIGGERED, got {xray.get('ai_rank_status')} "
                f"(intent={xray.get('intent')}, fault={xray.get('fault_injected')})"
            )
            top5 = items[:5]
            dehum_hits = sum(
                1 for it in top5 if "dehumidifier" in (it["title"] + " " + it["specs_short"]).lower()
            )
            assert dehum_hits >= 3, (
                f"mode={lex_mode} expected >=3 dehumidifiers in Top-5, got {dehum_hits}: "
                f"{[it['title'] for it in top5]}"
            )
            mode_metrics[lex_mode] = {
                "intent": xray.get("intent"),
                "lexical_badge": xray.get("lexical_badge"),
                "embedding_model": xray.get("active_embedding_model"),
                "embedding_region": xray.get("active_embedding_region"),
                "ai_rank_status": xray.get("ai_rank_status"),
                "sql_ms": wf.get("alloydb_hybrid_sql_ms"),
                "ai_rank_ms": wf.get("ai_rank_ms"),
                "backend_ms": wf.get("total_backend_ms"),
                "rtt_ms": rtt_ms,
                "dehumidifiers_in_top5": dehum_hits,
                "rank1_title": top5[0]["title"],
            }

        b = mode_metrics["bm25"]
        g = mode_metrics["ga"]
        return (
            f"BM25: {b['dehumidifiers_in_top5']}/5 dehumidifiers (sql={b['sql_ms']}ms, ai.rank={b['ai_rank_ms']}ms) | "
            f"GA: {g['dehumidifiers_in_top5']}/5 dehumidifiers (sql={g['sql_ms']}ms, ai.rank={g['ai_rank_ms']}ms)",
            mode_metrics,
        )

    # ------------------------------------------------------------------
    # 5. UC-03 Filtered Hybrid Search + Live EXPLAIN ANALYZE
    # ------------------------------------------------------------------
    def check_05_uc03_filtered_hybrid_and_explain(self) -> tuple[str, dict[str, Any]]:
        facets = self.shared.get("facets")
        if not facets:
            _, facets, _ = self.client.request_json("GET", "/api/v1/catalog/facets")

        nike_brand_id: int | None = None
        for b in facets.get("top_brands") or []:
            if str(b.get("brand_name", "")).strip().lower() == "nike":
                nike_brand_id = int(b["brand_id"])
                break
        # /api/v1/catalog/facets top_brands returns top 40 brands by SKU count;
        # hero brands with fewer SKUs are discovered dynamically via search.
        if nike_brand_id is None:
            s_disc, disc_body, _ = self.client.request_json(
                "POST",
                "/api/v1/search/text",
                payload={"query": "Nike running shoes", "lexical_mode": "bm25", "bypass_cache": True},
            )
            assert s_disc == 200, f"Nike brand discovery search HTTP {s_disc}: {disc_body}"
            for it in disc_body.get("items") or []:
                if str(it.get("brand_name", "")).strip().lower() == "nike":
                    nike_brand_id = int(it["brand_id"])
                    break
        assert nike_brand_id is not None, "Nike brand_id not found in catalog facets or search results"

        footwear_l1_id: int | None = None
        for c in facets.get("categories") or []:
            cname = str(c.get("name", "")).lower()
            if "footwear" in cname or "shoes" in cname or "bags" in cname:
                footwear_l1_id = int(c["category_id"])
                break
        assert footwear_l1_id is not None, "Footwear L1 category_id not found in catalog facets"

        status, body, rtt_ms = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "Nike running shoes",
                "lexical_mode": "bm25",
                "l1_category_id": footwear_l1_id,
                "brand_id": nike_brand_id,
                "bypass_cache": True,
            },
        )
        assert status == 200, f"filtered search HTTP {status}: {body}"
        items = body.get("items") or []
        assert len(items) >= 1, "Nike running shoes filtered search returned 0 items"
        bad_facets = [
            it["product_id"]
            for it in items
            if int(it["l1_category_id"]) != footwear_l1_id or int(it["brand_id"]) != nike_brand_id
        ]
        assert not bad_facets, f"Facet precision < 100%; mismatched product_ids: {bad_facets}"

        # EXPLAIN #1: Exact filtered search session (brand + L1 -> co-located inline/pre-filter)
        session_id = (body.get("xray") or {}).get("query_session_id")
        s_exp1, exp1, _ = self.client.request_json(
            "POST",
            "/api/v1/diagnostics/explain",
            payload={"target": "search", "query_session_id": session_id},
        )
        assert s_exp1 == 200, f"EXPLAIN session HTTP {s_exp1}: {exp1}"
        assert exp1.get("inline_filter_verified") is True or exp1.get("scann_used") is True, (
            f"EXPLAIN #1 neither inline_filter_verified nor scann_used: {exp1.get('scan_nodes')}"
        )

        # EXPLAIN #2: Broad hybrid search confirming ScaNN index scan + BM25 index scan
        s_exp2, exp2, _ = self.client.request_json(
            "POST",
            "/api/v1/diagnostics/explain",
            payload={
                "target": "search",
                "query": "lightweight cushioned running shoes",
                "lexical_mode": "bm25",
            },
        )
        assert s_exp2 == 200, f"EXPLAIN ScaNN HTTP {s_exp2}: {exp2}"
        assert exp2.get("scann_used") is True, (
            f"EXPLAIN #2 expected scann_used=True, got scan_nodes={exp2.get('scan_nodes')}"
        )
        assert exp2.get("bm25_index_used") is True, (
            f"EXPLAIN #2 expected bm25_index_used=True, got scan_nodes={exp2.get('scan_nodes')}"
        )

        metrics = {
            "brand_id": nike_brand_id,
            "l1_category_id": footwear_l1_id,
            "returned_items": len(items),
            "facet_precision_pct": 100.0,
            "search_rtt_ms": rtt_ms,
            "explain_brand_l1": {
                "scann_used": exp1.get("scann_used"),
                "inline_filter_verified": exp1.get("inline_filter_verified"),
                "vector_scan_node": exp1.get("vector_scan_node"),
                "bm25_index_used": exp1.get("bm25_index_used"),
                "execution_time_ms": exp1.get("execution_time_ms"),
            },
            "explain_l1_scann": {
                "scann_used": exp2.get("scann_used"),
                "inline_filter_verified": exp2.get("inline_filter_verified"),
                "bitmap_assisted_vector_scan": exp2.get("bitmap_assisted_vector_scan"),
                "bm25_index_used": exp2.get("bm25_index_used"),
                "vector_scan_node": exp2.get("vector_scan_node"),
                "execution_time_ms": exp2.get("execution_time_ms"),
                "buffer_hit_ratio_pct": exp2.get("buffer_hit_ratio_pct"),
            },
        }
        return (
            f"100% facet precision ({len(items)} items); L1 EXPLAIN scann={exp2['scann_used']}, "
            f"inline={exp2['inline_filter_verified']}, bm25={exp2['bm25_index_used']}, "
            f"exec={exp2['execution_time_ms']}ms ({exp2.get('vector_scan_node')})",
            metrics,
        )

    # ------------------------------------------------------------------
    # 6. UC-04 Business Fusion (alpha=0.0 vs 0.20) & Floor Gate
    # ------------------------------------------------------------------
    def check_06_uc04_business_fusion_and_floor_gate(self) -> tuple[str, dict[str, Any]]:
        s0, b0, _ = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "noise cancelling bluetooth earbuds",
                "lexical_mode": "bm25",
                "alpha": 0.0,
                "gate_enabled": True,
                "bypass_cache": True,
            },
        )
        assert s0 == 200, f"alpha=0.0 HTTP {s0}: {b0}"
        items0 = b0.get("items") or []
        assert len(items0) >= 5, "alpha=0.0 returned < 5 items"
        assert all(
            abs(float(it["score_breakdown"]["biz_multiplier"]) - 1.0) < 1e-4 for it in items0[:10]
        ), "alpha=0.0 must yield biz_multiplier == 1.0"

        s20, b20, _ = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "noise cancelling bluetooth earbuds",
                "lexical_mode": "bm25",
                "alpha": 0.20,
                "gate_enabled": True,
                "bypass_cache": True,
            },
        )
        assert s20 == 200, f"alpha=0.20 HTTP {s20}: {b20}"
        items20 = b20.get("items") or []
        assert len(items20) >= 5, "alpha=0.20 returned < 5 items"
        max_mult = max(float(it["score_breakdown"]["biz_multiplier"]) for it in items20[:10])
        assert 1.0 < max_mult <= 1.201, f"alpha=0.20 bounded multiplier out of range: {max_mult}"

        # Niche query anti-hijack floor gate check: 0 tissue decoys in Top-20
        sn, bn, _ = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "bone conduction sports headphones",
                "lexical_mode": "bm25",
                "alpha": 0.20,
                "gate_enabled": True,
                "page_size": 20,
                "bypass_cache": True,
            },
        )
        assert sn == 200, f"niche query HTTP {sn}: {bn}"
        niche_items = bn.get("items") or []
        assert len(niche_items) >= 1, "niche query returned 0 items"
        decoy_keywords = ("tissue", "toilet paper", "paper towel", "facial tissue", "napkin")
        decoys = [
            it["title"]
            for it in niche_items[:20]
            if any(k in it["title"].lower() for k in decoy_keywords)
        ]
        assert len(decoys) == 0, f"Found {len(decoys)} tissue decoys in Top-20: {decoys}"

        order_changed = [it["product_id"] for it in items0[:10]] != [
            it["product_id"] for it in items20[:10]
        ]
        metrics = {
            "alpha0_top3": [it["product_id"] for it in items0[:3]],
            "alpha20_top3": [it["product_id"] for it in items20[:3]],
            "alpha20_max_biz_multiplier": round(max_mult, 4),
            "top10_order_changed": order_changed,
            "niche_top20_count": len(niche_items[:20]),
            "tissue_decoys_in_top20": len(decoys),
        }
        return (
            f"alpha=0.0 mult=1.0 vs alpha=0.20 max_mult={max_mult:.4f} (order_changed={order_changed}); "
            f"niche Top-20 tissue decoys=0/{len(niche_items[:20])}",
            metrics,
        )

    # ------------------------------------------------------------------
    # 7. UC-05 Live Flash-Sale HOT Update Isolation
    # ------------------------------------------------------------------
    def check_07_uc05_flash_sale_hot_update(self) -> tuple[str, dict[str, Any]]:
        reset_ok = False
        reset_err: str | None = None
        try:
            s_mut, mut, rtt_ms = self.client.request_json(
                "POST",
                "/api/v1/demo/flash-sale",
                payload={
                    "product_id": 9843211,
                    "action": "stockout",
                    "stock_qty": 0,
                },
            )
            assert s_mut == 200, f"flash-sale stockout HTTP {s_mut}: {mut}"
            sig = mut.get("updated_signal") or {}
            assert int(sig.get("stock_qty", -1)) == 0, f"expected stock_qty=0, got {sig.get('stock_qty')}"
            pls_stats = mut.get("product_live_signals_stats") or {}
            pv_stats = mut.get("product_vectors_stats") or {}
            delta_live_hot = int(pls_stats.get("delta_hot_upd") or 0)
            delta_vec_upd = int(pv_stats.get("delta_tup_upd") or 0)
            assert delta_live_hot >= 1, (
                f"expected delta_live_hot_upd >= 1, got {pls_stats}"
            )
            assert delta_vec_upd == 0, (
                f"expected delta_vectors_upd == 0, got {pv_stats}"
            )
        finally:
            s_rst, rst, _ = self.client.request_json(
                "POST",
                "/api/v1/demo/flash-sale/reset",
                params={"product_id": 9843211},
            )
            if s_rst == 200 and int((rst.get("updated_signal") or {}).get("stock_qty") or 0) > 0:
                reset_ok = True
            else:
                reset_err = f"reset HTTP {s_rst}: {rst}"

        assert reset_ok, f"Flash-sale reset failed: {reset_err}"
        metrics = {
            "product_id": 9843211,
            "update_latency_ms": mut.get("update_latency_ms"),
            "http_rtt_ms": rtt_ms,
            "delta_live_tup_upd": pls_stats.get("delta_tup_upd"),
            "delta_live_hot_upd": delta_live_hot,
            "hot_ratio_pct": pls_stats.get("hot_ratio_pct"),
            "delta_vectors_upd": delta_vec_upd,
            "reset_verified": reset_ok,
        }
        return (
            f"SKU 9843211 stockout->reset OK: delta_live_hot_upd={delta_live_hot} "
            f"(HOT {pls_stats.get('hot_ratio_pct')}%), delta_vectors_upd={delta_vec_upd}, "
            f"update_ms={mut.get('update_latency_ms')}",
            metrics,
        )

    # ------------------------------------------------------------------
    # 8. UC-06 & UC-07 Visual Search + Dual-Track CIR vs Pure Vector
    # ------------------------------------------------------------------
    def check_08_uc06_uc07_visual_and_dual_track_cir(self) -> tuple[str, dict[str, Any]]:
        # Part A: Messy vacuum (Tier 1 Inline Filter)
        s_vis, vis, rtt_vis = self.client.request_json(
            "POST",
            "/api/v1/search/image-cir",
            payload={
                "preset_photo_key": "preset_01_messy_vacuum_room.jpg",
                "modifier_text": "",
                "cir_mode": "dual_track",
            },
        )
        assert s_vis == 200, f"preset_01 visual HTTP {s_vis}: {vis}"
        vis_items = vis.get("items") or []
        assert len(vis_items) >= 1, "preset_01 returned 0 visual items"
        cr = vis.get("centroid_routing") or {}
        assert cr.get("tier") == "TIER_1_INLINE_FILTER", (
            f"preset_01 expected TIER_1_INLINE_FILTER, got {cr.get('tier')} (p_top1={cr.get('p_top1')})"
        )

        # Part B: Blue sneaker + "Change to red, under $100" in dual_track
        modifier = "Change to red, under $100"
        s_dt, dt, rtt_dt = self.client.request_json(
            "POST",
            "/api/v1/search/image-cir",
            payload={
                "preset_photo_key": "preset_02_messy_sneaker_floor.jpg",
                "modifier_text": modifier,
                "cir_mode": "dual_track",
            },
        )
        assert s_dt == 200, f"dual_track CIR HTTP {s_dt}: {dt}"
        dt_items = dt.get("items") or []
        assert len(dt_items) >= 1, "dual_track CIR returned 0 items"
        tb = dt.get("track_b_extraction") or {}
        assert tb.get("target_color") == "red", f"Track B failed color extraction: {tb}"
        assert float(tb.get("max_price_usd") or 0.0) == 100.0, f"Track B failed USD extraction: {tb}"

        red_count_dt = sum(1 for it in dt_items if (it.get("color_group") or "").lower() == "red")
        price_ok_dt = sum(1 for it in dt_items if float(it.get("price_usd") or 9999.0) <= 100.0)
        red_pct_dt = round((red_count_dt / len(dt_items)) * 100.0, 1)
        price_pct_dt = round((price_ok_dt / len(dt_items)) * 100.0, 1)
        assert red_pct_dt >= 80.0, f"dual_track red accuracy {red_pct_dt}% < 80% ({red_count_dt}/{len(dt_items)})"
        assert price_pct_dt == 100.0, (
            f"dual_track price <= $100 compliance {price_pct_dt}% != 100% ({price_ok_dt}/{len(dt_items)})"
        )

        # Part C: Pure Vector CIR comparison
        s_pv, pv, rtt_pv = self.client.request_json(
            "POST",
            "/api/v1/search/image-cir",
            payload={
                "preset_photo_key": "preset_02_messy_sneaker_floor.jpg",
                "modifier_text": modifier,
                "cir_mode": "pure_vector",
            },
        )
        assert s_pv == 200, f"pure_vector CIR HTTP {s_pv}: {pv}"
        pv_items = pv.get("items") or []
        assert len(pv_items) >= 1, "pure_vector CIR returned 0 items"
        red_count_pv = sum(1 for it in pv_items if (it.get("color_group") or "").lower() == "red")
        price_ok_pv = sum(1 for it in pv_items if float(it.get("price_usd") or 9999.0) <= 100.0)
        red_pct_pv = round((red_count_pv / len(pv_items)) * 100.0, 1)
        price_pct_pv = round((price_ok_pv / len(pv_items)) * 100.0, 1)

        metrics = {
            "preset_01_visual": {
                "tier": cr.get("tier"),
                "p_top1": cr.get("p_top1"),
                "centroid_query_ms": cr.get("centroid_query_ms"),
                "crop_applied": (vis.get("vision_crop") or {}).get("crop_applied"),
                "selected_label": (vis.get("vision_crop") or {}).get("selected_label"),
                "items": len(vis_items),
                "rtt_ms": rtt_vis,
            },
            "preset_02_dual_track": {
                "items": len(dt_items),
                "red_pct": red_pct_dt,
                "price_le_100_pct": price_pct_dt,
                "centroid_query_ms": (dt.get("centroid_routing") or {}).get("centroid_query_ms"),
                "rtt_ms": rtt_dt,
            },
            "preset_02_pure_vector": {
                "items": len(pv_items),
                "red_pct": red_pct_pv,
                "price_le_100_pct": price_pct_pv,
                "rtt_ms": rtt_pv,
            },
        }
        return (
            f"preset_01={cr.get('tier')} (p={cr.get('p_top1')}, centroid={cr.get('centroid_query_ms')}ms); "
            f"dual_track: {red_pct_dt}% red & {price_pct_dt}% <= $100 ({len(dt_items)} items) vs "
            f"pure_vector: {red_pct_pv}% red & {price_pct_pv}% <= $100",
            metrics,
        )

    # ------------------------------------------------------------------
    # 9. UC-08 AI Semantic Filter (ai.if()) + Smart Batching A/B Benchmark
    # ------------------------------------------------------------------
    def check_09_uc08_ai_if_and_smart_batch_benchmark(self) -> tuple[str, dict[str, Any]]:
        s_if, b_if, rtt_if = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "quiet dehumidifier for home",
                "lexical_mode": "bm25",
                "ai_filter_prompt": "Quiet enough for a bedroom or nursery",
                "smart_batching": True,
                "ai_filter_pool_size": 15,
                "bypass_cache": True,
            },
            timeout_s=120.0,
        )
        assert s_if == 200, f"ai.if() search HTTP {s_if}: {b_if}"
        aif = (b_if.get("xray") or {}).get("ai_filter") or {}
        assert aif.get("enabled") is True, f"ai_filter not enabled: {aif}"
        assert aif.get("status") == "APPLIED", f"ai_filter status={aif.get('status')}, err={aif.get('error_message')}"
        assert int(aif.get("candidates_evaluated") or 0) > 0, f"candidates_evaluated=0: {aif}"
        assert int(aif.get("candidates_passed") or 0) > 0, f"candidates_passed=0: {aif}"

        s_bm, bm, rtt_bm = self.client.request_json(
            "POST",
            "/api/v1/ai/smart-batch-benchmark",
            payload={
                "query": "compact kitchen gadgets safe for college dorm rooms under $75",
                "criterion": "compact, low-risk, and appropriate for a college dorm room with no open flames or exposed heating coils",
                "max_price_usd": 75.0,
                "candidate_count": 12,
            },
            timeout_s=150.0,
        )
        assert s_bm == 200, f"smart-batch-benchmark HTTP {s_bm}: {bm}"
        assert bm.get("status") == "OK", f"benchmark status={bm.get('status')}, err={bm.get('error_detail')}"
        off_ms = float(bm.get("smart_batch_off_ms") or bm.get("unbatched_ms") or 0.0)
        on_ms = float(bm.get("smart_batch_on_ms") or bm.get("batched_ms") or 0.0)
        warmup_ms = float(bm.get("warmup_ms") or 0.0)
        speedup = bm.get("speedup_ratio")
        assert off_ms > 0 and on_ms > 0, f"invalid timings: off={off_ms}, on={on_ms}"
        assert speedup is not None and float(speedup) > 0, f"invalid speedup_ratio: {speedup}"

        metrics = {
            "ai_if_search": {
                "status": aif.get("status"),
                "candidates_evaluated": aif.get("candidates_evaluated"),
                "candidates_passed": aif.get("candidates_passed"),
                "ai_if_ms": aif.get("latency_ms"),
                "rtt_ms": rtt_if,
            },
            "smart_batch_benchmark": {
                "candidate_count": bm.get("candidate_count"),
                "warmup_ms": warmup_ms,
                "smart_batch_off_ms": off_ms,
                "smart_batch_on_ms": on_ms,
                "speedup_ratio": speedup,
                "time_saved_ms": bm.get("time_saved_ms"),
                "consistency_pct": bm.get("consistency_pct"),
                "passed_unbatched": bm.get("passed_count_unbatched"),
                "passed_batched": bm.get("passed_count_batched"),
                "rtt_ms": rtt_bm,
            },
        }
        return (
            f"ai.if() APPLIED ({aif['candidates_passed']}/{aif['candidates_evaluated']} passed, "
            f"{aif['latency_ms']}ms); Smart Batch A/B (N={bm['candidate_count']}): "
            f"warmup={warmup_ms}ms, OFF={off_ms}ms, ON={on_ms}ms, speedup={speedup}x "
            f"(consistency={bm.get('consistency_pct')}%)",
            metrics,
        )

    # ------------------------------------------------------------------
    # 10. UC-09 Direct Iceberg Product Analytics + AI Review Pulse
    # ------------------------------------------------------------------
    def check_10_uc09_iceberg_analytics_and_review_pulse(self) -> tuple[str, dict[str, Any]]:
        s_ia, ia, rtt_ia = self.client.request_json(
            "GET",
            "/api/v1/products/9843211/iceberg-analytics",
            params={"horizon_days": 30, "include_explain": "true"},
            timeout_s=90.0,
        )
        assert s_ia == 200, f"iceberg-analytics HTTP {s_ia}: {ia}"
        assert int(ia.get("total_orders_12m") or 0) > 0, f"expected total_orders_12m > 0, got {ia.get('total_orders_12m')}"
        assert ia.get("return_rate_12m_pct") is not None, "missing return_rate_12m_pct"
        exp_proof = ia.get("explain_proof") or {}
        assert int(exp_proof.get("iceberg_local_disk_bytes") or 0) == 0, (
            f"expected 0 B local disk, got {exp_proof.get('iceberg_local_disk_bytes')}"
        )
        forecast = ia.get("demand_forecast") or {}
        assert len(forecast.get("points") or []) == 30, f"expected 30 forecast days, got {len(forecast.get('points') or [])}"

        # Call review-pulse twice with max_reviews=11 to guarantee 1st live + 2nd cache_hit=True < 50ms
        s_rp1, rp1, rtt_rp1 = self.client.request_json(
            "GET",
            "/api/v1/products/9843211/review-pulse",
            params={"max_reviews": 11},
            timeout_s=120.0,
        )
        assert s_rp1 == 200, f"review-pulse #1 HTTP {s_rp1}: {rp1}"
        assert rp1.get("status") == "OK", f"review-pulse #1 status={rp1.get('status')}, err={rp1.get('error_detail')}"
        assert int(rp1.get("analyzed_review_count") or 0) > 0, "analyzed_review_count == 0"
        assert len(str(rp1.get("buyer_consensus_summary") or "").strip()) >= 20, "empty buyer_consensus_summary"
        assert int(rp1.get("iceberg_reviews_local_disk_bytes") or 0) == 0, "expected 0 B local disk for reviews"

        s_rp2, rp2, rtt_rp2 = self.client.request_json(
            "GET",
            "/api/v1/products/9843211/review-pulse",
            params={"max_reviews": 11},
            timeout_s=30.0,
        )
        assert s_rp2 == 200, f"review-pulse #2 HTTP {s_rp2}: {rp2}"
        assert rp2.get("cache_hit") is True, f"review-pulse #2 expected cache_hit=True, got {rp2.get('cache_hit')}"
        rp2_ms = float(rp2.get("sql_latency_ms") or 999.0)
        assert rp2_ms < 50.0, f"review-pulse #2 cached latency {rp2_ms}ms >= 50 ms"

        metrics = {
            "iceberg_analytics": {
                "total_orders_12m": ia.get("total_orders_12m"),
                "units_sold_12m": ia.get("units_sold_12m"),
                "gross_revenue_12m_usd": ia.get("gross_revenue_12m_usd"),
                "return_rate_12m_pct": ia.get("return_rate_12m_pct"),
                "columnar_engine_used": exp_proof.get("columnar_engine_used"),
                "iceberg_scan_used": exp_proof.get("iceberg_scan_used"),
                "local_disk_bytes": exp_proof.get("iceberg_local_disk_bytes"),
                "forecast_method": forecast.get("method"),
                "sql_latency_ms": ia.get("sql_latency_ms"),
                "cache_hit": ia.get("cache_hit"),
                "rtt_ms": rtt_ia,
            },
            "review_pulse_1": {
                "status": rp1.get("status"),
                "analyzed_review_count": rp1.get("analyzed_review_count"),
                "positive_pct": rp1.get("positive_pct"),
                "neutral_pct": rp1.get("neutral_pct"),
                "negative_pct": rp1.get("negative_pct"),
                "cache_hit": rp1.get("cache_hit"),
                "sql_latency_ms": rp1.get("sql_latency_ms"),
                "rtt_ms": rtt_rp1,
            },
            "review_pulse_2": {
                "cache_hit": rp2.get("cache_hit"),
                "sql_latency_ms": rp2_ms,
                "rtt_ms": rtt_rp2,
            },
        }
        return (
            f"Analytics: orders_12m={ia['total_orders_12m']}, return_rate={ia['return_rate_12m_pct']}%, "
            f"0 B disk, sql={ia['sql_latency_ms']}ms; ReviewPulse #1={rp1['sql_latency_ms']}ms "
            f"(pos={rp1['positive_pct']}%) -> #2 cache_hit=True ({rp2_ms}ms)",
            metrics,
        )

    # ------------------------------------------------------------------
    # 11. UC-10 Lakehouse Merchandising Radar
    # ------------------------------------------------------------------
    def check_11_uc10_iceberg_radar(self) -> tuple[str, dict[str, Any]]:
        # Use lookback_days=120 to capture an uncached cold/warm radar SQL measurement too
        s_rad, rad, rtt_rad = self.client.request_json(
            "GET",
            "/api/v1/iceberg/radar",
            params={"lookback_days": 90, "low_stock_threshold": 25, "limit": 25},
            timeout_s=90.0,
        )
        assert s_rad == 200, f"iceberg/radar HTTP {s_rad}: {rad}"
        risk_items = rad.get("risk_items") or []
        leaderboard = rad.get("revenue_leaderboard") or []
        assert len(risk_items) > 0, "iceberg/radar returned empty risk_items"
        assert len(leaderboard) > 0, "iceberg/radar returned empty revenue_leaderboard"
        assert int(rad.get("iceberg_orders_local_disk_bytes") or 0) == 0, (
            f"expected 0 B local disk, got {rad.get('iceberg_orders_local_disk_bytes')}"
        )
        assert float(rad.get("total_stockout_risk_usd") or 0.0) > 0.0, "expected positive stockout_risk_usd"

        # Also probe uncached lookback_days=89 if 90 hit L1 cache, so we report live SQL timing
        live_sql_ms = rad.get("sql_latency_ms")
        live_cache_hit = rad.get("cache_hit")
        if live_cache_hit:
            s_rad2, rad2, _ = self.client.request_json(
                "GET",
                "/api/v1/iceberg/radar",
                params={"lookback_days": 89, "low_stock_threshold": 25, "limit": 25},
                timeout_s=90.0,
            )
            if s_rad2 == 200:
                live_sql_ms = rad2.get("sql_latency_ms")

        metrics = {
            "flagged_sku_count": rad.get("flagged_sku_count"),
            "risk_items_count": len(risk_items),
            "leaderboard_count": len(leaderboard),
            "total_stockout_risk_usd": rad.get("total_stockout_risk_usd"),
            "iceberg_orders_local_disk_bytes": rad.get("iceberg_orders_local_disk_bytes"),
            "cache_hit_90d": live_cache_hit,
            "sql_latency_ms_90d": rad.get("sql_latency_ms"),
            "live_uncached_sql_ms": live_sql_ms,
            "rtt_ms": rtt_rad,
            "top_risk_sku": risk_items[0].get("sku_code"),
            "top_revenue_sku": leaderboard[0].get("sku_code"),
        }
        return (
            f"risk_items={len(risk_items)}, leaderboard={len(leaderboard)}, "
            f"stockout_risk=${rad['total_stockout_risk_usd']:,.2f}, 0 B disk, "
            f"live_sql={live_sql_ms}ms (90d cache_hit={live_cache_hit})",
            metrics,
        )

    # ------------------------------------------------------------------
    # 12. UC-11 AI Catalog Studio + Smart Compare
    # ------------------------------------------------------------------
    def check_12_uc11_catalog_studio_and_smart_compare(self) -> tuple[str, dict[str, Any]]:
        s_cs, cs, rtt_cs = self.client.request_json(
            "POST",
            "/api/v1/ai/catalog-studio",
            payload={
                "raw_blurb": (
                    "HydroPeak 20oz Vacuum Insulated Stainless Steel Travel Mug with leakproof "
                    "flip lid, keeps drinks hot 8 hours and cold 24 hours, BPA-free, top-rack "
                    "dishwasher safe, fits standard car cup holders."
                ),
                "title": "HydroPeak 20oz Insulated Travel Mug",
                "price_usd": 29.95,
                "publish_live_sku": False,
            },
            timeout_s=120.0,
        )
        assert s_cs == 200, f"catalog-studio HTTP {s_cs}: {cs}"
        assert cs.get("status") == "OK", f"catalog-studio status={cs.get('status')}, errors={cs.get('errors')}"
        assert cs.get("published_sku") is None, "publish_live_sku=False must not insert a SKU"
        assert bool(str(cs.get("predicted_category") or "").strip()), "empty predicted_category"
        assert isinstance(cs.get("extracted_specs"), dict) and len(cs["extracted_specs"]) >= 1, (
            f"empty extracted_specs: {cs.get('extracted_specs')}"
        )
        assert bool(str(cs.get("buyer_pitch") or "").strip()), "empty buyer_pitch"

        s_cmp, cmp_resp, rtt_cmp = self.client.request_json(
            "POST",
            "/api/v1/ai/compare",
            payload={
                "product_ids": [9843211, 9810901],
                "shopper_priority": "best overall quality, lowest return rate, and USD value",
            },
            timeout_s=120.0,
        )
        assert s_cmp == 200, f"smart-compare HTTP {s_cmp}: {cmp_resp}"
        assert cmp_resp.get("status") == "OK", (
            f"smart-compare status={cmp_resp.get('status')}, err={cmp_resp.get('error_detail')}"
        )
        assert int(cmp_resp.get("compared_count") or 0) == 2, f"compared_count={cmp_resp.get('compared_count')}"
        assert len(str(cmp_resp.get("ai_comparison_verdict") or "").strip()) >= 20, "empty ai_comparison_verdict"
        assert cmp_resp.get("iceberg_grounded") is True, "expected iceberg_grounded=True"

        metrics = {
            "catalog_studio": {
                "predicted_category": cs.get("predicted_category"),
                "occasion_tags": cs.get("occasion_tags"),
                "extracted_keys": sorted((cs.get("extracted_specs") or {}).keys()),
                "buyer_pitch": cs.get("buyer_pitch"),
                "sql_latency_ms": cs.get("sql_latency_ms"),
                "rtt_ms": rtt_cs,
            },
            "smart_compare": {
                "compared_skus": [s.get("sku_code") for s in (cmp_resp.get("skus") or [])],
                "iceberg_grounded": cmp_resp.get("iceberg_grounded"),
                "sql_latency_ms": cmp_resp.get("sql_latency_ms"),
                "rtt_ms": rtt_cmp,
                "verdict_preview": str(cmp_resp.get("ai_comparison_verdict") or "")[:120],
            },
        }
        return (
            f"CatalogStudio: cat={cs['predicted_category']!r}, specs={len(cs['extracted_specs'])} keys, "
            f"sql={cs['sql_latency_ms']}ms | SmartCompare (9843211 vs 9810901): "
            f"iceberg_grounded=True, sql={cmp_resp['sql_latency_ms']}ms",
            metrics,
        )

    # ------------------------------------------------------------------
    # 13a. UC-12 Ultimate Best Combo Single-SQL
    # ------------------------------------------------------------------
    def check_13a_ultimate_combo(self) -> tuple[str, dict[str, Any]]:
        s_cb, cb, rtt_cb = self.client.request_json(
            "POST",
            "/api/v1/search/combo",
            payload={
                "query": "quiet cordless vacuum for pet hair",
                "ai_filter_prompt": "Good for homes with pets and HEPA filtration",
                "top_k": 5,
                "smart_batching": True,
                "lexical_mode": "bm25",
            },
            timeout_s=150.0,
        )
        assert s_cb == 200, f"search/combo HTTP {s_cb}: {cb}"
        items = cb.get("items") or []
        assert len(items) >= 1, f"search/combo returned 0 items: {cb}"
        pt = cb.get("pillar_telemetry") or {}
        assert int(pt.get("iceberg_local_disk_bytes") or 0) == 0, "expected 0 B Iceberg disk in combo"
        assert cb.get("execution_mode") == "SINGLE_COMPOSITE_SQL", (
            f"combo degraded: mode={cb.get('execution_mode')}, stages={cb.get('degraded_stages')}"
        )

        metrics = {
            "execution_mode": cb.get("execution_mode"),
            "items_returned": len(items),
            "composite_sql_ms": cb.get("composite_sql_ms"),
            "embedding_wan_rtt_ms": cb.get("embedding_wan_rtt_ms"),
            "total_backend_ms": cb.get("total_backend_ms"),
            "rtt_ms": rtt_cb,
            "pillar_telemetry": pt,
            "rank1_title": items[0].get("title"),
            "rank1_iceberg_units_30d": items[0].get("iceberg_units_30d"),
            "rank1_has_consensus": bool(items[0].get("ai_review_consensus")),
        }
        return (
            f"mode={cb['execution_mode']}, items={len(items)}, composite_sql={cb['composite_sql_ms']}ms, "
            f"total_backend={cb['total_backend_ms']}ms, rank1={items[0]['title']!r}",
            metrics,
        )

    # ------------------------------------------------------------------
    # 13b. ScaNN Recall@50 (evaluate_query_recall)
    # ------------------------------------------------------------------
    def check_13b_recall_at_50(self) -> tuple[str, dict[str, Any]]:
        s_rec, rec, rtt_rec = self.client.request_json(
            "POST",
            "/api/v1/diagnostics/recall",
            payload={
                "vector_column": "multimodal_embedding",
                "top_k": 50,
                "num_leaves_to_search": 25,
                "pre_reordering_num_neighbors": 250,
            },
            timeout_s=60.0,
        )
        assert s_rec == 200, f"diagnostics/recall HTTP {s_rec}: {rec}"
        recall = float(rec.get("recall") or 0.0)
        assert recall >= 0.95, f"Recall@50 {recall:.4f} < 0.95 target"
        assert rec.get("target_met") is True, f"target_met={rec.get('target_met')}"

        metrics = {
            "recall": recall,
            "recall_pct": rec.get("recall_pct"),
            "ann_execution_time_ms": rec.get("ann_execution_time_ms"),
            "ground_truth_execution_time_ms": rec.get("ground_truth_execution_time_ms"),
            "speedup_x": rec.get("speedup_x"),
            "index_type": rec.get("index_type"),
            "rtt_ms": rtt_rec,
        }
        return (
            f"Recall@50={rec['recall_pct']}% (recall={recall:.4f} >= 0.95), "
            f"ANN={rec['ann_execution_time_ms']}ms vs exact={rec['ground_truth_execution_time_ms']}ms "
            f"({rec.get('speedup_x')}x speedup)",
            metrics,
        )

    # ------------------------------------------------------------------
    # 13c. Express Telemetry (DB size < 2 GB + STORAGE EXTERNAL)
    # ------------------------------------------------------------------
    def check_13c_express_telemetry(self) -> tuple[str, dict[str, Any]]:
        s_et, et, rtt_et = self.client.request_json("GET", "/api/v1/diagnostics/express-telemetry")
        assert s_et == 200, f"express-telemetry HTTP {s_et}: {et}"
        db_mb = float(et.get("db_size_mb") or 99999.0)
        assert db_mb < 2048.0, f"db_size_mb={db_mb} exceeds 2 GB Free Tier"
        assert et.get("all_vectors_external") is True, (
            f"all_vectors_external={et.get('all_vectors_external')}, audit={et.get('vector_storage_audit')}"
        )
        iceberg_tables = {
            t["relation_name"]: t
            for t in (et.get("table_storage") or [])
            if str(t.get("relation_name", "")).startswith("iceberg_")
        }
        assert len(iceberg_tables) == 2, f"expected 2 iceberg tables, got {list(iceberg_tables)}"
        for tbl_name, tbl in iceberg_tables.items():
            assert int(tbl.get("total_bytes") or 0) == 0, f"{tbl_name} local bytes != 0: {tbl}"
            assert tbl.get("access_method") == "iceberg", f"{tbl_name} access_method={tbl.get('access_method')}"

        metrics = {
            "db_size_mb": db_mb,
            "db_size_pretty": et.get("db_size_pretty"),
            "pct_of_2gb_free_tier": et.get("pct_of_2gb_free_tier"),
            "storage_budget_status": et.get("storage_budget_status"),
            "all_vectors_external": et.get("all_vectors_external"),
            "active_flags_count": len(et.get("active_flags") or {}),
            "iceberg_tables_zero_bytes": True,
            "rtt_ms": rtt_et,
        }
        return (
            f"db_size={db_mb} MB ({et.get('pct_of_2gb_free_tier')}% of 2 GB Free Tier, "
            f"{et.get('storage_budget_status')}), all_vectors_external=True, 2 Iceberg tables=0 B",
            metrics,
        )

    # ------------------------------------------------------------------
    # 13d. Chaos 429 & timeout_500ms Circuit Breaker (< 200 ms fallback)
    # ------------------------------------------------------------------
    def check_13d_chaos_circuit_breaker(self) -> tuple[str, dict[str, Any]]:
        mode_results: dict[str, Any] = {}
        try:
            for chaos_mode in ("429", "timeout_500ms"):
                s_set, set_resp, _ = self.client.request_json(
                    "POST", "/api/v1/demo/chaos", payload={"chaos_mode": chaos_mode}
                )
                assert s_set == 200 and set_resp.get("chaos_mode") == chaos_mode, (
                    f"failed setting chaos={chaos_mode}: HTTP {s_set} {set_resp}"
                )

                s_q, body, rtt_ms = self.client.request_json(
                    "POST",
                    "/api/v1/search/text",
                    payload={
                        "query": f"ergonomic lumbar support office chair for tall people ({chaos_mode})",
                        "lexical_mode": "bm25",
                        "chaos_mode": chaos_mode,
                        "bypass_cache": True,
                    },
                )
                assert s_q == 200, f"chaos={chaos_mode} expected HTTP 200, got {s_q}: {body}"
                items = body.get("items") or []
                assert len(items) >= 1, f"chaos={chaos_mode} returned 0 items"
                xray = body.get("xray") or {}
                wf = xray.get("waterfall_ms") or {}
                ai_rank_ms = float(wf.get("ai_rank_ms") or 999.0)
                assert xray.get("ai_rank_status") == "FALLBACK_RRF", (
                    f"chaos={chaos_mode} expected FALLBACK_RRF, got {xray.get('ai_rank_status')}"
                )
                assert ai_rank_ms < 200.0, (
                    f"chaos={chaos_mode} fallback ai_rank_ms={ai_rank_ms} >= 200 ms"
                )
                assert xray.get("circuit_breaker_state") == "OPEN", (
                    f"chaos={chaos_mode} expected circuit_breaker_state=OPEN, got {xray.get('circuit_breaker_state')}"
                )
                mode_results[chaos_mode] = {
                    "http_status": s_q,
                    "items": len(items),
                    "ai_rank_status": xray.get("ai_rank_status"),
                    "ai_rank_ms": ai_rank_ms,
                    "circuit_breaker_state": xray.get("circuit_breaker_state"),
                    "fault_injected": xray.get("fault_injected"),
                    "rtt_ms": rtt_ms,
                }
        finally:
            s_rst, rst_resp, _ = self.client.request_json(
                "POST", "/api/v1/demo/chaos", payload={"chaos_mode": "normal"}
            )
            assert s_rst == 200 and rst_resp.get("chaos_mode") == "normal", (
                f"CRITICAL: failed resetting chaos_mode to normal: HTTP {s_rst} {rst_resp}"
            )

        return (
            f"429 -> HTTP 200 FALLBACK_RRF ({mode_results['429']['ai_rank_ms']}ms); "
            f"timeout_500ms -> HTTP 200 FALLBACK_RRF ({mode_results['timeout_500ms']['ai_rank_ms']}ms); "
            f"chaos reset=normal",
            mode_results,
        )

    # ------------------------------------------------------------------
    # 13e. Top-300 Cached Pagination (Page 2 & Page 3, < 50 ms, 0 dupes)
    # ------------------------------------------------------------------
    def check_13e_cached_pagination(self) -> tuple[str, dict[str, Any]]:
        s1, p1, _ = self.client.request_json(
            "POST",
            "/api/v1/search/text",
            payload={
                "query": "wireless bluetooth headphones",
                "lexical_mode": "bm25",
                "page": 1,
                "page_size": 20,
                "bypass_cache": True,
            },
        )
        assert s1 == 200, f"page 1 HTTP {s1}: {p1}"
        p1_ids = [int(it["product_id"]) for it in (p1.get("items") or [])]
        pool_key = (p1.get("pagination") or {}).get("pool_key")
        assert pool_key, "missing pool_key on page 1"
        assert len(p1_ids) == 20, f"expected 20 items on page 1, got {len(p1_ids)}"

        seen = set(p1_ids)
        page_metrics: dict[str, Any] = {"pool_key": pool_key, "page1_count": len(p1_ids)}
        for page_num in (2, 3):
            sp, resp, rtt_ms = self.client.request_json(
                "GET",
                "/api/v1/search/page",
                params={"pool_key": pool_key, "page": page_num, "page_size": 20},
            )
            assert sp == 200, f"page {page_num} HTTP {sp}: {resp}"
            ids = [int(it["product_id"]) for it in (resp.get("items") or [])]
            assert len(ids) >= 1, f"page {page_num} returned 0 items"
            dupes = seen.intersection(ids)
            assert len(dupes) == 0, f"page {page_num} duplicates vs prior pages: {dupes}"
            seen.update(ids)

            xray = resp.get("xray") or {}
            wf = xray.get("waterfall_ms") or {}
            backend_ms = float(wf.get("total_backend_ms") or 999.0)
            assert xray.get("cache_status") == "POOL_HIT", (
                f"page {page_num} expected POOL_HIT, got {xray.get('cache_status')}"
            )
            assert backend_ms < 50.0, f"page {page_num} backend_ms={backend_ms} >= 50 ms"
            assert int(xray.get("ai_calls") or 0) == 0, f"page {page_num} unexpected ai_calls={xray.get('ai_calls')}"
            assert int(xray.get("scann_calls") or 0) == 0, f"page {page_num} unexpected scann_calls={xray.get('scann_calls')}"

            page_metrics[f"page{page_num}"] = {
                "count": len(ids),
                "cache_status": xray.get("cache_status"),
                "backend_ms": backend_ms,
                "pk_hydrate_ms": wf.get("alloydb_pk_hydrate_ms"),
                "rtt_ms": rtt_ms,
                "duplicates": 0,
            }

        return (
            f"Page 2 POOL_HIT ({page_metrics['page2']['backend_ms']}ms, 0 dupes) & "
            f"Page 3 POOL_HIT ({page_metrics['page3']['backend_ms']}ms, 0 dupes); 0 AI/ScaNN calls",
            page_metrics,
        )

    # ------------------------------------------------------------------
    # 13f. 10 Consecutive Uncached Searches (Zero _pg3_* Errors)
    # ------------------------------------------------------------------
    def check_13f_ten_consecutive_uncached_searches(self) -> tuple[str, dict[str, Any]]:
        queries = [
            "stainless steel insulated water bottle",
            "ergonomic wireless vertical mouse",
            "portable espresso maker for camping",
            "ceramic nonstick frying pan 10 inch",
            "waterproof commuter laptop backpack",
            "usb-c 100w gan fast charger",
            "smart air purifier hepa bedroom",
            "lightweight carry-on spinner suitcase",
            "memory foam orthopedic seat cushion",
            "running shoes cushioned arch support",
        ]
        latencies: list[float] = []
        pg3_errors: list[str] = []

        for idx, q in enumerate(queries, 1):
            status, body, rtt_ms = self.client.request_json(
                "POST",
                "/api/v1/search/text",
                payload={
                    "query": q,
                    "lexical_mode": "bm25" if idx % 2 == 1 else "ga",
                    "bypass_cache": True,
                },
            )
            body_text = json.dumps(body)
            if "_pg3_" in body_text or "prepared statement" in body_text.lower():
                pg3_errors.append(f"#{idx} {q!r}: {body_text[:200]}")
            assert status == 200, f"uncached search #{idx} ({q!r}) HTTP {status}: {body}"
            assert len(body.get("items") or []) >= 1, f"uncached search #{idx} ({q!r}) returned 0 items"
            wf = (body.get("xray") or {}).get("waterfall_ms") or {}
            latencies.append(float(wf.get("alloydb_hybrid_sql_ms") or 0.0))

        assert not pg3_errors, f"Detected prepared-statement errors: {pg3_errors}"
        avg_sql = round(sum(latencies) / len(latencies), 2)
        max_sql = round(max(latencies), 2)
        metrics = {
            "total_queries": len(queries),
            "succeeded": len(queries),
            "pg3_errors": 0,
            "avg_alloydb_sql_ms": avg_sql,
            "max_alloydb_sql_ms": max_sql,
        }
        return (
            f"10/10 uncached searches HTTP 200, 0 _pg3_* errors, avg_sql={avg_sql}ms, max_sql={max_sql}ms",
            metrics,
        )

    def run_all(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        checks = [
            ("01", "Deep Health Probe (?deep=true)", self.check_01_deep_health),
            ("02", "Catalog Facets & Curated Demo Presets", self.check_02_facets_and_presets),
            ("03", "UC-01 Exact SKU Routing & Selective Gating", self.check_03_uc01_exact_sku),
            ("04", "UC-02 Pain-Point NL + BM25 vs GA + Split Profile A", self.check_04_uc02_pain_point_bm25_vs_ga),
            ("05", "UC-03 Filtered Hybrid Search + Live EXPLAIN ANALYZE", self.check_05_uc03_filtered_hybrid_and_explain),
            ("06", "UC-04 Business Fusion (alpha=0 vs 0.20) & Floor Gate", self.check_06_uc04_business_fusion_and_floor_gate),
            ("07", "UC-05 Live Flash-Sale HOT-Update Isolation", self.check_07_uc05_flash_sale_hot_update),
            ("08", "UC-06/07 Visual Search (Tier 1) + Dual-Track CIR vs Pure Vector", self.check_08_uc06_uc07_visual_and_dual_track_cir),
            ("09", "UC-08 In-SQL ai.if() Filter + Smart Batching A/B Benchmark", self.check_09_uc08_ai_if_and_smart_batch_benchmark),
            ("10", "UC-09 Direct Iceberg Product Analytics + AI Review Pulse", self.check_10_uc09_iceberg_analytics_and_review_pulse),
            ("11", "UC-10 Lakehouse Merchandising Radar", self.check_11_uc10_iceberg_radar),
            ("12", "UC-11 AI Catalog Studio + Smart Compare", self.check_12_uc11_catalog_studio_and_smart_compare),
            ("13a", "UC-12 Ultimate Best Combo Single-SQL", self.check_13a_ultimate_combo),
            ("13b", "UC-12 ScaNN Recall@50 (evaluate_query_recall)", self.check_13b_recall_at_50),
            ("13c", "UC-12 AlloyDB Express Telemetry & STORAGE EXTERNAL", self.check_13c_express_telemetry),
            ("13d", "UC-12 Chaos 429 & timeout_500ms Circuit Breaker", self.check_13d_chaos_circuit_breaker),
            ("13e", "UC-12 Top-300 Cached Pagination (Pages 2 & 3)", self.check_13e_cached_pagination),
            ("13f", "UC-12 10 Consecutive Uncached Searches (0 _pg3_* errors)", self.check_13f_ten_consecutive_uncached_searches),
        ]
        for cid, name, fn in checks:
            self.run_check(cid, name, fn)

        passed = sum(1 for r in self.results if r.passed)
        failed = len(self.results) - passed
        total_s = round(time.perf_counter() - t0, 2)
        return {
            "backend_url": self.client.backend_url,
            "total_checks": len(self.results),
            "passed": passed,
            "failed": failed,
            "total_elapsed_s": total_s,
            "checks": [
                {
                    "check_id": r.check_id,
                    "name": r.name,
                    "passed": r.passed,
                    "duration_ms": r.duration_ms,
                    "summary": r.summary,
                    "metrics": r.metrics,
                    "error": r.error,
                }
                for r in self.results
            ],
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="NovaCart AlloyDB Express — Live E2E Smoke & Pillar Verification Suite"
    )
    parser.add_argument("--backend-url", default="", help="Private Cloud Run backend URL (or env BACKEND_URL)")
    parser.add_argument("--project-id", default="", help="Target GCP project ID (or env GCP_PROJECT_ID)")
    parser.add_argument("--region", default="", help="Target GCP region (or env GCP_REGION, default us-west1)")
    parser.add_argument(
        "--impersonate-sa",
        default="",
        help="Optional service account to impersonate for OIDC token (or env IMPERSONATE_SA)",
    )
    parser.add_argument("--id-token", default="", help="Optional pre-minted OIDC identity token (or env ID_TOKEN)")
    parser.add_argument("--timeout", type=float, default=90.0, help="Default HTTP request timeout in seconds")
    parser.add_argument("--json-out", default="", help="Optional path to write full JSON verification report")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        backend_url = resolve_backend_url(args)
        id_token = resolve_id_token(args, backend_url)
    except Exception as exc:
        print(f"[FATAL] Configuration/Auth error: {exc}", file=sys.stderr)
        return 2

    print("=" * 84)
    print(f"NovaCart Live E2E Verification Suite -> {backend_url}")
    print("=" * 84)

    client = LiveSmokeClient(backend_url=backend_url, id_token=id_token, timeout_s=args.timeout)
    runner = NovaCartSmokeRunner(client)
    report = runner.run_all()

    print("=" * 84)
    print(
        f"RESULT: {report['passed']}/{report['total_checks']} PASSED, "
        f"{report['failed']} FAILED in {report['total_elapsed_s']}s"
    )
    print("=" * 84)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"Wrote JSON report to {args.json_out}")

    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
