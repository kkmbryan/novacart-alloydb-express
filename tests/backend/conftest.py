"""Shared pytest fixtures for NovaCart AlloyDB Express Backend offline unit tests."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

# Ensure `src/backend` is importable when running `pytest tests/backend/` from repo root
BACKEND_DIR = Path(__file__).resolve().parents[2] / "src" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.cache.memory import InMemoryTTLCache
from app.config import Settings
from app.services.intent_router import IntentRouter


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        GCP_PROJECT_ID="example-public-project",
        GCP_REGION="us-west1",
        GCS_BUCKET_NAME="example-novacart-bucket",
        ALLOYDB_INSTANCE_URI="projects/example-public-project/locations/us-west1/clusters/novacart/instances/primary",
        ALLOYDB_DB_NAME="novacart_search",
        ALLOYDB_DB_USER="sa-novacart-backend@example-public-project.iam",
        ALLOYDB_IP_TYPE="PSC",
        CACHE_BACKEND="memory",
        AI_FUNCTIONS_MODEL_ID="gemini-2.5-flash",
        RANKER_MODEL="semantic-ranker-fast-005",
        SKIP_DB_STARTUP_LOAD=True,
    )


@pytest.fixture
def sample_router_policies() -> list[dict[str, Any]]:
    """Mirror of db/seed/06_intent_router_seed.sql 5-class policies."""
    return [
        {
            "intent_code": "EXACT_SKU_MODEL",
            "w_kw": 0.85,
            "w_vec": 0.15,
            "rrf_k": 60,
            "gate_rerank": False,
            "rerank_top_n": 0,
            "description": "Exact SKU or alphanumeric model code (Selective Gating bypasses ai.rank())",
            "params_json": {"max_tokens": 5, "boost_exact_sku": 10.0},
        },
        {
            "intent_code": "BRAND_CATEGORY",
            "w_kw": 0.65,
            "w_vec": 0.35,
            "rrf_k": 60,
            "gate_rerank": False,
            "rerank_top_n": 0,
            "description": "Brand match paired with category noun (Selective Gating bypasses ai.rank())",
            "params_json": {"max_tokens": 4, "max_attr_hits": 1},
        },
        {
            "intent_code": "ATTRIBUTE_SPECIFIC",
            "w_kw": 0.45,
            "w_vec": 0.55,
            "rrf_k": 60,
            "gate_rerank": False,
            "rerank_top_n": 25,
            "description": "Multi-attribute or technical specification filter query",
            "params_json": {"min_attr_hits_solo": 2, "min_attr_hits_with_tokens": 1, "min_tokens": 2},
        },
        {
            "intent_code": "NATURAL_LANGUAGE",
            "w_kw": 0.20,
            "w_vec": 0.80,
            "rrf_k": 60,
            "gate_rerank": True,
            "rerank_top_n": 30,
            "description": "Conversational, persona, pain-point, or USD budget query (ai.rank() enabled)",
            "params_json": {
                "min_en_words": 5,
                "max_attr_hits_for_en_nl": 2,
                "rewrite_vec_sim_threshold": 0.45,
            },
        },
        {
            "intent_code": "BROAD_EXPLORATORY",
            "w_kw": 0.35,
            "w_vec": 0.65,
            "rrf_k": 60,
            "gate_rerank": False,
            "rerank_top_n": 25,
            "description": "Broad exploratory category browsing query",
            "params_json": {},
        },
    ]


@pytest.fixture
def sample_router_terms() -> list[dict[str, Any]]:
    """Mirror of db/seed/06_intent_router_seed.sql & v_intent_router_dictionary."""
    return [
        # Brands
        {"namespace": "brand", "pattern": "dyson", "canonical_value": "Dyson", "canonical_label": "Dyson", "match_mode": "auto", "priority": 100},
        {"namespace": "brand", "pattern": "sony", "canonical_value": "Sony", "canonical_label": "Sony", "match_mode": "auto", "priority": 100},
        {"namespace": "brand", "pattern": "north face", "canonical_value": "The North Face", "canonical_label": "The North Face", "match_mode": "ascii_word", "priority": 50},
        {"namespace": "brand", "pattern": "delonghi", "canonical_value": "De'Longhi", "canonical_label": "De'Longhi", "match_mode": "ascii_word", "priority": 50},
        # NL cues (English)
        {"namespace": "nl_cue_en", "pattern": "quiet", "canonical_value": "quiet", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "under", "canonical_value": "under", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "for tall", "canonical_value": "for tall", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "long flights", "canonical_value": "long flights", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "college dorm", "canonical_value": "college dorm", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "safe for", "canonical_value": "safe for", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "nl_cue_en", "pattern": "trending", "canonical_value": "trending", "match_mode": "ascii_word", "priority": 100},
        # Attr cues
        {"namespace": "attr_cue", "pattern": "waterproof", "canonical_value": "waterproof", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "lightweight", "canonical_value": "lightweight", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "carry-on", "canonical_value": "carry-on", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "noise cancelling", "canonical_value": "noise cancelling", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "bone conduction", "canonical_value": "bone conduction", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "wireless", "canonical_value": "wireless", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "attr_cue", "pattern": "ergonomic", "canonical_value": "ergonomic", "match_mode": "ascii_word", "priority": 100},
        # Category nouns & device placeholders
        {"namespace": "category_noun", "pattern": "espresso machine", "canonical_value": "espresso machine", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "category_noun", "pattern": "headphones", "canonical_value": "headphones", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "category_noun", "pattern": "desk lamp", "canonical_value": "desk lamp", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "device_placeholder", "pattern": "gadget", "canonical_value": "gadget", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "device_placeholder", "pattern": "machine", "canonical_value": "machine", "match_mode": "ascii_word", "priority": 100},
        # Tech spec exclusions, model prefixes, unit suffixes
        {"namespace": "tech_spec_exclusion", "pattern": "16gb", "canonical_value": "16gb", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "tech_spec_exclusion", "pattern": "20oz", "canonical_value": "20oz", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "tech_spec_exclusion", "pattern": "4k", "canonical_value": "4k", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "model_code_prefix", "pattern": "rtx", "canonical_value": "rtx", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "model_code_prefix", "pattern": "dyson", "canonical_value": "dyson", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "model_code_prefix", "pattern": "wh-1000", "canonical_value": "wh-1000", "match_mode": "substring", "priority": 100},
        {"namespace": "unit_suffix", "pattern": "oz", "canonical_value": "oz", "match_mode": "substring", "priority": 100},
        {"namespace": "unit_suffix", "pattern": "gb", "canonical_value": "gb", "match_mode": "substring", "priority": 100},
        {"namespace": "unit_suffix", "pattern": "inch", "canonical_value": "inch", "match_mode": "substring", "priority": 100},
        # Track B CIR Colors (priorities 20 > 40 > 80)
        {"namespace": "cir_color", "pattern": "wine red", "canonical_value": "red", "canonical_label": "Red", "match_mode": "ascii_word", "priority": 20},
        {"namespace": "cir_color", "pattern": "crimson", "canonical_value": "red", "canonical_label": "Red", "match_mode": "ascii_word", "priority": 40},
        {"namespace": "cir_color", "pattern": "red", "canonical_value": "red", "canonical_label": "Red", "match_mode": "ascii_word", "priority": 80},
        {"namespace": "cir_color", "pattern": "matte black", "canonical_value": "black", "canonical_label": "Black", "match_mode": "ascii_word", "priority": 20},
        {"namespace": "cir_color", "pattern": "charcoal", "canonical_value": "black", "canonical_label": "Black", "match_mode": "ascii_word", "priority": 40},
        {"namespace": "cir_color", "pattern": "black", "canonical_value": "black", "canonical_label": "Black", "match_mode": "ascii_word", "priority": 80},
        {"namespace": "cir_color", "pattern": "brushed metal", "canonical_value": "silver", "canonical_label": "Silver / Gray", "match_mode": "ascii_word", "priority": 20},
        {"namespace": "cir_color", "pattern": "tan", "canonical_value": "beige", "canonical_label": "Beige", "match_mode": "ascii_word", "priority": 40},
        {"namespace": "cir_color", "pattern": "beige", "canonical_value": "beige", "canonical_label": "Beige", "match_mode": "ascii_word", "priority": 80},
        # Track B CIR Attributes
        {"namespace": "cir_attribute", "pattern": "waterproof", "canonical_value": "waterproof", "canonical_label": "Waterproof", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "cir_attribute", "pattern": "brushed metal", "canonical_value": "brushed metal", "canonical_label": "Brushed Metal", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "cir_attribute", "pattern": "lightweight", "canonical_value": "lightweight", "canonical_label": "Lightweight", "match_mode": "ascii_word", "priority": 100},
        {"namespace": "cir_attribute", "pattern": "matte", "canonical_value": "matte", "canonical_label": "Matte Finish", "match_mode": "ascii_word", "priority": 100},
    ]


@pytest.fixture
def loaded_router(
    test_settings: Settings,
    sample_router_terms: list[dict[str, Any]],
    sample_router_policies: list[dict[str, Any]],
) -> IntentRouter:
    router = IntentRouter(settings=test_settings)
    router.load_from_records(sample_router_terms, sample_router_policies, source="test_seed")
    return router


@pytest.fixture
def memory_cache(test_settings: Settings) -> InMemoryTTLCache:
    return InMemoryTTLCache(test_settings)
