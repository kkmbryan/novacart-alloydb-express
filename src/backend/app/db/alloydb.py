"""AlloyDB Express PostgreSQL 18 connection pool with Auto-Resume Retry & Telemetry.

Architecture Guarantees:
  - Uses `google-cloud-alloydb-connector` (`IPTypes.PSC` or `IPTypes.PUBLIC` via
    `ALLOYDB_IP_TYPE`, `enable_iam_auth=True`) paired with `psycopg_pool.ConnectionPool`.
  - Enforces `prepare_threshold = None` on EVERY connection before `register_vector(conn)`
    for transaction-mode pooling safety (prevents stale `_pg3_*` server prepared statements).
  - Enforces `SET LOCAL` ONLY inside explicit transactions — NEVER session-level `SET`.
  - Scale-to-Zero Connection Hygiene (ADR-08):
      * Default `min_size = 0` and `max_idle = 120s` so idle connections drain cleanly
        to 0, enabling AlloyDB Express's 15-minute auto-pause ($0/hr idle compute).
  - Graceful Express Auto-Resume Retry:
      * Handles transient wake-up / auto-resume errors (~2-20s cold wake after pause)
        with exponential backoff up to `alloydb_wake_max_elapsed_s` (~25s).
      * Tracks `last_wake_ms`, `wake_count`, and `last_wake_at` for Architect X-Ray.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import psycopg
from google.cloud.alloydb.connector import Connector, IPTypes
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from app.config import Settings

logger = logging.getLogger(__name__)

# Substrings indicating transient AlloyDB Express auto-pause wake-up / connection reset
_TRANSIENT_WAKE_MARKERS: tuple[str, ...] = (
    "starting up",
    "recovery mode",
    "not yet accepting connections",
    "cannot connect now",
    "terminating connection",
    "server closed the connection",
    "connection reset",
    "broken pipe",
    "connection refused",
    "paused",
    "resuming",
    "unexpected eof",
    "ssl syscall error",
    "timeout expired",
    "couldn't get a connection",
)


def is_transient_wake_error(exc: BaseException) -> bool:
    """Return True if exception looks like an AlloyDB Express cold-wake / transient disconnect."""
    if isinstance(
        exc,
        (
            psycopg.OperationalError,
            psycopg.InterfaceError,
            PoolTimeout,
            ConnectionError,
            TimeoutError,
            OSError,
        ),
    ):
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_WAKE_MARKERS)


def resolve_ip_type(ip_type_name: str) -> IPTypes:
    """Map env var string ('PSC' or 'PUBLIC') to AlloyDB Connector IPTypes enum."""
    normalized = (ip_type_name or "PSC").strip().upper()
    if normalized == "PSC":
        return IPTypes.PSC
    if normalized == "PUBLIC":
        return IPTypes.PUBLIC
    raise ValueError(f"Unsupported ALLOYDB_IP_TYPE: {ip_type_name!r} (expected 'PSC' or 'PUBLIC')")


def _apply_safe_guc(
    cur: psycopg.Cursor[Any],
    guc_name: str,
    value_sql: str,
    *,
    savepoint_name: str,
    warnings_out: list[str] | None = None,
) -> bool:
    """Apply a transaction-scoped SET LOCAL inside a SAVEPOINT so unsupported Preview GUCs never abort TX."""
    cur.execute(f"SAVEPOINT {savepoint_name}")
    try:
        cur.execute(f"SET LOCAL {guc_name} = {value_sql}")
        cur.execute(f"RELEASE SAVEPOINT {savepoint_name}")
        return True
    except Exception as exc:
        cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
        cur.execute(f"RELEASE SAVEPOINT {savepoint_name}")
        msg = f"SET LOCAL {guc_name} = {value_sql} skipped: {exc}"
        logger.warning(msg)
        if warnings_out is not None:
            warnings_out.append(msg)
        return False


class AlloyDBPool:
    """Thread-safe AlloyDB Express PG18 pool using AlloyDB Connector + psycopg_pool."""

    def __init__(
        self,
        settings: Settings,
        *,
        connector_factory: Callable[[], Connector] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._connector_factory = connector_factory or Connector
        self._sleep = sleep_fn
        self._connector: Connector | None = None
        self._pool: ConnectionPool | None = None
        self._lock = threading.Lock()

        # AlloyDB Express wake-up & lifecycle telemetry
        self._last_wake_ms: float | None = None
        self._wake_count: int = 0
        self._last_wake_at: str | None = None
        self._last_query_monotonic: float | None = None

    @property
    def last_wake_ms(self) -> float | None:
        return self._last_wake_ms

    @property
    def wake_count(self) -> int:
        return self._wake_count

    @property
    def last_wake_at(self) -> str | None:
        return self._last_wake_at

    def _record_wake(self, elapsed_ms: float) -> None:
        with self._lock:
            self._last_wake_ms = round(elapsed_ms, 2)
            self._wake_count += 1
            self._last_wake_at = datetime.now(timezone.utc).isoformat()

    def _create_raw_connection(self) -> psycopg.Connection[Any]:
        """Create a raw IAM-authenticated psycopg v3 connection with prepare_threshold=None."""
        if self._connector is None:
            raise RuntimeError("AlloyDBPool.start() must be called before creating connections.")
        ip_type = resolve_ip_type(self._settings.alloydb_ip_type)
        conn: psycopg.Connection[Any] = self._connector.connect(
            self._settings.alloydb_instance_uri,
            "psycopg",
            user=self._settings.alloydb_db_user,
            db=self._settings.alloydb_db_name,
            enable_iam_auth=True,
            ip_type=ip_type,
            prepare_threshold=None,
        )
        # Enforce prepare_threshold = None explicitly before register_vector()
        conn.prepare_threshold = None
        register_vector(conn)
        return conn

    def _make_connection_class(self) -> type[psycopg.Connection[Any]]:
        pool_owner = self

        class _AlloyDBExpressConnection(psycopg.Connection):  # type: ignore[type-arg]
            @classmethod
            def connect(cls, conninfo: str = "", **kwargs: Any) -> psycopg.Connection[Any]:
                return pool_owner._create_raw_connection()

        return _AlloyDBExpressConnection

    def start(self) -> None:
        """Lazily initialize AlloyDB Connector and psycopg_pool (min_size=0 for auto-pause)."""
        with self._lock:
            if self._pool is not None:
                return
            ip_type = resolve_ip_type(self._settings.alloydb_ip_type)
            logger.info(
                "Initializing AlloyDB Express psycopg_pool (ip_type=%s, min_size=%d, max_size=%d) -> %s / db=%s",
                ip_type.name,
                self._settings.alloydb_pool_min_size,
                self._settings.alloydb_pool_max_size,
                self._settings.alloydb_instance_uri,
                self._settings.alloydb_db_name,
            )
            self._connector = self._connector_factory()
            self._pool = ConnectionPool(
                conninfo="",
                connection_class=self._make_connection_class(),
                min_size=self._settings.alloydb_pool_min_size,
                max_size=self._settings.alloydb_pool_max_size,
                max_idle=self._settings.alloydb_pool_max_idle_s,
                max_lifetime=self._settings.alloydb_pool_max_lifetime_s,
                timeout=self._settings.alloydb_pool_timeout_s,
                check=ConnectionPool.check_connection,
                open=True,
            )

    def close(self) -> None:
        with self._lock:
            pool = self._pool
            connector = self._connector
            self._pool = None
            self._connector = None
        if pool is not None:
            try:
                pool.close()
            except Exception as exc:
                logger.warning("Error closing psycopg_pool cleanly: %s", exc)
        if connector is not None:
            try:
                connector.close()
            except Exception as exc:
                logger.warning("Error closing AlloyDB Connector cleanly: %s", exc)

    def _ensure_pool(self) -> ConnectionPool:
        if self._pool is None:
            self.start()
        assert self._pool is not None
        return self._pool

    def _acquire_connection_with_wake_retry(self) -> tuple[psycopg.Connection[Any], float]:
        """Acquire a healthy psycopg connection, absorbing AlloyDB Express cold-resume wake-ups."""
        pool = self._ensure_pool()
        t_overall = time.perf_counter()
        max_attempts = max(1, int(self._settings.alloydb_wake_max_attempts))
        backoff = float(self._settings.alloydb_wake_initial_backoff_s)
        max_elapsed = float(self._settings.alloydb_wake_max_elapsed_s)

        idle_before_s = (
            (time.monotonic() - self._last_query_monotonic)
            if self._last_query_monotonic is not None
            else 0.0
        )

        last_exc: BaseException | None = None
        retries_performed = 0

        for attempt in range(1, max_attempts + 1):
            try:
                conn = pool.getconn(timeout=self._settings.alloydb_pool_timeout_s)
                # Ensure prepare_threshold=None on every checkout
                conn.prepare_threshold = None
                acquire_ms = round((time.perf_counter() - t_overall) * 1000.0, 2)
                self._last_query_monotonic = time.monotonic()

                # Detect cold Express auto-resume either via retries or noticeable cold handshake
                if retries_performed > 0 or (acquire_ms >= 1200.0 and idle_before_s >= 60.0):
                    self._record_wake(acquire_ms)
                    logger.info(
                        "AlloyDB Express wake-up absorbed cleanly in %.1f ms (retries=%d).",
                        acquire_ms,
                        retries_performed,
                    )
                return conn, acquire_ms
            except Exception as exc:
                last_exc = exc
                elapsed_s = time.perf_counter() - t_overall
                if (
                    attempt >= max_attempts
                    or elapsed_s >= max_elapsed
                    or not is_transient_wake_error(exc)
                ):
                    raise
                retries_performed += 1
                sleep_s = min(backoff, 4.0, max(0.05, max_elapsed - elapsed_s))
                logger.warning(
                    "AlloyDB Express transient wake-up error (attempt %d/%d, %.1fs elapsed); "
                    "retrying in %.2fs: %s",
                    attempt,
                    max_attempts,
                    elapsed_s,
                    sleep_s,
                    exc,
                )
                self._sleep(sleep_s)
                backoff = min(backoff * 2.0, 4.0)

        assert last_exc is not None
        raise last_exc

    def _release_connection(self, conn: psycopg.Connection[Any], broken: bool = False) -> None:
        pool = self._pool
        if pool is None:
            try:
                conn.close()
            except Exception:
                pass
            return
        if broken:
            try:
                conn.close()
            except Exception:
                pass
        try:
            pool.putconn(conn)
        except Exception as exc:
            logger.warning("Failed to return connection to psycopg_pool: %s", exc)

    def _configure_transaction_gucs(
        self,
        cur: psycopg.Cursor[Any],
        *,
        read_only: bool,
        statement_timeout_ms: int | None,
        scann_num_leaves: int | None,
        scann_pre_reordering: int | None,
        ai_function_acceleration: bool | None,
        preview_ai_functions: bool | None,
        guc_warnings: list[str] | None,
    ) -> None:
        if read_only:
            cur.execute("SET TRANSACTION READ ONLY")
        if statement_timeout_ms is not None:
            ms = max(50, min(int(statement_timeout_ms), 120000))
            cur.execute(f"SET LOCAL statement_timeout = '{ms}ms'")
        if scann_num_leaves is not None:
            leaves = max(1, min(int(scann_num_leaves), 1000))
            cur.execute(f"SET LOCAL scann.num_leaves_to_search = {leaves}")
        if scann_pre_reordering is not None:
            pre = max(20, min(int(scann_pre_reordering), 10000))
            cur.execute(f"SET LOCAL scann.pre_reordering_num_neighbors = {pre}")
        if ai_function_acceleration is not None:
            val = "on" if ai_function_acceleration else "off"
            _apply_safe_guc(
                cur,
                "google_ml_integration.enable_ai_function_acceleration",
                val,
                savepoint_name="sp_guc_ai_accel",
                warnings_out=guc_warnings,
            )
        if preview_ai_functions is not None:
            val = "on" if preview_ai_functions else "off"
            _apply_safe_guc(
                cur,
                "google_ml_integration.enable_preview_ai_functions",
                val,
                savepoint_name="sp_guc_preview_ai",
                warnings_out=guc_warnings,
            )

    @contextmanager
    def read_transaction(
        self,
        *,
        scann_num_leaves: int | None = None,
        scann_pre_reordering: int | None = None,
        statement_timeout_ms: int | None = None,
        ai_function_acceleration: bool | None = None,
        preview_ai_functions: bool | None = None,
        guc_warnings: list[str] | None = None,
        rollback_on_exit: bool = False,
    ) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
        """Execute read-only SQL with strictly transaction-scoped SET LOCAL parameters."""
        conn, _ = self._acquire_connection_with_wake_retry()
        broken = False
        try:
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            with conn.transaction(force_rollback=rollback_on_exit):
                with conn.cursor(row_factory=dict_row) as cur:
                    self._configure_transaction_gucs(
                        cur,
                        read_only=True,
                        statement_timeout_ms=statement_timeout_ms,
                        scann_num_leaves=scann_num_leaves,
                        scann_pre_reordering=scann_pre_reordering,
                        ai_function_acceleration=ai_function_acceleration,
                        preview_ai_functions=preview_ai_functions,
                        guc_warnings=guc_warnings,
                    )
                    yield cur
        except (psycopg.OperationalError, psycopg.InterfaceError):
            broken = True
            raise
        finally:
            self._release_connection(conn, broken=broken)

    @contextmanager
    def write_transaction(
        self,
        *,
        statement_timeout_ms: int | None = None,
        ai_function_acceleration: bool | None = None,
        preview_ai_functions: bool | None = None,
        guc_warnings: list[str] | None = None,
        rollback_on_exit: bool = False,
    ) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
        """Execute read-write SQL (HOT live signals update, Catalog Studio insert, recall audit)."""
        conn, _ = self._acquire_connection_with_wake_retry()
        broken = False
        try:
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            with conn.transaction(force_rollback=rollback_on_exit):
                with conn.cursor(row_factory=dict_row) as cur:
                    self._configure_transaction_gucs(
                        cur,
                        read_only=False,
                        statement_timeout_ms=statement_timeout_ms,
                        scann_num_leaves=None,
                        scann_pre_reordering=None,
                        ai_function_acceleration=ai_function_acceleration,
                        preview_ai_functions=preview_ai_functions,
                        guc_warnings=guc_warnings,
                    )
                    yield cur
        except (psycopg.OperationalError, psycopg.InterfaceError):
            broken = True
            raise
        finally:
            self._release_connection(conn, broken=broken)

    def get_express_telemetry(self) -> dict[str, Any]:
        """Return zero-DB-hit AlloyDB Express pool & wake-up lifecycle telemetry."""
        pool_stats: dict[str, Any] = {}
        if self._pool is not None:
            try:
                pool_stats = dict(self._pool.get_stats())
            except Exception:
                pool_stats = {}
        return {
            "ip_type": self._settings.alloydb_ip_type,
            "database": self._settings.alloydb_db_name,
            "prepare_threshold": None,
            "pool_min_size": self._settings.alloydb_pool_min_size,
            "pool_max_size": self._settings.alloydb_pool_max_size,
            "pool_max_idle_s": self._settings.alloydb_pool_max_idle_s,
            "auto_pause_safe": self._settings.alloydb_pool_min_size == 0,
            "auto_pause_idle_minutes": 15,
            "last_wake_ms": self._last_wake_ms,
            "wake_count": self._wake_count,
            "last_wake_at": self._last_wake_at,
            "pool_stats": pool_stats,
        }

    def health_check(self) -> dict[str, Any]:
        """Deep live AlloyDB Express health check (SELECT 1 + product count + PG version)."""
        t0 = time.perf_counter()
        with self.read_transaction(statement_timeout_ms=15000) as cur:
            cur.execute("SELECT 1 AS ok, current_database() AS db, version() AS pg_version")
            meta = cur.fetchone()
            cur.execute("SELECT COUNT(*)::int AS total_skus FROM product_catalog")
            cnt = cur.fetchone()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "status": "OK",
            "latency_ms": latency_ms,
            "details": {
                "database": meta["db"] if meta else self._settings.alloydb_db_name,
                "product_count": int(cnt["total_skus"]) if cnt else 0,
                "pg_version": (meta["pg_version"] if meta else "")[:64],
                "auth_mode": f"IAM_AUTH + mTLS (AlloyDB Connector IPTypes.{self._settings.alloydb_ip_type})",
                "prepare_threshold": None,
                "last_wake_ms": self._last_wake_ms,
                "wake_count": self._wake_count,
            },
        }
