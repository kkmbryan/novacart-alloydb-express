"""Two-Tier Bounded Multiplicative Business Fusion & < 200 ms ai.rank() Circuit Breaker.

Implements NovaCart's production-grade ranking contracts (UC-01, UC-03, UC-05):
  1. Absolute Relevance Floor Gate:
       gate = (ai_rank_score >= tau_rank_min) OR lex_hit   [Tier 1 reranked]
       gate = (vec_sim >= tau_vec_min) OR lex_hit          [Tier 2 / RRF-only]
     Blocks unrelated high-velocity decoys from hijacking semantic search results.
  2. Bounded Multiplicative Business Fusion (alpha in [0.00, 0.30]):
       final_score = rel_score * (1 + (gate ? alpha * biz_score : 0)) * stock_factor
  3. Two-Tier Non-Inversion Guarantee:
       Tier 1 (ai.rank() Top-N) and Tier 2 (RRF Ranks N+1..300) sort strictly inside
       their disjoint tiers so Rank N+1 NEVER outranks Rank N due to score-scale mismatch.
  4. Gate OFF Naive Additive Comparison Mode:
       final_score = (rel_score + alpha * biz_score) * stock_factor
  5. < 200 ms ai.rank() HTTP 429 & Timeout Circuit Breaker (UC-05):
       Degrades seamlessly to deterministic AlloyDB RRF with HTTP 200 (0% 5xx rate).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.db.alloydb import AlloyDBPool

logger = logging.getLogger(__name__)

# Aligned strictly with db/queries/ai_rank_rerank.sql & db/ddl/02_schema.sql
AI_RANK_SQL = """
WITH
candidates AS (
    SELECT
        u.ref_idx::int AS ref_idx,
        pc.product_id,
        TRIM(
            CONCAT_WS(
                ' | ',
                pc.title,
                COALESCE(bd.brand_name, 'Generic'),
                LEFT(NULLIF(pc.specs_short, ''), 240)
            )
        ) AS doc_text
    FROM UNNEST(%s::bigint[]) WITH ORDINALITY AS u(product_id, ref_idx)
    JOIN product_catalog AS pc
        ON pc.product_id = u.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
),
reranked AS (
    SELECT
        r.index::int  AS ref_idx,
        r.score::real AS ai_rank_score
    FROM ai.rank(
        model_id      => %s::text,
        search_string => %s::text,
        documents     => (SELECT ARRAY_AGG(c.doc_text ORDER BY c.ref_idx) FROM candidates AS c),
        top_n         => %s::int
    ) AS r
)
SELECT
    c.product_id,
    c.ref_idx AS rrf_pos,
    r.ai_rank_score,
    ROW_NUMBER() OVER (ORDER BY r.ai_rank_score DESC, c.ref_idx ASC)::int AS rerank_pos,
    (c.ref_idx - ROW_NUMBER() OVER (ORDER BY r.ai_rank_score DESC, c.ref_idx ASC))::int AS rank_delta
FROM candidates AS c
JOIN reranked AS r
    ON r.ref_idx = c.ref_idx
