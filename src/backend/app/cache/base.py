"""Pluggable CacheStore Protocol supporting $0/hr InMemoryTTLCache and optional Valkey."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class CacheStore(Protocol):
    """Unified cache interface for L1 head queries, Top-300 pagination pools, and X-Ray sessions."""

    @property
    def backend_name(self) -> str:
        """Return cache backend identifier ('memory' or 'valkey')."""
        ...

    def start(self) -> None: ...

    def close(self) -> None: ...

    def ping(self) -> dict[str, Any]: ...

    def get_signals_epoch(self) -> int: ...

    def bump_signals_epoch(self) -> int: ...

    def get_chaos_mode(self) -> str: ...

    def set_chaos_mode(self, mode: str) -> None: ...

    def store_pagination_pool(
        self,
        pool_key: str,
        product_ids: list[int],
        pool_meta: dict[str, Any],
        recovery_spec: dict[str, Any] | None = None,
        ttl_s: int | None = None,
    ) -> float: ...

    def read_pagination_slice(
        self, pool_key: str, start: int, end: int
    ) -> tuple[list[int], dict[str, Any] | None, float]: ...

    def get_recovery_spec(self, pool_key: str) -> dict[str, Any] | None: ...

    def get_l1_cache(self, cache_key: str) -> tuple[dict[str, Any] | None, float]: ...

    def set_l1_cache(
        self, cache_key: str, payload: dict[str, Any], ttl_s: int | None = None
    ) -> float: ...

    def store_query_session(self, session_id: str, payload: dict[str, Any]) -> None: ...

    def get_query_session(self, session_id: str) -> dict[str, Any] | None: ...
