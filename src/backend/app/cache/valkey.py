"""Optional Managed Memorystore for Valkey adapter (`CACHE_BACKEND=valkey`) + Factory.

Only instantiated when `CACHE_BACKEND=valkey` is explicitly configured for multi-instance
production deployments. Default `CACHE_BACKEND=memory` uses `InMemoryTTLCache` ($0/hr idle).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import ssl
import tempfile
import threading
import time
from typing import Any

import google.auth
import httpx
import redis
from google.auth.transport.requests import Request as GoogleAuthRequest

from app.cache.base import CacheStore
from app.cache.memory import InMemoryTTLCache
from app.config import Settings

logger = logging.getLogger(__name__)

CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class GoogleIAMCredentialProvider(redis.CredentialProvider):
    """Auto-refreshing Google OAuth2 IAM CredentialProvider for Memorystore for Valkey."""

    def __init__(self) -> None:
        self._creds, _ = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
        self._lock = threading.Lock()

    def _refresh_locked(self, force: bool = False) -> str:
        needs_refresh = force or not self._creds.valid or not self._creds.token
        if not needs_refresh and self._creds.expiry is not None:
            now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            exp = self._creds.expiry.replace(tzinfo=None)
            if (exp - now).total_seconds() < 300:
                needs_refresh = True
        if needs_refresh:
            self._creds.refresh(GoogleAuthRequest())
        if not self._creds.token:
            raise RuntimeError("Failed to obtain Google OAuth2 access token for Valkey IAM_AUTH.")
        return str(self._creds.token)

    def get_credentials(self) -> tuple[str, str]:
        with self._lock:
            token = self._refresh_locked(force=False)
            return ("default", token)

    def force_refresh(self) -> str:
        with self._lock:
            return self._refresh_locked(force=True)


class ValkeyCacheStore:
    """Optional multi-instance Memorystore for Valkey 8.0 adapter (IAM Auth + Managed CA TLS)."""

    SIGNALS_EPOCH_KEY = "novacart:signals_epoch"
    CHAOS_MODE_KEY = "novacart:demo:chaos_mode"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: redis.Redis | None = None
        self._cred_provider: GoogleIAMCredentialProvider | None = None
        self._ca_file_path: str | None = None

    @property
    def backend_name(self) -> str:
        return "valkey"

    def _resolve_ca_pem(self) -> str:
        raw_env = (self._settings.valkey_ca_cert or "").strip()
        if raw_env:
            ca_pem = raw_env.replace("\\n", "\n").strip()
            if "BEGIN CERTIFICATE" in ca_pem:
                return ca_pem + "\n"

        instance_name = (self._settings.valkey_instance_name or "").strip()
        if not instance_name:
            raise RuntimeError(
                "VALKEY_TLS_ENABLED=true requires either VALKEY_CA_CERT or VALKEY_INSTANCE_NAME."
            )
        assert self._cred_provider is not None
        token = self._cred_provider.force_refresh()
        url = f"https://memorystore.googleapis.com/v1/{instance_name}/certificateAuthority"
        resp = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=10.0)
        resp.raise_for_status()
        payload = resp.json()
        certs: list[str] = []
        for ca_entry in payload.get("managedServerCa", {}).get("caCerts", []):
            for pem in ca_entry.get("certificates", []):
                if pem and "BEGIN CERTIFICATE" in pem:
                    certs.append(pem.strip())
        if not certs:
            raise RuntimeError(f"Zero CA certificates returned for Valkey instance {instance_name}.")
        return "\n".join(certs) + "\n"

    def start(self) -> None:
        if self._client is not None:
            return

        use_iam = self._settings.valkey_auth_mode.upper() == "IAM_AUTH"
        self._cred_provider = GoogleIAMCredentialProvider() if use_iam else None

        kwargs: dict[str, Any] = {
            "host": self._settings.valkey_host,
            "port": self._settings.valkey_port,
            "decode_responses": True,
            "socket_timeout": 2.5,
            "socket_connect_timeout": 3.0,
            "health_check_interval": 30,
            "retry_on_timeout": True,
            "max_connections": 20,
        }
        if self._cred_provider is not None:
            kwargs["credential_provider"] = self._cred_provider

        if self._settings.valkey_tls_enabled:
            ca_pem = self._resolve_ca_pem()
            ssl_ctx = ssl.create_default_context(cadata=ca_pem)
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_REQUIRED

            fd, tmp_path = tempfile.mkstemp(prefix="novacart_valkey_ca_", suffix=".pem")
            try:
                os.chmod(tmp_path, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(ca_pem)
            except Exception:
                os.close(fd)
                raise
            self._ca_file_path = tmp_path
            kwargs["ssl"] = True
            kwargs["ssl_ca_certs"] = tmp_path
            kwargs["ssl_cert_reqs"] = "required"
            kwargs["ssl_check_hostname"] = False

        self._client = redis.Redis(**kwargs)

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            finally:
                self._client = None
        if self._ca_file_path and os.path.exists(self._ca_file_path):
            try:
                os.remove(self._ca_file_path)
            except OSError:
                pass
            self._ca_file_path = None

    def _ensure_client(self) -> redis.Redis:
        if self._client is None:
            self.start()
        assert self._client is not None
        return self._client

    def _exec(self, fn):
        client = self._ensure_client()
        try:
            return fn(client)
        except (redis.AuthenticationError, redis.ConnectionError) as exc:
            if self._cred_provider is not None:
                logger.warning("Valkey auth/connection refresh triggered: %s", exc)
                self._cred_provider.force_refresh()
                client.connection_pool.disconnect()
                return fn(client)
            raise

    def ping(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        pong = self._exec(lambda c: c.ping())
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "status": "OK" if pong else "ERROR",
            "latency_ms": latency_ms,
            "details": {
                "backend": "valkey",
                "host": f"{self._settings.valkey_host}:{self._settings.valkey_port}",
                "auth_mode": self._settings.valkey_auth_mode,
                "tls_enabled": self._settings.valkey_tls_enabled,
            },
        }

    def get_signals_epoch(self) -> int:
        val = self._exec(lambda c: c.get(self.SIGNALS_EPOCH_KEY))
        return int(val) if val is not None else 0

    def bump_signals_epoch(self) -> int:
        return int(self._exec(lambda c: c.incr(self.SIGNALS_EPOCH_KEY)))

    def get_chaos_mode(self) -> str:
        val = self._exec(lambda c: c.get(self.CHAOS_MODE_KEY))
        if val in ("normal", "429", "timeout_500ms"):
            return str(val)
        return "normal"

    def set_chaos_mode(self, mode: str) -> None:
        if mode not in ("normal", "429", "timeout_500ms"):
            raise ValueError(f"Unsupported chaos_mode: {mode!r}")
        self._exec(lambda c: c.set(self.CHAOS_MODE_KEY, mode, ex=3600))

    def store_pagination_pool(
        self,
        pool_key: str,
        product_ids: list[int],
        pool_meta: dict[str, Any],
        recovery_spec: dict[str, Any] | None = None,
        ttl_s: int | None = None,
    ) -> float:
        ttl = ttl_s if ttl_s is not None else self._settings.cache_pool_ttl_seconds
        list_key = f"novacart:pool:{pool_key}"
        meta_key = f"novacart:poolmeta:{pool_key}"
        spec_key = f"novacart:poolspec:{pool_key}"
        t0 = time.perf_counter()

        def _op(c: redis.Redis) -> None:
            pipe = c.pipeline(transaction=True)
            pipe.delete(list_key)
            if product_ids:
                pipe.rpush(list_key, *[str(pid) for pid in product_ids])
                pipe.expire(list_key, ttl)
            pipe.set(meta_key, json.dumps(pool_meta), ex=ttl)
            if recovery_spec is not None:
                pipe.set(spec_key, json.dumps(recovery_spec), ex=max(1800, ttl * 4))
            pipe.execute()

        self._exec(_op)
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def read_pagination_slice(
        self, pool_key: str, start: int, end: int
    ) -> tuple[list[int], dict[str, Any] | None, float]:
        list_key = f"novacart:pool:{pool_key}"
        meta_key = f"novacart:poolmeta:{pool_key}"
        t0 = time.perf_counter()

        def _op(c: redis.Redis):
            pipe = c.pipeline(transaction=False)
            pipe.lrange(list_key, start, end)
            pipe.get(meta_key)
            pipe.ttl(list_key)
            return pipe.execute()

        raw_ids, raw_meta, remaining_ttl = self._exec(_op)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not raw_meta:
            return [], None, elapsed_ms
        meta = json.loads(raw_meta)
        meta["remaining_ttl_s"] = max(0, int(remaining_ttl or 0))
        return [int(x) for x in raw_ids], meta, elapsed_ms

    def get_recovery_spec(self, pool_key: str) -> dict[str, Any] | None:
        raw = self._exec(lambda c: c.get(f"novacart:poolspec:{pool_key}"))
        return json.loads(raw) if raw else None

    def get_l1_cache(self, cache_key: str) -> tuple[dict[str, Any] | None, float]:
        t0 = time.perf_counter()
        raw = self._exec(lambda c: c.get(f"novacart:l1:{cache_key}"))
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return (json.loads(raw) if raw else None), elapsed_ms

    def set_l1_cache(
        self, cache_key: str, payload: dict[str, Any], ttl_s: int | None = None
    ) -> float:
        ttl = ttl_s if ttl_s is not None else self._settings.cache_l1_ttl_seconds
        t0 = time.perf_counter()
        self._exec(lambda c: c.set(f"novacart:l1:{cache_key}", json.dumps(payload), ex=ttl))
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def store_query_session(self, session_id: str, payload: dict[str, Any]) -> None:
        ttl = self._settings.cache_session_ttl_seconds
        self._exec(lambda c: c.set(f"novacart:session:{session_id}", json.dumps(payload), ex=ttl))

    def get_query_session(self, session_id: str) -> dict[str, Any] | None:
        raw = self._exec(lambda c: c.get(f"novacart:session:{session_id}"))
        return json.loads(raw) if raw else None


def build_cache_store(settings: Settings) -> CacheStore:
    """Instantiate configured zero-cost memory cache (default) or optional Valkey adapter."""
    if settings.cache_backend == "valkey":
        return ValkeyCacheStore(settings)
    return InMemoryTTLCache(settings)