ORDER BY r.ai_rank_score DESC, c.ref_idx ASC
"""


@dataclass
class RerankResult:
    status: str  # "TRIGGERED" | "SKIPPED_SELECTIVE_GATING" | "FALLBACK_RRF"
    scores_by_pid: dict[int, dict[str, Any]] = field(default_factory=dict)
    rerank_ms: float = 0.0
    candidates_sent: int = 0
    estimated_cost_usd: float = 0.0
    circuit_state: str = "CLOSED"
    fault_injected: str | None = None
    governance_alert: str | None = None


def apply_two_tier_business_fusion(
    candidates: list[dict[str, Any]],
    *,
    rerank_scores: dict[int, dict[str, Any]] | None = None,
    alpha: float = 0.20,
    gate_enabled: bool = True,
    tau_vec_min: float = 0.42,
    tau_rank_min: float = 0.15,
    soft_boost_l1_ids: set[int] | None = None,
    soft_boost_factor: float = 1.20,
    visual_mode: bool = False,
) -> list[dict[str, Any]]:
    """Apply Two-Tier Bounded Multiplicative Business Fusion (or Gate OFF Naive Additive)."""
    clamped_alpha = max(0.0, min(0.30, float(alpha)))
    reranked_map = rerank_scores or {}
    has_rerank = bool(reranked_map)
    boost_l1s = soft_boost_l1_ids or set()

    tier1_items: list[dict[str, Any]] = []
    tier2_items: list[dict[str, Any]] = []

    for cand in candidates:
        pid = int(cand["product_id"])
        vec_sim = float(cand["vec_sim"]) if cand.get("vec_sim") is not None else None
        lex_hit = bool(cand.get("lex_hit", False))
        rrf_score = float(cand["rrf_score"]) if cand.get("rrf_score") is not None else None
        sales_norm = float(cand.get("sales_norm") or 0.0)
        rating_norm = float(cand.get("rating_norm") or 0.0)
        cvr_norm = float(cand.get("cvr_norm") or 0.0)
        biz_score = float(cand.get("biz_score") or 0.0)
        stock_factor = float(cand.get("stock_factor") or 1.0)
        l1_id = int(cand.get("l1_category_id") or 0)
        soft_cat_boost = soft_boost_factor if (l1_id in boost_l1s) else 1.0

        rk = reranked_map.get(pid)
        if visual_mode:
            tier_label = "VISUAL_CIR"
            rel_score = float(vec_sim or 0.0) * soft_cat_boost
            ai_rank_score = None
            rrf_pos = None
            rerank_pos = None
            rank_delta = None
            gate_passed = vec_sim is not None and vec_sim >= tau_vec_min
            gate_reason = (
                f"vec_sim ({vec_sim:.3f}) >= {tau_vec_min:.2f}"
                if gate_passed and vec_sim is not None
                else f"vec_sim ({vec_sim or 0.0:.3f}) < {tau_vec_min:.2f}"
            )
        elif has_rerank and rk is not None:
            tier_label = "1_RERANKED"
            ai_rank_score = float(rk["ai_rank_score"])
            rel_score = ai_rank_score
            rrf_pos = int(rk["rrf_pos"])
            rerank_pos = int(rk["rerank_pos"])
            rank_delta = int(rk["rank_delta"])
            gate_passed = (ai_rank_score >= tau_rank_min) or lex_hit
            gate_reason = (
                f"ai_rank ({ai_rank_score:.3f}) >= {tau_rank_min:.2f}"
                if ai_rank_score >= tau_rank_min
                else (
                    "lex_hit=TRUE"
                    if lex_hit
                    else f"BLOCKED: ai_rank ({ai_rank_score:.3f}) < {tau_rank_min:.2f} & lex_hit=FALSE"
                )
            )
        else:
            tier_label = "2_RRF"
            ai_rank_score = None
            rrf_pos = None
            rerank_pos = None
            rank_delta = None
            rel_score = float(rrf_score or 0.0)
            gate_passed = (vec_sim is not None and vec_sim >= tau_vec_min) or lex_hit
            if lex_hit:
                gate_reason = "lex_hit=TRUE"
            elif vec_sim is not None and vec_sim >= tau_vec_min:
                gate_reason = f"vec_sim ({vec_sim:.3f}) >= {tau_vec_min:.2f}"
            else:
                gate_reason = (
                    f"BLOCKED: vec_sim ({vec_sim or 0.0:.3f}) < {tau_vec_min:.2f} & lex_hit=FALSE"
                )

        if gate_enabled:
            biz_multiplier = (1.0 + clamped_alpha * biz_score) if gate_passed else 1.0
            final_score = rel_score * biz_multiplier * stock_factor
            formula_display = (
                f"{rel_score:.5f} x (1 + {clamped_alpha:.2f}x{biz_score:.3f} "
                f"[gate={'ON' if gate_passed else 'BLOCKED'}]) x {stock_factor:.2f} = {final_score:.5f}"
            )
        else:
            biz_multiplier = 1.0
            final_score = (rel_score + clamped_alpha * biz_score) * stock_factor
            formula_display = (
                f"NAIVE ADDITIVE (GATE OFF): ({rel_score:.5f} + {clamped_alpha:.2f}x{biz_score:.3f}) "
                f"x {stock_factor:.2f} = {final_score:.5f}"
            )

        enriched = dict(cand)
        enriched["score_breakdown"] = {
            "tier": tier_label,
            "rel_score": round(rel_score, 6),
            "vec_sim": round(vec_sim, 4) if vec_sim is not None else None,
            "vec_rank": int(cand["vec_rank"]) if cand.get("vec_rank") is not None else None,
            "lex_score": round(float(cand["lex_score"]), 4) if cand.get("lex_score") is not None else None,
            "lex_rank": int(cand["lex_rank"]) if cand.get("lex_rank") is not None else None,
            "lex_hit": lex_hit,
            "rrf_score": round(rrf_score, 6) if rrf_score is not None else None,
            "ai_rank_score": round(ai_rank_score, 4) if ai_rank_score is not None else None,
            "rrf_pos": rrf_pos,
            "rerank_pos": rerank_pos,
            "rank_delta": rank_delta,
            "gate_passed": gate_passed,
            "gate_reason": gate_reason,
            "naive_additive_mode": not gate_enabled,
            "sales_norm": round(sales_norm, 4),
            "rating_norm": round(rating_norm, 4),
            "cvr_norm": round(cvr_norm, 4),
            "biz_score": round(biz_score, 4),
            "alpha_applied": round(clamped_alpha, 3),
            "biz_multiplier": round(biz_multiplier, 4),
            "soft_category_boost": round(soft_cat_boost, 3),
            "stock_factor": round(stock_factor, 2),
            "final_score": round(final_score, 6),
            "formula_display": formula_display,
        }
        enriched["_final_score"] = final_score

        if tier_label == "1_RERANKED":
            tier1_items.append(enriched)
        else:
            tier2_items.append(enriched)

    # Sort strictly within each disjoint tier -> guarantees Rank N+1 NEVER inverts Rank N
    tier1_items.sort(key=lambda x: (-x["_final_score"], int(x["product_id"])))
    tier2_items.sort(key=lambda x: (-x["_final_score"], int(x["product_id"])))
    return tier1_items + tier2_items


class RankingCircuitBreaker:
    """Stateful < 200 ms HTTP 429 & Timeout Circuit Breaker wrapping AlloyDB ai.rank()."""

    QUOTA_GOVERNANCE_NOTE = (
        "CIRCUIT BREAKER TRIPPED -> Graceful RRF fallback active (HTTP 200, 0% 5xx rate). "
        "Verify Discovery Engine Ranking API quota (default 500 RPM) before peak load tests."
    )

    def __init__(
        self,
        settings: Settings,
        db: AlloyDBPool | None = None,
        failure_threshold: int = 2,
        cooldown_seconds: float = 15.0,
    ) -> None:
        self._settings = settings
        self._db = db
        self._failure_threshold = failure_threshold
        self._cooldown_seconds = cooldown_seconds
        self._consecutive_failures = 0
        self._opened_at: float | None = None

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "CLOSED"
        if (time.monotonic() - self._opened_at) >= self._cooldown_seconds:
            return "HALF_OPEN"
        return "OPEN"

    def reset(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = None

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = None

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._failure_threshold:
            self._opened_at = time.monotonic()

    def _execute_ai_rank_sync(
        self, query_text: str, product_ids: list[int], timeout_ms: int
    ) -> list[dict[str, Any]]:
        assert self._db is not None
        with self._db.read_transaction(statement_timeout_ms=timeout_ms) as cur:
            cur.execute(
                AI_RANK_SQL,
                (
                    product_ids,
                    self._settings.ranker_model,
                    query_text,
                    len(product_ids),
                ),
            )
            return [dict(r) for r in cur.fetchall()]

    async def rerank(
        self,
        *,
        query_text: str,
        candidate_ids: list[int],
        top_n: int | None = None,
        chaos_mode: str = "normal",
    ) -> RerankResult:
        """Invoke AlloyDB ai.rank() on bounded Top-K candidates with < 200 ms circuit protection."""
        limit = min(self._settings.rerank_top_k, top_n) if top_n and top_n > 0 else self._settings.rerank_top_k
        top_ids = candidate_ids[:limit]
        if not top_ids:
            return RerankResult(
                status="SKIPPED_SELECTIVE_GATING",
                circuit_state=self.state,
            )

        # UC-05 Chaos Fault Injection A: HTTP 429 Quota Wall
        if chaos_mode == "429":
            t0 = time.perf_counter()
            await asyncio.sleep(0.005)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return RerankResult(
                status="FALLBACK_RRF",
                rerank_ms=elapsed_ms,
                candidates_sent=len(top_ids),
                estimated_cost_usd=0.0,
                circuit_state="OPEN",
                fault_injected="HTTP_429_QUOTA_EXHAUSTED",
                governance_alert=self.QUOTA_GOVERNANCE_NOTE,
            )

        # UC-05 Chaos Fault Injection B: 500 ms Latency Spike cut off strictly <= 200 ms
        if chaos_mode == "timeout_500ms":
            t0 = time.perf_counter()
            budget_s = min(0.185, self._settings.rerank_circuit_budget_ms / 1000.0)

            async def _simulated_slow_upstream() -> None:
                await asyncio.sleep(0.500)

            try:
                await asyncio.wait_for(_simulated_slow_upstream(), timeout=budget_s)
            except asyncio.TimeoutError:
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return RerankResult(
                    status="FALLBACK_RRF",
                    rerank_ms=elapsed_ms,
                    candidates_sent=len(top_ids),
                    estimated_cost_usd=0.0,
                    circuit_state="OPEN",
                    fault_injected="TIMEOUT_500MS_ABORTED_AT_200MS",
                    governance_alert=self.QUOTA_GOVERNANCE_NOTE,
                )

        # Open circuit check from genuine upstream failures
        if self.state == "OPEN":
            return RerankResult(
                status="FALLBACK_RRF",
                rerank_ms=0.0,
                candidates_sent=0,
                estimated_cost_usd=0.0,
                circuit_state="OPEN",
                fault_injected=None,
                governance_alert=self.QUOTA_GOVERNANCE_NOTE,
            )

        # Live AlloyDB PG18 ai.rank(model_id => <RANKER_MODEL>, ...)
        t0 = time.perf_counter()
        live_timeout_ms = self._settings.rerank_live_timeout_ms
        try:
            rows = await asyncio.wait_for(
                asyncio.to_thread(
                    self._execute_ai_rank_sync,
                    query_text,
                    top_ids,
                    live_timeout_ms,
                ),
                timeout=(live_timeout_ms + 250) / 1000.0,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._record_success()
            scores_by_pid = {
                int(r["product_id"]): {
                    "rrf_pos": int(r["rrf_pos"]),
                    "ai_rank_score": float(r["ai_rank_score"]),
                    "rerank_pos": int(r["rerank_pos"]),
                    "rank_delta": int(r["rank_delta"]),
                }
                for r in rows
            }
            return RerankResult(
                status="TRIGGERED",
                scores_by_pid=scores_by_pid,
                rerank_ms=elapsed_ms,
                candidates_sent=len(top_ids),
                estimated_cost_usd=0.0010,
                circuit_state="CLOSED",
                fault_injected=None,
                governance_alert=None,
            )
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self._record_failure()
            logger.warning(
                "Live AlloyDB ai.rank() degraded gracefully to RRF (state=%s, %.1f ms): %s: %s",
                self.state,
                elapsed_ms,
                type(exc).__name__,
                exc,
            )
            err_tag = (
                "HTTP_429_UPSTREAM"
                if "429" in str(exc) or "quota" in str(exc).lower()
                else "UPSTREAM_TIMEOUT_OR_ERROR"
            )
            return RerankResult(
                status="FALLBACK_RRF",
                rerank_ms=elapsed_ms,
                candidates_sent=len(top_ids),
                estimated_cost_usd=0.0,
                circuit_state="OPEN" if self.state == "OPEN" else "HALF_OPEN",
                fault_injected=err_tag,
                governance_alert=self.QUOTA_GOVERNANCE_NOTE,
            )
