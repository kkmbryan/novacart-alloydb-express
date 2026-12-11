"""Thread-safe bounded In-Memory TTL LRU Cache ($0/hr idle default for AlloyDB Express).

Eliminates ~$0.08-$0.11/hr always-on Memorystore Valkey spend while preserving
sub-millisecond L1 head-query caching, Top-300 deep pagination pools, X-Ray query
sessions, and live signals_epoch invalidation across flash-sale HOT updates.
"""

from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

from app.config import Settings


class _TTLLRUStore:
    """Thread-safe bounded OrderedDict LRU with monotonic TTL expiration."""

    def __init__(self, max_items: int = 2048, clock: Callable[[], float] = time.monotonic) -> None:
        self._max_items = max(16, int(max_items))
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def _evict_expired_locked(self, now: float) -> None:
        expired = [k for k, (exp, _) in self._entries.items() if exp <= now]
        for k in expired:
            del self._entries[k]

    def set(self, key: str, value: Any, ttl_s: float) -> None:
        now = self._clock()
        expires_at = now + max(0.001, float(ttl_s))
        with self._lock:
            self._entries[key] = (expires_at, copy.deepcopy(value))
            self._entries.move_to_end(key)
            if len(self._entries) > self._max_items:
                self._evict_expired_locked(now)
            while len(self._entries) > self._max_items:
                self._entries.popitem(last=False)

    def get(self, key: str) -> tuple[Any | None, float]:
        """Return (deep_copied_value, remaining_ttl_seconds) or (None, 0.0)."""
        now = self._clock()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None, 0.0
            expires_at, val = item
            if expires_at <= now:
                del self._entries[key]
                return None, 0.0
            self._entries.move_to_end(key)
            return copy.deepcopy(val), max(0.0, expires_at - now)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def size(self) -> int:
        now = self._clock()
        with self._lock:
            self._evict_expired_locked(now)
            return len(self._entries)


class InMemoryTTLCache:
    """Default zero-cost CacheStore implementation (`CACHE_BACKEND=memory`)."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._store = _TTLLRUStore(max_items=settings.cache_memory_max_items, clock=clock)
        self._state_lock = threading.Lock()
        self._signals_epoch: int = 0
        self._chaos_mode: str = "normal"

    @property
    def backend_name(self) -> str:
        return "memory"

    def start(self) -> None:
        return None

    def close(self) -> None:
        self._store.clear()

    def ping(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        active_keys = self._store.size()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "status": "OK",
            "latency_ms": latency_ms,
            "details": {
                "backend": "memory",
                "idle_cost_usd_per_hr": 0.0,
                "active_keys": active_keys,
                "max_items": self._settings.cache_memory_max_items,
                "pool_ttl_seconds": self._settings.cache_pool_ttl_seconds,
                "l1_ttl_seconds": self._settings.cache_l1_ttl_seconds,
            },
        }

    # -------------------------------------------------------------------------
    # Signals Epoch & Chaos Mode
    # -------------------------------------------------------------------------
    def get_signals_epoch(self) -> int:
        with self._state_lock:
            return self._signals_epoch

    def bump_signals_epoch(self) -> int:
        with self._state_lock:
            self._signals_epoch += 1
            return self._signals_epoch

    def get_chaos_mode(self) -> str:
        with self._state_lock:
            return self._chaos_mode

    def set_chaos_mode(self, mode: str) -> None:
        if mode not in ("normal", "429", "timeout_500ms"):
            raise ValueError(f"Unsupported chaos_mode: {mode!r}")
        with self._state_lock:
            self._chaos_mode = mode

    # -------------------------------------------------------------------------
    # Top-300 Pagination Pool
    # -------------------------------------------------------------------------
    def store_pagination_pool(
        self,
        pool_key: str,
        product_ids: list[int],
        pool_meta: dict[str, Any],
        recovery_spec: dict[str, Any] | None = None,
        ttl_s: int | None = None,
    ) -> float:
        ttl = ttl_s if ttl_s is not None else self._settings.cache_pool_ttl_seconds
        t0 = time.perf_counter()
        self._store.set(
            f"novacart:pool:{pool_key}",
            {"ids": [int(pid) for pid in product_ids], "meta": dict(pool_meta)},
            ttl_s=ttl,
        )
        if recovery_spec is not None:
            self._store.set(
                f"novacart:poolspec:{pool_key}",
                dict(recovery_spec),
                ttl_s=max(1800, ttl * 4),
            )
        return round((time.perf_counter() - t0) * 1000.0, 3)

    def read_pagination_slice(
        self, pool_key: str, start: int, end: int
    ) -> tuple[list[int], dict[str, Any] | None, float]:
        """Inclusive slice matching Redis LRANGE(start, end) semantics."""
        t0 = time.perf_counter()
        entry, remaining_ttl = self._store.get(f"novacart:pool:{pool_key}")
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        if entry is None:
            return [], None, elapsed_ms
        all_ids: list[int] = entry["ids"]
        meta: dict[str, Any] = dict(entry["meta"])
        meta["remaining_ttl_s"] = max(0, int(remaining_ttl))
        safe_start = max(0, int(start))
        safe_end = int(end)
        if safe_end < safe_start:
            return [], meta, elapsed_ms
        return all_ids[safe_start : safe_end + 1], meta, elapsed_ms

    def get_recovery_spec(self, pool_key: str) -> dict[str, Any] | None:
        spec, _ = self._store.get(f"novacart:poolspec:{pool_key}")
        return spec if isinstance(spec, dict) else None

    # -------------------------------------------------------------------------
    # L1 Head-Query Cache
    # -------------------------------------------------------------------------
    def get_l1_cache(self, cache_key: str) -> tuple[dict[str, Any] | None, float]:
        t0 = time.perf_counter()
        val, _ = self._store.get(f"novacart:l1:{cache_key}")
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return (val if isinstance(val, dict) else None), elapsed_ms

    def set_l1_cache(
        self, cache_key: str, payload: dict[str, Any], ttl_s: int | None = None
    ) -> float:
        ttl = ttl_s if ttl_s is not None else self._settings.cache_l1_ttl_seconds
        t0 = time.perf_counter()
        self._store.set(f"novacart:l1:{cache_key}", payload, ttl_s=ttl)
        return round((time.perf_counter() - t0) * 1000.0, 3)

    # -------------------------------------------------------------------------
    # Query Session Cache (EXPLAIN ANALYZE & evaluate_query_recall)
    # -------------------------------------------------------------------------
    def store_query_session(self, session_id: str, payload: dict[str, Any]) -> None:
        self._store.set(
            f"novacart:session:{session_id}",
            payload,
            ttl_s=self._settings.cache_session_ttl_seconds,
        )

    def get_query_session(self, session_id: str) -> dict[str, Any] | None:
        val, _ = self._store.get(f"novacart:session:{session_id}")
        return val if isinstance(val, dict) else None
