"""Environment-driven Pydantic Settings for NovaCart FastAPI Backend.

Strict Public-Only & Zero-Hardcoding Guarantees:
  - ZERO hardcoded GCP project IDs, GCS bucket names, IAM emails, or credentials.
  - ZERO hardcoded domain dictionaries or RRF weights (all loaded from AlloyDB).
  - Strictly aligned with `infra/terraform/cloud_run.tf` environment variables and
    AlloyDB Express PG18 scale-to-zero architecture (`CACHE_BACKEND=memory` default,
    `ALLOYDB_POOL_MIN_SIZE=0` for 15-minute auto-pause to $0/hr).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration strictly parameterized via environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # -------------------------------------------------------------------------
    # Core GCP Project, Region & Storage (Zero Hardcoded Values)
    # -------------------------------------------------------------------------
    gcp_project_id: str = Field(default="", alias="GCP_PROJECT_ID")
    gcp_region: str = Field(default="us-west1", alias="GCP_REGION")
    gcs_bucket_name: str = Field(default="", alias="GCS_BUCKET_NAME")
    iceberg_warehouse_uri: str = Field(default="", alias="ICEBERG_WAREHOUSE_URI")

    # -------------------------------------------------------------------------
    # AlloyDB Express PG18 (PSC or PUBLIC + IAM Auth + psycopg_pool min_size=0)
    # -------------------------------------------------------------------------
    alloydb_instance_uri: str = Field(default="", alias="ALLOYDB_INSTANCE_URI")
    alloydb_ip_type: Literal["PSC", "PUBLIC"] = Field(default="PSC", alias="ALLOYDB_IP_TYPE")
    alloydb_psc_dns: str = Field(default="", alias="ALLOYDB_PSC_DNS")
    alloydb_psc_ip: str = Field(default="", alias="ALLOYDB_PSC_IP")
    alloydb_public_dns: str = Field(default="", alias="ALLOYDB_PUBLIC_DNS")
    alloydb_db_user: str = Field(default="", alias="ALLOYDB_DB_USER")
    alloydb_db_name: str = Field(default="novacart_search", alias="ALLOYDB_DB_NAME")

    # Pool sizing tailored for AlloyDB Express 200 max_connections & 15m auto-pause
    # min_size=0 + max_idle=120s ensures connections drain to 0 when idle ($0/hr!)
    alloydb_pool_min_size: int = Field(default=0, ge=0, le=10, alias="ALLOYDB_POOL_MIN_SIZE")
    alloydb_pool_max_size: int = Field(default=16, ge=1, le=64, alias="ALLOYDB_POOL_MAX_SIZE")
    alloydb_pool_max_idle_s: float = Field(default=120.0, ge=10.0, alias="ALLOYDB_POOL_MAX_IDLE_S")
    alloydb_pool_max_lifetime_s: float = Field(
        default=1800.0, ge=300.0, alias="ALLOYDB_POOL_MAX_LIFETIME_S"
    )
    alloydb_pool_timeout_s: float = Field(default=30.0, ge=2.0, alias="ALLOYDB_POOL_TIMEOUT_S")

    # Express Auto-Resume Retry Budget (gracefully absorbs ~2-20s cold wake from pause)
    alloydb_wake_max_attempts: int = Field(default=6, ge=1, le=12, alias="ALLOYDB_WAKE_MAX_ATTEMPTS")
    alloydb_wake_initial_backoff_s: float = Field(
        default=0.75, ge=0.05, alias="ALLOYDB_WAKE_INITIAL_BACKOFF_S"
    )
    alloydb_wake_max_elapsed_s: float = Field(
        default=25.0, ge=1.0, alias="ALLOYDB_WAKE_MAX_ELAPSED_S"
    )

    # -------------------------------------------------------------------------
    # Zero-Cost Pluggable Cache (Default: in-memory TTL LRU = $0/hr idle)
    # -------------------------------------------------------------------------
    cache_backend: Literal["memory", "valkey"] = Field(default="memory", alias="CACHE_BACKEND")
    cache_memory_max_items: int = Field(default=2048, ge=64, alias="CACHE_MEMORY_MAX_ITEMS")
    cache_pool_ttl_seconds: int = Field(
        default=240,
        validation_alias=AliasChoices("CACHE_POOL_TTL_SECONDS", "VALKEY_POOL_TTL_SECONDS"),
    )
    cache_l1_ttl_seconds: int = Field(
        default=120,
        validation_alias=AliasChoices("CACHE_L1_TTL_SECONDS", "VALKEY_L1_TTL_SECONDS"),
    )
    cache_session_ttl_seconds: int = Field(
        default=900,
        validation_alias=AliasChoices("CACHE_SESSION_TTL_SECONDS", "VALKEY_SESSION_TTL_SECONDS"),
    )
    cache_review_pulse_ttl_seconds: int = Field(
        default=300, ge=10, alias="CACHE_REVIEW_PULSE_TTL_SECONDS"
    )
    cache_iceberg_ttl_seconds: int = Field(
        default=60, ge=5, alias="CACHE_ICEBERG_TTL_SECONDS"
    )

    # Optional Memorystore for Valkey adapter (only initialized when CACHE_BACKEND=valkey)
    valkey_host: str = Field(default="127.0.0.1", alias="VALKEY_HOST")
    valkey_port: int = Field(default=6379, alias="VALKEY_PORT")
    valkey_instance_name: str = Field(default="", alias="VALKEY_INSTANCE_NAME")
    valkey_auth_mode: str = Field(default="IAM_AUTH", alias="VALKEY_AUTH_MODE")
    valkey_tls_enabled: bool = Field(default=True, alias="VALKEY_TLS_ENABLED")
    valkey_ca_cert: str = Field(default="", alias="VALKEY_CA_CERT")

    # -------------------------------------------------------------------------
    # Vertex AI Unified Gemini Embedding 2 & In-SQL AI Functions Models
    # -------------------------------------------------------------------------
    embedding_profile: str = Field(default="unified_ge2", alias="EMBEDDING_PROFILE")
    embedding_model_id: str = Field(default="gemini-embedding-2", alias="EMBEDDING_MODEL_ID")
    embedding_location: str = Field(default="global", alias="EMBEDDING_LOCATION")
    embedding_dim: int = Field(default=768, alias="EMBEDDING_DIM")

    # Optional Model-Agnostic Profile B / C endpoints
    profile_b_endpoint_url: str = Field(default="", alias="PROFILE_B_ENDPOINT_URL")
    profile_c_endpoint_url: str = Field(default="", alias="PROFILE_C_ENDPOINT_URL")

    # AlloyDB In-SQL AI Functions & Reranker Configuration
    ai_functions_model_id: str = Field(
        default="gemini-2.5-flash", alias="AI_FUNCTIONS_MODEL_ID"
    )
    ai_functions_pass_model_id: bool = Field(
        default=False, alias="AI_FUNCTIONS_PASS_MODEL_ID"
    )
    ranker_model: str = Field(
        default="semantic-ranker-fast-005",
        validation_alias=AliasChoices("RANKER_MODEL", "RERANK_MODEL_ID"),
    )
    forecast_model_id: str = Field(default="timesfm_v2", alias="FORECAST_MODEL_ID")
    flash_lite_model_id: str = Field(
        default="gemini-2.5-flash-lite", alias="FLASH_LITE_MODEL_ID"
    )
    flash_lite_location: str = Field(default="global", alias="FLASH_LITE_LOCATION")

    # Reranker, AI Functions SQL Timeout & Circuit Breaker Guardrails
    rerank_top_k: int = Field(default=30, ge=5, le=100, alias="RERANK_TOP_K")
    rerank_circuit_budget_ms: int = Field(default=200, ge=50, le=1000, alias="RERANK_CIRCUIT_BUDGET_MS")
    rerank_live_timeout_ms: int = Field(default=2500, ge=200, le=30000, alias="RERANK_LIVE_TIMEOUT_MS")
    ai_functions_sql_timeout_ms: int = Field(
        default=90000, ge=5000, le=120000, alias="AI_FUNCTIONS_SQL_TIMEOUT_MS"
    )

    # ScaNN & Ranking Runtime Tuning Defaults (10k-SKU Express num_leaves=100)
    scann_num_leaves_to_search: int = Field(default=25, ge=1, le=100, alias="SCANN_NUM_LEAVES_TO_SEARCH")
    scann_pre_reordering_num_neighbors: int = Field(
        default=250, ge=20, le=1000, alias="SCANN_PRE_REORDERING_NUM_NEIGHBORS"
    )
    rrf_k: int = Field(default=60, ge=1, le=500, alias="RRF_K")
    default_alpha: float = Field(default=0.20, ge=0.0, le=0.30, alias="DEFAULT_ALPHA")
    tau_vec_min: float = Field(default=0.42, ge=0.0, le=1.0, alias="TAU_VEC_MIN")
    tau_rank_min: float = Field(default=0.15, ge=0.0, le=1.0, alias="TAU_RANK_MIN")
    centroid_softmax_temperature: float = Field(default=0.015, gt=0.0, alias="CENTROID_SOFTMAX_TEMP")
    relative_gap_drop: float = Field(default=0.12, ge=0.01, le=0.50, alias="RELATIVE_GAP_DROP")

    # Startup / Logging / CORS
    skip_db_startup_load: bool = Field(default=False, alias="SKIP_DB_STARTUP_LOAD")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    cors_allow_origins: str = Field(default="*", alias="CORS_ALLOW_ORIGINS")

    @model_validator(mode="after")
    def _normalize_fields(self) -> "Settings":
        self.alloydb_ip_type = self.alloydb_ip_type.upper()  # type: ignore[assignment]
        self.cache_backend = self.cache_backend.lower()  # type: ignore[assignment]
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
