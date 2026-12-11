"""FastAPI application entry point for NovaCart AlloyDB Express Backend."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router
from app.cache.valkey import build_cache_store
from app.config import Settings, get_settings
from app.db.alloydb import AlloyDBPool
from app.services.ai_functions import AIFunctionsService
from app.services.diagnostics import DiagnosticsService
from app.services.embedding.adapters import build_embedding_provider
from app.services.iceberg_analytics import IcebergAnalyticsService
from app.services.intent_router import IntentRouter
from app.services.ranking import RankingCircuitBreaker
from app.services.search_engine import SearchEngine
from app.services.vision_cropper import VisionCropperService


class _CloudRunJsonFormatter(logging.Formatter):
    """Structured JSON formatter aligned with Google Cloud Logging severity fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def _configure_logging(level_name: str) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level_name.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_CloudRunJsonFormatter())
    root.handlers = [handler]


def load_intent_router_from_db(
    db: AlloyDBPool,
    intent_router: IntentRouter,
) -> dict[str, Any]:
    """Load unified English/USD router dictionary & 5-class policies from AlloyDB Express."""
    with db.read_transaction(statement_timeout_ms=15000) as cur:
        cur.execute(
            """
            SELECT
                namespace,
                pattern,
                canonical_value,
                canonical_label,
                match_mode,
                priority,
                source
            FROM v_intent_router_dictionary
            """
        )
        terms = [dict(row) for row in cur.fetchall()]

        cur.execute(
            """
            SELECT
                intent_code,
                w_kw,
                w_vec,
                rrf_k,
                gate_rerank,
                rerank_top_n,
                description,
                params_json
            FROM intent_router_policies
            """
        )
        policies = [dict(row) for row in cur.fetchall()]

    return intent_router.load_from_records(terms, policies, source="alloydb")


def _wire_services(app: FastAPI, settings: Settings) -> None:
    db = AlloyDBPool(settings)
    cache = build_cache_store(settings)
    embedder = build_embedding_provider(settings)
    intent_router = IntentRouter(settings=settings)
    vision_cropper = VisionCropperService(settings=settings, db=db)
    circuit_breaker = RankingCircuitBreaker(settings=settings, db=db)
    search_engine = SearchEngine(
        settings=settings,
        db=db,
        cache=cache,
        embedder=embedder,
        router=intent_router,
        vision_cropper=vision_cropper,
        circuit_breaker=circuit_breaker,
    )
    ai_functions = AIFunctionsService(
        settings=settings,
        db=db,
        cache=cache,
        embedder=embedder,
        router=intent_router,
    )
    iceberg_analytics = IcebergAnalyticsService(settings=settings, db=db, cache=cache)
    diagnostics = DiagnosticsService(
        settings=settings,
        db=db,
        cache=cache,
        embedder=embedder,
        router=intent_router,
    )

    app.state.settings = settings
    app.state.db = db
    app.state.cache = cache
    app.state.embedder = embedder
    app.state.intent_router = intent_router
    app.state.vision_cropper = vision_cropper
    app.state.circuit_breaker = circuit_breaker
    app.state.search_engine = search_engine
    app.state.ai_functions = ai_functions
    app.state.iceberg_analytics = iceberg_analytics
    app.state.diagnostics = diagnostics


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    _configure_logging(settings.log_level)
    logger = logging.getLogger("app.startup")

    if not hasattr(app.state, "db"):
        _wire_services(app, settings)

    db: AlloyDBPool = app.state.db
    cache = app.state.cache
    intent_router: IntentRouter = app.state.intent_router

    await asyncio.to_thread(cache.start)

    if not settings.skip_db_startup_load and settings.alloydb_instance_uri:
        try:
            await asyncio.to_thread(db.start)
            router_stats = await asyncio.to_thread(load_intent_router_from_db, db, intent_router)
            logger.info(
                "Loaded IntentRouter from AlloyDB Express: %s",
                json.dumps(router_stats),
            )
        except Exception as exc:
            # Do not crash-loop container on cold AlloyDB Express wake-up; routes retry lazily
            logger.warning(
                "Deferred IntentRouter startup load (will retry lazily on first search): %s", exc
            )
    else:
        logger.info("Skipping DB startup load (skip_db_startup_load=%s).", settings.skip_db_startup_load)

    logger.info(
        "novacart-backend ready (region=%s, ip_type=%s, cache=%s, ai_model=%s, ranker=%s).",
        settings.gcp_region,
        settings.alloydb_ip_type,
        cache.backend_name,
        settings.ai_functions_model_id,
        settings.ranker_model,
    )
    try:
        yield
    finally:
        logger.info("Shutting down NovaCart cache and AlloyDB Express pool cleanly...")
        await asyncio.to_thread(cache.close)
        await asyncio.to_thread(db.close)


def create_app(settings: Settings | None = None) -> FastAPI:
    eff_settings = settings or get_settings()
    app = FastAPI(
        title="NovaCart AlloyDB Express Private Search, AI Functions & Iceberg API",
        version="1.0.0",
        description=(
            "Private IAM-authenticated FastAPI microservice powering NovaCart on AlloyDB Express PG18: "
            "Hybrid ScaNN+BM25 Search, Dual-Track CIR, Smart-Batched In-SQL AI Functions, "
            "Zero-ETL Direct Iceberg Access, and Architect X-Ray Diagnostics."
        ),
        lifespan=lifespan,
    )
    _wire_services(app, eff_settings)

    origins = [o.strip() for o in eff_settings.cors_allow_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_timing_middleware(request: Request, call_next):
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        response.headers["X-Backend-Latency-Ms"] = str(elapsed_ms)
        return response

    app.include_router(api_router)
    return app


app = create_app()
