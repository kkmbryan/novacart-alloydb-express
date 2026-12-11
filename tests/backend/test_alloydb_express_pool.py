"""Unit tests for AlloyDB Express psycopg_pool, prepare_threshold=None & Auto-Resume Retry."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from google.cloud.alloydb.connector import IPTypes

from app.config import Settings
from app.db.alloydb import AlloyDBPool, is_transient_wake_error, resolve_ip_type


class _FakeCursor:
    def __init__(self, executed: list[str], fail_on_substring: str | None = None) -> None:
        self.executed = executed
        self.fail_on_substring = fail_on_substring

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append(sql)
        if self.fail_on_substring and self.fail_on_substring in sql:
            raise psycopg.errors.InsufficientPrivilege("superuser GUC cannot be changed")


class _FakeConnection:
    def __init__(self, fail_guc: str | None = None) -> None:
        self.prepare_threshold: int | None = 5  # Simulates psycopg default before pool override
        self.executed: list[str] = []
        self.fail_guc = fail_guc
        self.info = SimpleNamespace(transaction_status=psycopg.pq.TransactionStatus.IDLE)
        self.closed = False

    def rollback(self) -> None:
        self.executed.append("ROLLBACK")

    def close(self) -> None:
        self.closed = True

    @contextmanager
    def transaction(self, force_rollback: bool = False):
        self.executed.append(f"BEGIN(force_rollback={force_rollback})")
        yield
        self.executed.append("END_TX")

    def cursor(self, row_factory=None):
        return _FakeCursor(self.executed, fail_on_substring=self.fail_guc)


class _FakePool:
    def __init__(self, failures_before_ok: int = 0, conn: _FakeConnection | None = None) -> None:
        self.failures_before_ok = failures_before_ok
        self.calls = 0
        self.conn = conn or _FakeConnection()
        self.returned: list[Any] = []

    def getconn(self, timeout: float = 30.0):
        self.calls += 1
        if self.calls <= self.failures_before_ok:
            raise psycopg.OperationalError("FATAL: the database system is starting up")
        return self.conn

    def putconn(self, conn: Any) -> None:
        self.returned.append(conn)

    def get_stats(self) -> dict[str, int]:
        return {"pool_min": 0, "pool_max": 16, "pool_size": 0}

    def close(self) -> None:
        return None


class TestAlloyDBExpressPool:
    def test_resolve_ip_type_supports_psc_and_public(self) -> None:
        assert resolve_ip_type("PSC") == IPTypes.PSC
        assert resolve_ip_type("public") == IPTypes.PUBLIC
        with pytest.raises(ValueError, match="Unsupported ALLOYDB_IP_TYPE"):
            resolve_ip_type("PRIVATE_LEGACY")

    def test_transient_wake_error_detection(self) -> None:
        assert is_transient_wake_error(psycopg.OperationalError("connection refused")) is True
        assert is_transient_wake_error(RuntimeError("database is currently paused")) is True
        assert is_transient_wake_error(ValueError("invalid user input")) is False

    def test_express_auto_resume_retry_tracks_wake_telemetry_and_enforces_prepare_threshold(
        self, test_settings: Settings
    ) -> None:
        sleeps: list[float] = []
        pool = AlloyDBPool(test_settings, sleep_fn=lambda s: sleeps.append(s))
        fake_conn = _FakeConnection()
        fake_pool = _FakePool(failures_before_ok=2, conn=fake_conn)
        pool._pool = fake_pool  # type: ignore[assignment]

        with pool.read_transaction(
            scann_num_leaves=25,
            scann_pre_reordering=250,
            statement_timeout_ms=5000,
            ai_function_acceleration=True,
        ) as cur:
            cur.execute("SELECT 1")

        # Retried twice with exponential backoff, succeeded on 3rd attempt
        assert fake_pool.calls == 3
        assert len(sleeps) == 2
        assert sleeps[1] >= sleeps[0]
        assert fake_conn.prepare_threshold is None
        assert pool.wake_count == 1
        assert pool.last_wake_ms is not None
        assert pool.last_wake_at is not None

        # Verify strictly SET LOCAL (zero bare session-level SET)
        assert "SET TRANSACTION READ ONLY" in fake_conn.executed
        assert "SET LOCAL statement_timeout = '5000ms'" in fake_conn.executed
        assert "SET LOCAL scann.num_leaves_to_search = 25" in fake_conn.executed
        assert "SET LOCAL scann.pre_reordering_num_neighbors = 250" in fake_conn.executed
        assert "SET LOCAL google_ml_integration.enable_ai_function_acceleration = on" in fake_conn.executed
        assert fake_pool.returned == [fake_conn]

        tele = pool.get_express_telemetry()
        assert tele["auto_pause_safe"] is True
        assert tele["prepare_threshold"] is None
        assert tele["ip_type"] == "PSC"
        assert tele["wake_count"] == 1

    def test_preview_guc_savepoint_prevents_tx_abort_and_records_warning(
        self, test_settings: Settings
    ) -> None:
        pool = AlloyDBPool(test_settings, sleep_fn=lambda _: None)
        fake_conn = _FakeConnection(fail_guc="enable_ai_function_acceleration")
        pool._pool = _FakePool(failures_before_ok=0, conn=fake_conn)  # type: ignore[assignment]

        warnings: list[str] = []
        with pool.read_transaction(
            ai_function_acceleration=False,
            guc_warnings=warnings,
        ) as cur:
            cur.execute("SELECT 42")

        assert len(warnings) == 1
        assert "enable_ai_function_acceleration" in warnings[0]
        assert "ROLLBACK TO SAVEPOINT sp_guc_ai_accel" in fake_conn.executed
        assert "SELECT 42" in fake_conn.executed

    def test_start_initializes_real_psycopg_pool_with_min_size_zero_and_close_cleanly(
        self, test_settings: Settings
    ) -> None:
        class _DummyConnector:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        created: list[_DummyConnector] = []

        def _factory():
            c = _DummyConnector()
            created.append(c)
            return c

        pool = AlloyDBPool(test_settings, connector_factory=_factory)
        pool.start()
        try:
            assert pool._pool is not None
            assert pool._pool.min_size == 0
            assert pool._pool.max_size == test_settings.alloydb_pool_max_size
            tele = pool.get_express_telemetry()
            assert tele["auto_pause_safe"] is True
            assert isinstance(tele["pool_stats"], dict)
        finally:
            pool.close()
        assert created[0].closed is True

