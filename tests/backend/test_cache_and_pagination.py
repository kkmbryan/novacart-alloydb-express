"""Unit tests for zero-cost pluggable InMemoryTTLCache, LRU/TTL expiry, and Top-300 pagination."""

from __future__ import annotations

import pytest

from app.cache.memory import InMemoryTTLCache
from app.cache.valkey import ValkeyCacheStore, build_cache_store
from app.config import Settings


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestInMemoryTTLCache:
    def test_factory_defaults_to_zero_cost_memory_backend(self, test_settings: Settings) -> None:
        cache = build_cache_store(test_settings)
        assert isinstance(cache, InMemoryTTLCache)
        assert cache.backend_name == "memory"
        ping = cache.ping()
        assert ping["status"] == "OK"
        assert ping["details"]["idle_cost_usd_per_hr"] == 0.0

    def test_factory_selects_valkey_when_configured(self) -> None:
        cfg = Settings(CACHE_BACKEND="valkey", SKIP_DB_STARTUP_LOAD=True)
        cache = build_cache_store(cfg)
        assert isinstance(cache, ValkeyCacheStore)
        assert cache.backend_name == "valkey"

    def test_l1_cache_hit_and_ttl_expiration(self, test_settings: Settings) -> None:
        clock = FakeClock()
        cache = InMemoryTTLCache(test_settings, clock=clock)

        cache.set_l1_cache("k1", {"effective_query": "espresso", "pool_ids": [1, 2, 3]}, ttl_s=60)
        val, _ = cache.get_l1_cache("k1")
        assert val is not None
        assert val["pool_ids"] == [1, 2, 3]

        clock.advance(61.0)
        expired, _ = cache.get_l1_cache("k1")
        assert expired is None

    def test_lru_eviction_respects_max_items(self) -> None:
        clock = FakeClock()
        cfg = Settings(CACHE_MEMORY_MAX_ITEMS=64, SKIP_DB_STARTUP_LOAD=True)
        cache = InMemoryTTLCache(cfg, clock=clock)
        for i in range(80):
            cache.set_l1_cache(f"key_{i}", {"i": i}, ttl_s=300)

        # Oldest keys evicted, newest retained
        oldest, _ = cache.get_l1_cache("key_0")
        newest, _ = cache.get_l1_cache("key_79")
        assert oldest is None
        assert newest == {"i": 79}

    def test_top300_pagination_pool_slicing_and_recovery_spec(self, test_settings: Settings) -> None:
        clock = FakeClock()
        cache = InMemoryTTLCache(test_settings, clock=clock)

        product_ids = list(range(1001, 1301))  # 300 products
        cache.store_pagination_pool(
            "pool_abc",
            product_ids,
            {"total_pool_size": 300, "query": "headphones"},
            recovery_spec={"query": "headphones", "page": 1, "page_size": 20},
            ttl_s=120,
        )

        # Page 1: indices 0..19 inclusive (Redis LRANGE semantics)
        p1, meta1, _ = cache.read_pagination_slice("pool_abc", 0, 19)
        assert len(p1) == 20
        assert p1[0] == 1001
        assert p1[-1] == 1020
        assert meta1 is not None
        assert meta1["remaining_ttl_s"] <= 120

        # Page 2: indices 20..39 inclusive -> zero overlap with Page 1
        p2, _, _ = cache.read_pagination_slice("pool_abc", 20, 39)
        assert len(p2) == 20
        assert set(p1).isdisjoint(set(p2))
        assert p2[0] == 1021

        # Pool TTL expires after 121s, while recovery_spec survives longer
        clock.advance(121.0)
        p_exp, meta_exp, _ = cache.read_pagination_slice("pool_abc", 0, 19)
        assert p_exp == []
        assert meta_exp is None
        spec = cache.get_recovery_spec("pool_abc")
        assert spec is not None
        assert spec["query"] == "headphones"

    def test_signals_epoch_and_chaos_mode(self, memory_cache: InMemoryTTLCache) -> None:
        assert memory_cache.get_signals_epoch() == 0
        assert memory_cache.bump_signals_epoch() == 1
        assert memory_cache.bump_signals_epoch() == 2

        assert memory_cache.get_chaos_mode() == "normal"
        memory_cache.set_chaos_mode("429")
        assert memory_cache.get_chaos_mode() == "429"
        with pytest.raises(ValueError):
            memory_cache.set_chaos_mode("invalid_mode")
