"""Unit tests for Aho-Corasick Intent Router, English/USD budget parser, and Track B CIR."""

from __future__ import annotations

import pytest

from app.services.aho_corasick import AhoCorasickAutomaton, is_ascii_word_bounded
from app.services.intent_router import IntentRouter
from app.services.text_normalizer import normalize_search_query, parse_usd_budget


class TestAhoCorasickAutomaton:
    def test_ascii_word_boundary_prevents_false_substring_matches(self) -> None:
        assert is_ascii_word_bounded("red sneaker", 0, 3) is True
        assert is_ascii_word_bounded("credit card", 1, 4) is False
        assert is_ascii_word_bounded("titanium watch", 2, 5) is False
        assert is_ascii_word_bounded("matte black lamp", 6, 11) is True

    def test_single_pass_overlapping_matches(self) -> None:
        ac: AhoCorasickAutomaton[str] = AhoCorasickAutomaton()
        ac.add_word("black", "base")
        ac.add_word("matte black", "shade")
        ac.build()

        found = [(m.pattern, m.payload, m.start, m.end) for m in ac.iter_matches("matte black lamp")]
        assert ("matte black", "shade", 0, 11) in found
        assert ("black", "base", 6, 11) in found

    def test_mutate_after_build_raises(self) -> None:
        ac: AhoCorasickAutomaton[str] = AhoCorasickAutomaton()
        ac.add_word("red", "red")
        ac.build()
        with pytest.raises(RuntimeError):
            ac.add_word("blue", "blue")


class TestUSDBudgetParser:
    @pytest.mark.parametrize(
        ("text", "expected_min", "expected_max"),
        [
            ("under $100", None, 100.0),
            ("below $50", None, 50.0),
            ("less than $75.50", None, 75.5),
            ("<= $200", None, 200.0),
            ("$50-$150", 50.0, 150.0),
            ("$50 - $150", 50.0, 150.0),
            ("between $40 and $120", 40.0, 120.0),
            ("over $80", 80.0, None),
            ("at least $120 and under $350", 120.0, 350.0),
            ("under $1.5k", None, 1500.0),
            ("$250 or less", None, 250.0),
            ("quiet espresso machine under $400 with strong durability", None, 400.0),
            # Must NOT confuse model codes / dimensions with prices
            ("20-inch carry-on suitcase", None, None),
            ("Sony WH-1000XM5 wireless headphones", None, None),
            ("RTX 5080 16GB graphics card", None, None),
        ],
    )
    def test_usd_budget_parsing(
        self, text: str, expected_min: float | None, expected_max: float | None
    ) -> None:
        min_p, max_p = parse_usd_budget(text)
        assert min_p == expected_min
        assert max_p == expected_max


