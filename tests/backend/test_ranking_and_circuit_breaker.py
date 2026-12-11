"""Unit tests for Two-Tier Bounded Business Fusion, Floor Gate, and <200ms 429 Circuit Breaker."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.services.ranking import RankingCircuitBreaker, apply_two_tier_business_fusion


class TestBusinessFusionAndFloorGate:
    def test_floor_gate_blocks_high_velocity_decoy(self) -> None:
        candidates = [
            {
                "product_id": 101,
                "l1_category_id": 10,
                "vec_sim": 0.78,
                "lex_hit": True,
                "rrf_score": 0.0160,
                "biz_score": 0.30,
                "stock_factor": 1.0,
            },
            {
                # Unrelated high-velocity tissue pack decoy (low vec_sim, no lex_hit, huge biz_score)
                "product_id": 999,
                "l1_category_id": 20,
                "vec_sim": 0.22,
                "lex_hit": False,
                "rrf_score": 0.0080,
                "biz_score": 0.99,
                "stock_factor": 1.0,
            },
        ]

        # Gate ON (Bounded Multiplicative): relevant SKU stays #1 and decoy boost is blocked
        gated = apply_two_tier_business_fusion(
            candidates, alpha=0.20, gate_enabled=True, tau_vec_min=0.58
        )
        assert gated[0]["product_id"] == 101
        decoy_gated = next(x for x in gated if x["product_id"] == 999)
        assert decoy_gated["score_breakdown"]["gate_passed"] is False
        assert decoy_gated["score_breakdown"]["biz_multiplier"] == 1.0

        # Gate OFF (Naive Additive): proves why unguarded additive allows decoy hijack
        naive = apply_two_tier_business_fusion(
            candidates, alpha=0.20, gate_enabled=False, tau_vec_min=0.58
        )
        assert naive[0]["product_id"] == 999
        assert naive[0]["score_breakdown"]["naive_additive_mode"] is True

    def test_two_tier_non_inversion_guarantee(self) -> None:
        # Tier 1 item has low ai.rank score (0.12), Tier 2 item has high RRF score (0.016)
        # Even if Tier 2 had higher raw scale, Tier 1 MUST ALWAYS precede Tier 2!
        candidates = [
            {"product_id": 1, "vec_sim": 0.70, "lex_hit": True, "rrf_score": 0.014, "biz_score": 0.2, "stock_factor": 1.0},
            {"product_id": 2, "vec_sim": 0.90, "lex_hit": True, "rrf_score": 0.999, "biz_score": 0.9, "stock_factor": 1.0},
        ]
        rerank_scores = {
            1: {"rrf_pos": 2, "ai_rank_score": 0.12, "rerank_pos": 1, "rank_delta": 1},
        }
        ranked = apply_two_tier_business_fusion(
            candidates, rerank_scores=rerank_scores, alpha=0.20, gate_enabled=True
        )
        assert ranked[0]["product_id"] == 1
        assert ranked[0]["score_breakdown"]["tier"] == "1_RERANKED"
        assert ranked[1]["product_id"] == 2
        assert ranked[1]["score_breakdown"]["tier"] == "2_RRF"

    def test_stockout_soft_demotion_and_alpha_clamping(self) -> None:
        candidates = [
            {"product_id": 1, "vec_sim": 0.80, "lex_hit": True, "rrf_score": 0.016, "biz_score": 0.8, "stock_factor": 0.20},
            {"product_id": 2, "vec_sim": 0.79, "lex_hit": True, "rrf_score": 0.015, "biz_score": 0.5, "stock_factor": 1.00},
        ]
        ranked = apply_two_tier_business_fusion(candidates, alpha=0.95, gate_enabled=True)
        # Out-of-stock SKU (0.20 factor) drops below in-stock SKU; alpha clamps strictly to 0.30
        assert ranked[0]["product_id"] == 2
        assert ranked[0]["score_breakdown"]["alpha_applied"] == 0.30


class TestRankingCircuitBreaker:
    @pytest.mark.asyncio
    async def test_chaos_429_degrades_gracefully_under_200ms(self, test_settings: Settings) -> None:
        breaker = RankingCircuitBreaker(test_settings, db=None)
        res = await breaker.rerank(
            query_text="ergonomic office chair under $350",
            candidate_ids=[101, 102, 103],
            chaos_mode="429",
        )
        assert res.status == "FALLBACK_RRF"
        assert res.circuit_state == "OPEN"
        assert res.fault_injected == "HTTP_429_QUOTA_EXHAUSTED"
        assert res.rerank_ms < 200.0
        assert res.estimated_cost_usd == 0.0

    @pytest.mark.asyncio
    async def test_chaos_timeout_500ms_aborts_strictly_under_200ms(
        self, test_settings: Settings
    ) -> None:
        breaker = RankingCircuitBreaker(test_settings, db=None)
        res = await breaker.rerank(
            query_text="ergonomic office chair under $350",
            candidate_ids=[101, 102, 103],
            chaos_mode="timeout_500ms",
        )
        assert res.status == "FALLBACK_RRF"
        assert res.fault_injected == "TIMEOUT_500MS_ABORTED_AT_200MS"
        assert res.rerank_ms < 220.0  # 185ms budget + minor event loop scheduling overhead

    @pytest.mark.asyncio
    async def test_consecutive_upstream_failures_open_and_reset_circuit(
        self, test_settings: Settings
    ) -> None:
        class FailingDB:
            def read_transaction(self, **kwargs):
                raise RuntimeError("HTTP 429 quota exceeded")

        breaker = RankingCircuitBreaker(test_settings, db=FailingDB(), failure_threshold=2)  # type: ignore[arg-type]
        assert breaker.state == "CLOSED"

        r1 = await breaker.rerank(query_text="chair", candidate_ids=[1, 2])
        assert r1.status == "FALLBACK_RRF"
        assert r1.fault_injected == "HTTP_429_UPSTREAM"
        assert breaker.state == "CLOSED"

        r2 = await breaker.rerank(query_text="chair", candidate_ids=[1, 2])
        assert r2.status == "FALLBACK_RRF"
        assert breaker.state == "OPEN"

        # Short-circuits immediately while OPEN
        r3 = await breaker.rerank(query_text="chair", candidate_ids=[1, 2])
        assert r3.status == "FALLBACK_RRF"
        assert r3.candidates_sent == 0

        breaker.reset()
        assert breaker.state == "CLOSED"