class TestIntentRouterClassification:
    def test_uninitialized_router_raises_zero_hardcode_guard(self) -> None:
        router = IntentRouter()
        assert router.is_initialized is False
        with pytest.raises(RuntimeError, match="not initialized"):
            router.classify("espresso machine")

    def test_missing_required_policy_raises(self, sample_router_terms) -> None:
        router = IntentRouter()
        with pytest.raises(ValueError, match="Missing required intent router policies"):
            router.load_from_records(
                sample_router_terms,
                [{"intent_code": "EXACT_SKU_MODEL", "w_kw": 0.85, "w_vec": 0.15}],
            )

    def test_exact_sku_and_model_routing_skips_rerank(self, loaded_router: IntentRouter) -> None:
        for query in ("Dyson V15", "RTX 5080", "NC-HERO-0012", "WH-1000XM5", "SKU: 9843211"):
            dec = loaded_router.classify(query, selective_gating=True, page=1)
            assert dec.intent == "EXACT_SKU_MODEL", f"Expected EXACT_SKU_MODEL for {query!r}, got {dec.intent}"
            assert dec.w_kw == pytest.approx(0.85)
            assert dec.w_vec == pytest.approx(0.15)
            assert dec.trigger_rerank is False
            assert dec.router_ms < 5.0

    def test_natural_language_and_usd_budget_triggers_rerank(self, loaded_router: IntentRouter) -> None:
        q = "quiet espresso machine under $400 with strong durability reviews and trending 30-day sales"
        dec = loaded_router.classify(q, selective_gating=True, page=1)
        assert dec.intent == "NATURAL_LANGUAGE"
        assert dec.w_kw == pytest.approx(0.20)
        assert dec.w_vec == pytest.approx(0.80)
        assert dec.trigger_rerank is True
        assert dec.parsed_max_price_usd == 400.0

    def test_brand_category_skips_rerank(self, loaded_router: IntentRouter) -> None:
        dec = loaded_router.classify("Sony headphones", selective_gating=True, page=1)
        assert dec.intent == "BRAND_CATEGORY"
        assert dec.matched_brand == "Sony"
        assert dec.trigger_rerank is False

    def test_attribute_specific_routing(self, loaded_router: IntentRouter) -> None:
        dec = loaded_router.classify("waterproof lightweight carry-on", selective_gating=True, page=1)
        assert dec.intent == "ATTRIBUTE_SPECIFIC"
        assert "waterproof" in dec.matched_attrs
        assert "lightweight" in dec.matched_attrs

    def test_broad_exploratory_routing(self, loaded_router: IntentRouter) -> None:
        dec = loaded_router.classify("desk lamp", selective_gating=True, page=1)
        assert dec.intent == "BROAD_EXPLORATORY"
        assert dec.w_vec == pytest.approx(0.65)

    def test_page_2_never_triggers_rerank(self, loaded_router: IntentRouter) -> None:
        dec = loaded_router.classify(
            "ergonomic lumbar support office chair for tall people under $350",
            selective_gating=False,
            page=2,
        )
        assert dec.trigger_rerank is False

    def test_hot_reload_updates_weights_atomically(
        self, loaded_router: IntentRouter, sample_router_terms, sample_router_policies
    ) -> None:
        updated_policies = [dict(p) for p in sample_router_policies]
        for p in updated_policies:
            if p["intent_code"] == "BROAD_EXPLORATORY":
                p["w_kw"] = 0.50
                p["w_vec"] = 0.50
        stats = loaded_router.load_from_records(sample_router_terms, updated_policies, source="hot_reload")
        assert stats["source"] == "hot_reload"
        dec = loaded_router.classify("desk lamp")
        assert dec.w_kw == pytest.approx(0.50)
        assert dec.w_vec == pytest.approx(0.50)


class TestTrackBCIRParser:
    def test_color_priority_usd_budget_and_attributes(self, loaded_router: IntentRouter) -> None:
        res = loaded_router.parse_cir_modifier("matte black brushed metal under $120")
        assert res.extractor == "rule_dict"
        assert res.target_color == "black"
        assert res.target_color_label == "Black"
        assert res.max_price_usd == 120.0
        assert res.min_price_usd is None
        assert "brushed metal" in res.attributes
        assert "matte" in res.attributes

    def test_range_and_shade_color_extraction(self, loaded_router: IntentRouter) -> None:
        res = loaded_router.parse_cir_modifier("wine red waterproof $50-$150")
        assert res.target_color == "red"
        assert res.min_price_usd == 50.0
        assert res.max_price_usd == 150.0
        assert "waterproof" in res.attributes

    def test_word_boundary_blocks_substring_color_false_positives(self, loaded_router: IntentRouter) -> None:
        # "titanium" contains "tan", "credit" contains "red" -> neither should match!
        res = loaded_router.parse_cir_modifier("titanium credit card holder")
        assert res.target_color is None
        assert res.extractor == "none"

    def test_zero_result_rewrite_gate(self, loaded_router: IntentRouter) -> None:
        nq_known = normalize_search_query("quiet espresso machine")
        dec_known = loaded_router.classify("quiet espresso machine", normalized=nq_known)
        # Contains known category noun "espresso machine" -> do NOT rewrite
        assert loaded_router.should_trigger_zero_result_rewrite(nq_known, dec_known, 0, 0.70) is False

        # Brand + severe typo -> trigger rewrite
        nq_typo = normalize_search_query("dyson cordles vacum")
        dec_typo = loaded_router.classify("dyson cordles vacum", normalized=nq_typo)
        assert loaded_router.should_trigger_zero_result_rewrite(nq_typo, dec_typo, 0, 0.60) is True
