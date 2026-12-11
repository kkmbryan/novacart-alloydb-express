"""Planner-Safe AlloyDB Express Hybrid Search, Pagination, Dual-Track CIR & Ultimate Combo Engine.

Strict SQL Planner & Security Guardrails:
  1. 100% parameterized SQL (zero string-interpolated user input; strict column allowlists).
  2. ZERO `WITH ... AS MATERIALIZED (...)` parameter CTEs (ScaNN Planner Trap 1).
  3. ZERO `ROW_NUMBER()` / `WindowAgg` inside ScaNN or BM25 Top-K subqueries (Trap 2).
  4. Single-table co-located B-tree predicates on `product_vectors` (`l1_category_id`,
     `l2_category_id`, `brand_id`, `color_group`, `is_active = TRUE`) so AlloyDB activates
     `Bitmap assisted vector Scan` (ScaNN Inline Filtering, Trap 3).
  5. English lexical dual-track:
       - GA Track: `websearch_to_tsquery('english', %s::text)` + `LIKE %s::text` / `word_similarity(...)` (`pg_trgm`)
       - PG18 BM25 Track: `search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25')`
  6. All session tuning strictly via transaction-scoped `SET LOCAL` (pooling safe).
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from google.cloud import storage

from app.cache.base import CacheStore
from app.config import Settings
from app.db.alloydb import AlloyDBPool
from app.models.schemas import (
    AiFilterTelemetry,
    CentroidCandidate,
    CentroidRoutingTelemetry,
    ColorPriceAccuracy,
    ComboPillarTelemetry,
    ComboProductItem,
    ComboSearchRequest,
    ComboSearchResponse,
    CutoffTelemetry,
    ImageCirSearchResponse,
    LatencyWaterfall,
    PaginationMeta,
    ProductSearchItem,
    RewriteNotice,
    ScoreBreakdown,
    TextSearchRequest,
    TextSearchResponse,
    TrackBExtraction,
    VisionCropTelemetry,
    XRayTelemetry,
)
from app.services.embedding.base import EmbeddingProvider
from app.services.intent_router import IntentRouter
from app.services.ranking import RankingCircuitBreaker, apply_two_tier_business_fusion
from app.services.text_normalizer import (
    escape_like_pattern,
    normalize_search_query,
    parse_usd_budget,
)
from app.services.vision_cropper import VisionCropperService, apply_relative_gap_cutoff

logger = logging.getLogger(__name__)

_SAFE_PRESET_KEY_RE = re.compile(r"^[a-zA-Z0-9_\-]+\.jpg$")

ALLOWED_VECTOR_COLUMNS: tuple[str, ...] = (
    "multimodal_embedding",
    "image_embedding",
)


def vector_to_pg_literal(vec: list[float]) -> str:
    """Format validated finite float list as a PostgreSQL pgvector literal."""
    return "[" + ",".join(f"{float(x):.7f}" for x in vec) + "]"


def gcs_uri_to_image_key(gcs_uri: str) -> str:
    """Extract bucket-relative object key from gs://<bucket>/<key>."""
    if gcs_uri.startswith("gs://"):
        parts = gcs_uri[5:].split("/", 1)
        if len(parts) == 2:
            return parts[1]
    return gcs_uri.lstrip("/")


# ---------------------------------------------------------------------------
# Planner-Safe Dynamic SQL Builders (100% Parameterized, Unit-Tested)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BuiltSQL:
    sql: str
    params: list[Any]
    variant: str


def _append_static_filters(
    alias: str,
    *,
    l1_category_id: int | None = None,
    l2_category_id: int | None = None,
    brand_id: int | None = None,
    colors: list[str] | None = None,
) -> tuple[str, list[Any]]:
    if alias not in ("pv", "pc"):
        raise ValueError(f"Invalid SQL table alias: {alias!r}")
    clauses: list[str] = []
    params: list[Any] = []
    if l1_category_id is not None:
        clauses.append(f"AND {alias}.l1_category_id = %s::smallint")
        params.append(int(l1_category_id))
    if l2_category_id is not None:
        clauses.append(f"AND {alias}.l2_category_id = %s::int")
        params.append(int(l2_category_id))
    if brand_id is not None:
        clauses.append(f"AND {alias}.brand_id = %s::int")
        params.append(int(brand_id))
    clean_colors = [c.strip().lower() for c in (colors or []) if c and c.strip()]
    if len(clean_colors) == 1:
        clauses.append(f"AND {alias}.color_group = %s::text")
        params.append(clean_colors[0])
    elif len(clean_colors) > 1:
        clauses.append(f"AND {alias}.color_group = ANY(%s::text[])")
        params.append(clean_colors)
    return ("\n        ".join(clauses)), params


def _append_live_filters(
    *,
    min_price_usd: float | None = None,
    max_price_usd: float | None = None,
    in_stock_only: bool = False,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if min_price_usd is not None:
        clauses.append("AND pls.price_usd >= %s::numeric(10,2)")
        params.append(round(float(min_price_usd), 2))
    if max_price_usd is not None:
        clauses.append("AND pls.price_usd <= %s::numeric(10,2)")
        params.append(round(float(max_price_usd), 2))
    if in_stock_only:
        clauses.append("AND pls.stock_qty > 0")
    return ("\n    ".join(clauses)), params


def build_hybrid_search_sql(
    *,
    lexical_mode: str,
    vec_literal: str,
    query_tsv: str,
    query_trgm: str,
    w_kw: float,
    w_vec: float,
    vector_column: str = "multimodal_embedding",
    rrf_k: int = 60,
    pool_limit: int = 300,
    l1_category_id: int | None = None,
    l2_category_id: int | None = None,
    brand_id: int | None = None,
    colors: list[str] | None = None,
    min_price_usd: float | None = None,
    max_price_usd: float | None = None,
    in_stock_only: bool = False,
) -> BuiltSQL:
    """Build planner-safe GA (English tsvector + pg_trgm) or PG18 BM25 Hybrid SQL."""
    if vector_column not in ALLOWED_VECTOR_COLUMNS:
        raise ValueError(f"Unsupported vector_column: {vector_column}")

    vec_filter_sql, vec_filter_params = _append_static_filters(
        "pv",
        l1_category_id=l1_category_id,
        l2_category_id=l2_category_id,
        brand_id=brand_id,
        colors=colors,
    )
    lex_filter_sql, lex_filter_params = _append_static_filters(
        "pc",
        l1_category_id=l1_category_id,
        l2_category_id=l2_category_id,
        brand_id=brand_id,
        colors=colors,
    )
    live_filter_sql, live_filter_params = _append_live_filters(
        min_price_usd=min_price_usd,
        max_price_usd=max_price_usd,
        in_stock_only=in_stock_only,
    )

    hydration_select = f"""
SELECT
    f.product_id,
    pc.sku_code,
    pc.title,
    pc.description,
    pc.specs_short,
    pc.image_gcs_uri,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pc.l2_category_id,
    pc.brand_id,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.color_group,
    pc.fulfillment_badge,
    pls.price_usd,
    pls.original_price_usd,
    pls.promo_badge,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.sales_norm,
    pls.rating_avg,
    pls.rating_count,
    pls.rating_norm,
    pls.cvr_norm,
    pls.biz_score,
    pls.flash_sale_flag,
    f.vec_sim,
    f.vec_rank,
    f.lex_score,
    f.lex_rank,
    f.lex_hit,
    f.rrf_score
FROM fused AS f
JOIN product_catalog AS pc
    ON pc.product_id = f.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
LEFT JOIN category_centroids AS l1c
    ON l1c.category_id = pc.l1_category_id
   AND l1c.category_level = 1
JOIN product_live_signals AS pls
    ON pls.product_id = f.product_id
JOIN product_vectors AS pv_chk
    ON pv_chk.product_id = f.product_id
   AND pv_chk.is_active = TRUE
WHERE TRUE
    {live_filter_sql}
ORDER BY f.rrf_score DESC, f.product_id ASC
LIMIT %s::int
"""

    if lexical_mode == "bm25":
        sql = f"""
WITH
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.{vector_column} <=> %s::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        {vec_filter_sql}
    ORDER BY pv.{vector_column} <=> %s::vector(768) ASC
    LIMIT 150
),
vec_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vec_topk
),
bm25_topk AS (
    SELECT
        pc.product_id,
        (pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25'))::real AS bm25_raw
    FROM product_catalog AS pc
    WHERE TRUE
        {lex_filter_sql}
    ORDER BY pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25') ASC
    LIMIT 150
),
lex_ranked AS (
    SELECT
        product_id,
        (-bm25_raw)::real AS lex_score,
        ROW_NUMBER() OVER (ORDER BY bm25_raw ASC, product_id ASC)::int AS lex_rank
    FROM bm25_topk
    WHERE bm25_raw < 0.0
),
fused AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        v.vec_rank,
        l.lex_score,
        l.lex_rank,
        (l.product_id IS NOT NULL) AS lex_hit,
        (
            COALESCE(%s::real / (%s::int + l.lex_rank), 0.0)
          + COALESCE(%s::real / (%s::int + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
)
{hydration_select}
"""
        params: list[Any] = [
            vec_literal,
            *vec_filter_params,
            vec_literal,
            query_tsv,
            *lex_filter_params,
            query_tsv,
            float(w_kw),
            int(rrf_k),
            float(w_vec),
            int(rrf_k),
            *live_filter_params,
            int(pool_limit),
        ]
        return BuiltSQL(sql=sql.strip(), params=params, variant=f"hybrid_bm25_{vector_column}")

    # GA Production Track: alloydb_scann + PostgreSQL English tsvector GIN + built-in pg_trgm GIN
    like_pattern = f"%{escape_like_pattern(query_trgm)}%"
    sql = f"""
WITH
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.{vector_column} <=> %s::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        {vec_filter_sql}
    ORDER BY pv.{vector_column} <=> %s::vector(768) ASC
    LIMIT 150
),
vec_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vec_topk
),
lex_topk AS (
    SELECT
        pc.product_id,
        (
            CASE
                WHEN lower(pc.sku_code) = %s::text OR pc.product_id::text = %s::text THEN 10.0
                ELSE 0.0
            END
          + ts_rank_cd(pc.search_tsv, websearch_to_tsquery('english', %s::text))
          + word_similarity(%s::text, pc.search_text_nfkc)
        )::real AS lex_score
    FROM product_catalog AS pc
    WHERE (
        pc.search_tsv @@ websearch_to_tsquery('english', %s::text)
        OR pc.search_text_nfkc LIKE %s::text
    )
        {lex_filter_sql}
    ORDER BY lex_score DESC, pc.product_id ASC
    LIMIT 150
),
lex_ranked AS (
    SELECT
        product_id,
        lex_score,
        ROW_NUMBER() OVER (ORDER BY lex_score DESC, product_id ASC)::int AS lex_rank
    FROM lex_topk
),
fused AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        v.vec_rank,
        l.lex_score,
        l.lex_rank,
        (l.product_id IS NOT NULL) AS lex_hit,
        (
            COALESCE(%s::real / (%s::int + l.lex_rank), 0.0)
          + COALESCE(%s::real / (%s::int + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
)
{hydration_select}
"""
    params = [
        vec_literal,
        *vec_filter_params,
        vec_literal,
        query_trgm,
        query_trgm,
        query_tsv,
        query_trgm,
        query_tsv,
        like_pattern,
        *lex_filter_params,
        float(w_kw),
        int(rrf_k),
        float(w_vec),
        int(rrf_k),
        *live_filter_params,
        int(pool_limit),
    ]
    return BuiltSQL(sql=sql.strip(), params=params, variant=f"hybrid_ga_tsvector_trgm_{vector_column}")


def build_capped_count_sql(
    *,
    lexical_mode: str,
    query_tsv: str,
    query_trgm: str,
    l1_category_id: int | None = None,
    l2_category_id: int | None = None,
    brand_id: int | None = None,
    colors: list[str] | None = None,
    min_price_usd: float | None = None,
    max_price_usd: float | None = None,
    in_stock_only: bool = False,
) -> BuiltSQL:
    """Build < 15 ms LIMIT 1001 Capped Lexical Count SQL (NEVER COUNT(*) over vectors)."""
    lex_filter_sql, lex_filter_params = _append_static_filters(
        "pc",
        l1_category_id=l1_category_id,
        l2_category_id=l2_category_id,
        brand_id=brand_id,
        colors=colors,
    )
    live_filter_sql, live_filter_params = _append_live_filters(
        min_price_usd=min_price_usd,
        max_price_usd=max_price_usd,
        in_stock_only=in_stock_only,
    )
    live_join = (
        "JOIN product_live_signals AS pls ON pls.product_id = pc.product_id"
        if live_filter_sql
        else ""
    )

    if lexical_mode == "bm25":
        bm25_live_join = (
            "JOIN product_live_signals AS pls ON pls.product_id = bh.product_id"
            if live_filter_sql
            else ""
        )
        # Use single-table ORDER BY <@> ASC LIMIT 1001 so PostgreSQL uses idx_pc_bm25
        # (< 10 ms index scan) instead of evaluating <@> via a full sequential scan.
        sql = f"""
WITH bm25_hits AS (
    SELECT
        pc.product_id,
        (pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25'))::real AS bm25_raw
    FROM product_catalog AS pc
    WHERE TRUE
        {lex_filter_sql}
    ORDER BY pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25') ASC
    LIMIT 1001
)
SELECT
    COUNT(*)::int AS capped_count,
    (COUNT(*) > 1000) AS is_capped
FROM bm25_hits AS bh
{bm25_live_join}
WHERE bh.bm25_raw < 0.0
    {live_filter_sql}
"""
        return BuiltSQL(
            sql=sql.strip(),
            params=[query_tsv, *lex_filter_params, query_tsv, *live_filter_params],
            variant="capped_count_bm25",
        )

    like_pattern = f"%{escape_like_pattern(query_trgm)}%"
    sql = f"""
SELECT
    COUNT(*)::int AS capped_count,
    (COUNT(*) > 1000) AS is_capped
FROM (
    SELECT 1
    FROM product_catalog AS pc
    {live_join}
    WHERE (
        pc.search_tsv @@ websearch_to_tsquery('english', %s::text)
        OR pc.search_text_nfkc LIKE %s::text
    )
        {lex_filter_sql}
        {live_filter_sql}
    LIMIT 1001
) AS capped_sub
"""
    return BuiltSQL(
        sql=sql.strip(),
        params=[query_tsv, like_pattern, *lex_filter_params, *live_filter_params],
        variant="capped_count_ga",
    )


def build_visual_cir_sql(
    *,
    vector_column: str,
    vec_literal: str,
    l1_category_id: int | None = None,
    color_group: str | None = None,
    min_price_usd: float | None = None,
    max_price_usd: float | None = None,
    in_stock_only: bool = False,
    limit: int = 80,
) -> BuiltSQL:
    """Build planner-safe Single-Table ScaNN Inline-Filtered Visual / CIR SQL (USD)."""
    if vector_column not in ("image_embedding", "multimodal_embedding"):
        raise ValueError(f"Unsupported vector_column: {vector_column}")

    vec_filter_sql, vec_filter_params = _append_static_filters(
        "pv",
        l1_category_id=l1_category_id,
        colors=[color_group] if color_group else None,
    )
    live_filter_sql, live_filter_params = _append_live_filters(
        min_price_usd=min_price_usd,
        max_price_usd=max_price_usd,
        in_stock_only=in_stock_only,
    )

    sql = f"""
WITH
vis_topk AS (
    SELECT
        pv.product_id,
        (pv.{vector_column} <=> %s::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        {vec_filter_sql}
    ORDER BY pv.{vector_column} <=> %s::vector(768) ASC
    LIMIT 150
),
vis_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vis_topk
)
SELECT
    r.product_id,
    pc.sku_code,
    pc.title,
    pc.description,
    pc.specs_short,
    pc.image_gcs_uri,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pc.l2_category_id,
    pc.brand_id,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.color_group,
    pc.fulfillment_badge,
    pls.price_usd,
    pls.original_price_usd,
    pls.promo_badge,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.sales_norm,
    pls.rating_avg,
    pls.rating_count,
    pls.rating_norm,
    pls.cvr_norm,
    pls.biz_score,
    pls.flash_sale_flag,
    r.vec_sim,
    r.vec_rank
FROM vis_ranked AS r
JOIN product_catalog AS pc
    ON pc.product_id = r.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
LEFT JOIN category_centroids AS l1c
    ON l1c.category_id = pc.l1_category_id
   AND l1c.category_level = 1
JOIN product_live_signals AS pls
    ON pls.product_id = r.product_id
WHERE TRUE
    {live_filter_sql}
ORDER BY r.vec_sim DESC, r.product_id ASC
LIMIT %s::int
"""
    params = [
        vec_literal,
        *vec_filter_params,
        vec_literal,
        *live_filter_params,
        int(limit),
    ]
    variant = (
        f"scann_{vector_column}_inline"
        if (l1_category_id or color_group)
        else f"scann_{vector_column}_unfiltered"
    )
    return BuiltSQL(sql=sql.strip(), params=params, variant=variant)


def build_ai_if_batch_sql() -> str:
    """Parameterized Smart-Batched ai.if() SQL matching db/queries/ai_semantic_filter_if.sql Query 2."""
    return """
WITH candidate_rows AS (
    SELECT
        u.ord::int AS input_pos,
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pc.description,
        pls.price_usd
    FROM UNNEST(%s::bigint[]) WITH ORDINALITY AS u(product_id, ord)
    JOIN product_catalog AS pc
        ON pc.product_id = u.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = u.product_id
)
SELECT
    cr.product_id,
    cr.sku_code,
    cr.title,
    cr.price_usd,
    cr.input_pos,
    ai.if(
        prompt => format(
            'Determine whether this product satisfies the shopper requirement. Requirement: %%s | Product: %%s | Brand: %%s | Price: $%%s | Specs: %%s | Description: %%s',
            %s::text,
            cr.title,
            cr.brand_name,
            cr.price_usd,
            LEFT(cr.specs_short, 240),
            LEFT(cr.description, 320)
        )
    ) AS ai_if_passed
FROM candidate_rows AS cr
ORDER BY cr.input_pos ASC
""".strip()


def build_combo_search_sql(
    *,
    vec_literal: str,
    query_text: str,
    query_tsv: str,
    query_trgm: str,
    ai_filter_prompt: str,
    w_kw: float,
    w_vec: float,
    max_price_usd: float,
    top_k: int,
    ranker_model: str,
    lexical_mode: str = "bm25",
    l1_category_id: int | None = None,
    min_price_usd: float | None = None,
    candidate_pool_size: int = 25,
) -> BuiltSQL:
    """Build single-statement Ultimate Best Combo SQL matching db/queries/ultimate_combo_query.sql."""
    vec_filter_sql, vec_filter_params = _append_static_filters(
        "pv", l1_category_id=l1_category_id
    )
    lex_filter_sql, lex_filter_params = _append_static_filters(
        "pc", l1_category_id=l1_category_id
    )
    min_price_clause = "AND pls.price_usd >= %s::numeric(10,2)" if min_price_usd is not None else ""
    min_price_params = [round(float(min_price_usd), 2)] if min_price_usd is not None else []

    if lexical_mode == "bm25":
        lex_cte = f"""
bm25_topk AS (
    SELECT
        pc.product_id,
        (pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25'))::real AS bm25_raw
    FROM product_catalog AS pc
    WHERE TRUE
        {lex_filter_sql}
    ORDER BY pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25') ASC
    LIMIT 120
),
lex_ranked AS (
    SELECT
        product_id,
        (-bm25_raw)::real AS bm25_score,
        ROW_NUMBER() OVER (ORDER BY bm25_raw ASC, product_id ASC)::int AS lex_rank
    FROM bm25_topk
    WHERE bm25_raw < 0.0
)"""
        lex_params: list[Any] = [query_tsv, *lex_filter_params, query_tsv]
    else:
        like_pattern = f"%{escape_like_pattern(query_trgm)}%"
        lex_cte = f"""
lex_topk AS (
    SELECT
        pc.product_id,
        (
            ts_rank_cd(pc.search_tsv, websearch_to_tsquery('english', %s::text))
          + word_similarity(%s::text, pc.search_text_nfkc)
        )::real AS lex_score
    FROM product_catalog AS pc
    WHERE (
        pc.search_tsv @@ websearch_to_tsquery('english', %s::text)
        OR pc.search_text_nfkc LIKE %s::text
    )
        {lex_filter_sql}
    ORDER BY lex_score DESC, pc.product_id ASC
    LIMIT 120
),
lex_ranked AS (
    SELECT
        product_id,
        lex_score AS bm25_score,
        ROW_NUMBER() OVER (ORDER BY lex_score DESC, product_id ASC)::int AS lex_rank
    FROM lex_topk
)"""
        lex_params = [query_tsv, query_trgm, query_tsv, like_pattern, *lex_filter_params]

    sql = f"""
WITH
vec_topk AS (
    SELECT
        pv.product_id,
        (pv.multimodal_embedding <=> %s::vector(768))::real AS vec_dist
    FROM product_vectors AS pv
    WHERE pv.is_active = TRUE
        {vec_filter_sql}
    ORDER BY pv.multimodal_embedding <=> %s::vector(768) ASC
    LIMIT 120
),
vec_ranked AS (
    SELECT
        product_id,
        (1.0 - vec_dist)::real AS vec_sim,
        ROW_NUMBER() OVER (ORDER BY vec_dist ASC, product_id ASC)::int AS vec_rank
    FROM vec_topk
),
{lex_cte},
rrf_candidates AS (
    SELECT
        COALESCE(v.product_id, l.product_id) AS product_id,
        v.vec_sim,
        l.bm25_score,
        (
            COALESCE(%s::real / (60 + l.lex_rank), 0.0)
          + COALESCE(%s::real / (60 + v.vec_rank), 0.0)
        )::real AS rrf_score
    FROM vec_ranked AS v
    FULL OUTER JOIN lex_ranked AS l
        ON v.product_id = l.product_id
),
live_candidates AS (
    SELECT
        r.product_id,
        pc.sku_code,
        pc.title,
        pc.specs_short,
        pc.description,
        pc.image_gcs_uri,
        pc.l1_category_id,
        COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
        pc.color_group,
        pc.fulfillment_badge,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pls.price_usd,
        pls.original_price_usd,
        pls.stock_qty,
        pls.stock_status,
        pls.rating_avg,
        pls.rating_count,
        pls.promo_badge,
        pls.flash_sale_flag,
        r.vec_sim,
        r.bm25_score,
        r.rrf_score
    FROM rrf_candidates AS r
    JOIN product_catalog AS pc
        ON pc.product_id = r.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    LEFT JOIN category_centroids AS l1c
        ON l1c.category_id = pc.l1_category_id
       AND l1c.category_level = 1
    JOIN product_live_signals AS pls
        ON pls.product_id = r.product_id
    WHERE pls.stock_qty > 0
      AND pls.price_usd <= %s::numeric(10,2)
      {min_price_clause}
    ORDER BY r.rrf_score DESC, r.product_id ASC
    LIMIT %s::int
),
iceberg_velocity AS (
    SELECT
        oh.product_id,
        SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty ELSE 0 END)::bigint AS iceberg_units_30d,
        ROUND(
            SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty * oh.unit_price_usd ELSE 0 END)::numeric,
            2
        ) AS iceberg_revenue_30d_usd,
        ROUND(
            (
                SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric
                / NULLIF(SUM(oh.qty)::numeric, 0)
            ) * 100.0,
            2
        ) AS iceberg_return_rate_12m_pct
    FROM iceberg_order_history AS oh
    WHERE oh.product_id IN (SELECT product_id FROM live_candidates)
      AND oh.order_date >= (CURRENT_DATE - 365)
    GROUP BY oh.product_id
),
ai_filtered AS (
    SELECT
        lc.*,
        COALESCE(iv.iceberg_units_30d, 0)              AS iceberg_units_30d,
        COALESCE(iv.iceberg_revenue_30d_usd, 0.00)     AS iceberg_revenue_30d_usd,
        COALESCE(iv.iceberg_return_rate_12m_pct, 0.00) AS iceberg_return_rate_12m_pct,
        ROW_NUMBER() OVER (ORDER BY lc.rrf_score DESC, lc.product_id ASC)::int AS ref_idx,
        TRIM(CONCAT_WS(' | ', lc.title, lc.brand_name, LEFT(NULLIF(lc.specs_short, ''), 220))) AS rank_doc_text
    FROM live_candidates AS lc
    LEFT JOIN iceberg_velocity AS iv
        ON iv.product_id = lc.product_id
    WHERE ai.if(
        prompt => format(
            'Evaluate whether this product satisfies the shopper criteria. Criteria: %%s | Product: %%s | Brand: %%s | Price: $%%s | Specs: %%s | Description: %%s | 12m Return Rate: %%s%%%%',
            %s::text,
            lc.title,
            lc.brand_name,
            lc.price_usd,
            LEFT(lc.specs_short, 220),
            LEFT(lc.description, 260),
            COALESCE(iv.iceberg_return_rate_12m_pct, 0.00)
        )
    )
),
reranked AS (
    SELECT
        r.index::int  AS ref_idx,
        r.score::real AS ai_rank_score
    FROM (
        SELECT ARRAY_AGG(af.rank_doc_text ORDER BY af.ref_idx) AS docs
        FROM ai_filtered AS af
    ) AS batch
    CROSS JOIN LATERAL ai.rank(
        model_id      => %s::text,
        search_string => %s::text,
        documents     => batch.docs,
        top_n         => %s::int
    ) AS r
    WHERE batch.docs IS NOT NULL
      AND cardinality(batch.docs) > 0
),
top_winners AS (
    SELECT
        af.*,
        rk.ai_rank_score
    FROM ai_filtered AS af
    JOIN reranked AS rk
        ON rk.ref_idx = af.ref_idx
    ORDER BY rk.ai_rank_score DESC, af.iceberg_units_30d DESC, af.product_id ASC
    LIMIT %s::int
),
winner_reviews_bounded AS (
    SELECT
        r.product_id,
        r.rating,
        TRIM(CONCAT_WS(': ', NULLIF(r.review_title, ''), r.review_text)) AS review_body,
        ROW_NUMBER() OVER (PARTITION BY r.product_id ORDER BY r.review_date DESC, r.review_id DESC) AS rn
    FROM iceberg_customer_reviews AS r
    WHERE r.product_id IN (SELECT product_id FROM top_winners)
      AND r.verified_purchase = TRUE
),
review_consensus AS (
    SELECT
        wrb.product_id,
        COUNT(*)::int                      AS verified_review_sample_count,
        ROUND(AVG(wrb.rating)::numeric, 2) AS verified_review_avg_rating,
        ai.agg_summarize(wrb.review_body)  AS ai_review_consensus
    FROM winner_reviews_bounded AS wrb
    WHERE wrb.rn <= 15
    GROUP BY wrb.product_id
)
SELECT
    tw.product_id,
    tw.sku_code,
    tw.title,
    tw.brand_name,
    tw.specs_short,
    tw.image_gcs_uri,
    tw.l1_category_id,
    tw.l1_category_name,
    tw.color_group,
    tw.fulfillment_badge,
    tw.price_usd,
    tw.original_price_usd,
    tw.stock_qty,
    tw.stock_status,
    tw.promo_badge,
    tw.flash_sale_flag,
    tw.vec_sim,
    tw.bm25_score,
    tw.rrf_score,
    TRUE AS ai_if_passed,
    tw.ai_rank_score,
    tw.iceberg_units_30d,
    tw.iceberg_revenue_30d_usd,
    tw.iceberg_return_rate_12m_pct,
    COALESCE(rc.verified_review_sample_count, 0) AS verified_review_sample_count,
    COALESCE(rc.verified_review_avg_rating, ROUND(tw.rating_avg::numeric, 2)) AS verified_review_avg_rating,
    rc.ai_review_consensus
FROM top_winners AS tw
LEFT JOIN review_consensus AS rc
    ON rc.product_id = tw.product_id
ORDER BY tw.ai_rank_score DESC, tw.iceberg_units_30d DESC, tw.product_id ASC
""".strip()

    params: list[Any] = [
        vec_literal,
        *vec_filter_params,
        vec_literal,
        *lex_params,
        float(w_kw),
        float(w_vec),
        round(float(max_price_usd), 2),
        *min_price_params,
        int(candidate_pool_size),
        ai_filter_prompt,
        ranker_model,
        query_text,
        int(top_k),
        int(top_k),
    ]
    return BuiltSQL(sql=sql, params=params, variant=f"ultimate_combo_{lexical_mode}")


PK_HYDRATION_SQL = """
SELECT
    u.page_pos::int AS page_pos,
    pc.product_id,
    pc.sku_code,
    pc.title,
    pc.description,
    pc.specs_short,
    pc.image_gcs_uri,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pc.l2_category_id,
    pc.brand_id,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.color_group,
    pc.fulfillment_badge,
    pls.price_usd,
    pls.original_price_usd,
    pls.promo_badge,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.sales_norm,
    pls.rating_avg,
    pls.rating_count,
    pls.rating_norm,
    pls.cvr_norm,
    pls.biz_score,
    pls.flash_sale_flag
FROM UNNEST(%s::bigint[]) WITH ORDINALITY AS u(product_id, page_pos)
JOIN product_catalog AS pc
    ON pc.product_id = u.product_id
LEFT JOIN brand_dictionary AS bd
    ON bd.brand_id = pc.brand_id
LEFT JOIN category_centroids AS l1c
    ON l1c.category_id = pc.l1_category_id
   AND l1c.category_level = 1
JOIN product_live_signals AS pls
    ON pls.product_id = u.product_id
ORDER BY u.page_pos ASC
"""


def build_high_sales_probe_sql(vector_column: str = "multimodal_embedding") -> str:
    """Build Gate-OFF Naive Additive comparison probe SQL matching active vector space."""
    if vector_column not in ALLOWED_VECTOR_COLUMNS:
        raise ValueError(f"Unsupported vector_column: {vector_column}")
    return f"""
SELECT
    pc.product_id,
    pc.sku_code,
    pc.title,
    pc.description,
    pc.specs_short,
    pc.image_gcs_uri,
    pc.l1_category_id,
    COALESCE(l1c.category_name, 'Category ' || pc.l1_category_id::text) AS l1_category_name,
    pc.l2_category_id,
    pc.brand_id,
    COALESCE(bd.brand_name, 'Generic') AS brand_name,
    pc.color_group,
    pc.fulfillment_badge,
    pls.price_usd,
    pls.original_price_usd,
    pls.promo_badge,
    pls.stock_qty,
    pls.stock_status,
    pls.stock_factor,
    pls.sales_30d,
    pls.sales_norm,
    pls.rating_avg,
    pls.rating_count,
    pls.rating_norm,
    pls.cvr_norm,
    pls.biz_score,
    pls.flash_sale_flag,
    (1.0 - (pv.{vector_column} <=> %s::vector(768)))::real AS vec_sim,
    NULL::int AS vec_rank,
    NULL::real AS lex_score,
    NULL::int AS lex_rank,
    FALSE AS lex_hit,
    0.0::real AS rrf_score
FROM product_live_signals AS pls
JOIN product_catalog AS pc ON pc.product_id = pls.product_id
LEFT JOIN brand_dictionary AS bd ON bd.brand_id = pc.brand_id
LEFT JOIN category_centroids AS l1c ON l1c.category_id = pc.l1_category_id AND l1c.category_level = 1
JOIN product_vectors AS pv ON pv.product_id = pls.product_id AND pv.is_active = TRUE
ORDER BY pls.sales_30d DESC
LIMIT 5
""".strip()


def _row_to_product_item(
    row: dict[str, Any], rank: int, score_breakdown: dict[str, Any]
) -> ProductSearchItem:
    l1_id = int(row["l1_category_id"])
    return ProductSearchItem(
        rank=rank,
        product_id=int(row["product_id"]),
        sku_code=str(row["sku_code"]),
        title=str(row["title"]),
        description=str(row.get("description") or ""),
        specs_short=str(row.get("specs_short") or ""),
        image_gcs_uri=str(row["image_gcs_uri"]),
        image_key=gcs_uri_to_image_key(str(row["image_gcs_uri"])),
        l1_category_id=l1_id,
        l1_category_name=str(row.get("l1_category_name") or f"Category {l1_id}"),
        l2_category_id=int(row["l2_category_id"]),
        brand_id=int(row["brand_id"]),
        brand_name=str(row.get("brand_name") or "Generic"),
        color_group=row.get("color_group"),
        fulfillment_badge=row.get("fulfillment_badge"),
        price_usd=round(float(row["price_usd"]), 2),
        original_price_usd=round(float(row["original_price_usd"]), 2),
        promo_badge=row.get("promo_badge"),
        stock_qty=int(row["stock_qty"]),
        stock_status=str(row["stock_status"]),
        stock_factor=round(float(row["stock_factor"]), 2),
        sales_30d=int(row["sales_30d"]),
        rating_avg=round(float(row["rating_avg"]), 2),
        rating_count=int(row["rating_count"]),
        flash_sale_flag=bool(row.get("flash_sale_flag", False)),
        ai_if_passed=row.get("ai_if_passed"),
        score_breakdown=ScoreBreakdown(**score_breakdown),
    )


def _format_count_banner(
    capped_count: int, is_capped: bool, pool_size: int, ai_filtered: bool = False
) -> tuple[str, str]:
    if ai_filtered:
        return ("ai_filtered", f"{pool_size:,} AI-verified semantic matches")
    if is_capped or capped_count > 1000:
        return ("lexical_capped", "1,000+ matching items")
    if capped_count > 0:
        return ("lexical_capped", f"{capped_count:,} matching items")
    display_floor = "100+" if pool_size >= 100 else str(pool_size)
    return ("semantic_fallback", f"{display_floor} curated semantic matches")


class SearchEngine:
    """Orchestrates Hybrid Search, Cached Pagination, Dual-Track CIR & Ultimate Combo."""

    def __init__(
        self,
        settings: Settings,
        db: AlloyDBPool,
        cache: CacheStore,
        embedder: EmbeddingProvider,
        router: IntentRouter,
        vision_cropper: VisionCropperService,
        circuit_breaker: RankingCircuitBreaker,
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._embedder = embedder
        self._router = router
        self._vision = vision_cropper
        self._breaker = circuit_breaker
        self._gcs_client: storage.Client | None = None

    def _get_gcs_client(self) -> storage.Client:
        if self._gcs_client is None:
            self._gcs_client = storage.Client(project=self._settings.gcp_project_id or None)
        return self._gcs_client

    def _load_preset_photo_bytes(self, preset_photo_key: str) -> bytes:
        clean_name = preset_photo_key.strip().split("/")[-1]
        if not _SAFE_PRESET_KEY_RE.fullmatch(clean_name):
            raise ValueError(f"Invalid preset_photo_key: {preset_photo_key!r}")
        if not self._settings.gcs_bucket_name:
            raise ValueError("GCS_BUCKET_NAME is required to fetch preset query photos.")
        blob_path = f"demo-query-photos/{clean_name}"
        bucket = self._get_gcs_client().bucket(self._settings.gcs_bucket_name)
        return bucket.blob(blob_path).download_as_bytes()

    def _resolve_colors(self, req: TextSearchRequest) -> list[str]:
        colors: list[str] = []
        if req.color_group:
            colors.append(req.color_group.strip().lower())
        if req.colors:
            for c in req.colors:
                cl = c.strip().lower()
                if cl and cl not in colors:
                    colors.append(cl)
        return colors

    def _compute_l1_cache_key(
        self,
        req: TextSearchRequest,
        signals_epoch: int,
        min_usd: float | None,
        max_usd: float | None,
    ) -> str:
        payload = {
            "q": req.query.strip().lower(),
            "lex": req.lexical_mode,
            "l1": req.l1_category_id,
            "l2": req.l2_category_id,
            "b": req.brand_id,
            "c": sorted(self._resolve_colors(req)),
            "pmin": min_usd,
            "pmax": max_usd,
            "stk": req.in_stock_only,
            "a": round(req.alpha, 3),
            "g": req.gate_enabled,
            "sg": req.selective_gating,
            "rw": req.enable_zero_result_rewrite,
            "aif": (req.ai_filter_prompt or "").strip().lower(),
            "sb": req.smart_batching,
            "ep": signals_epoch,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]

    def _run_hybrid_and_count_sync(
        self,
        hybrid_sql: BuiltSQL,
        count_sql: BuiltSQL,
        *,
        scann_leaves: int,
        scann_pre: int,
        vec_literal: str,
        vector_column: str = "multimodal_embedding",
        include_high_sales_probe: bool = False,
    ) -> tuple[list[dict[str, Any]], int, bool, float, float]:
        with self._db.read_transaction(
            scann_num_leaves=scann_leaves,
            scann_pre_reordering=scann_pre,
            statement_timeout_ms=15000,
        ) as cur:
            t_hyb = time.perf_counter()
            cur.execute(hybrid_sql.sql, hybrid_sql.params)
            rows = [dict(r) for r in cur.fetchall()]
            hybrid_ms = round((time.perf_counter() - t_hyb) * 1000.0, 2)

            if include_high_sales_probe:
                cur.execute(build_high_sales_probe_sql(vector_column), (vec_literal,))
                seen_ids = {int(r["product_id"]) for r in rows}
                for decoy in cur.fetchall():
                    d = dict(decoy)
                    if int(d["product_id"]) not in seen_ids:
                        rows.append(d)
                        seen_ids.add(int(d["product_id"]))

            t_cnt = time.perf_counter()
            cur.execute(count_sql.sql, count_sql.params)
            cnt_row = cur.fetchone()
            count_ms = round((time.perf_counter() - t_cnt) * 1000.0, 2)

        capped_count = int(cnt_row["capped_count"]) if cnt_row else 0
        is_capped = bool(cnt_row["is_capped"]) if cnt_row else False
        return rows, capped_count, is_capped, hybrid_ms, count_ms

    def _run_ai_if_filter_sync(
        self,
        product_ids: list[int],
        criterion: str,
        *,
        smart_batching: bool,
    ) -> tuple[dict[int, bool], float, list[str]]:
        warnings: list[str] = []
        sql = build_ai_if_batch_sql()
        t0 = time.perf_counter()
        with self._db.read_transaction(
            statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
            ai_function_acceleration=smart_batching,
            guc_warnings=warnings,
        ) as cur:
            cur.execute(sql, (product_ids, criterion))
            rows = [dict(r) for r in cur.fetchall()]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        verdicts = {int(r["product_id"]): bool(r["ai_if_passed"]) for r in rows}
        return verdicts, elapsed_ms, warnings

    def _hydrate_by_pks_sync(self, product_ids: list[int]) -> tuple[list[dict[str, Any]], float]:
        if not product_ids:
            return [], 0.0
        t0 = time.perf_counter()
        with self._db.read_transaction(statement_timeout_ms=5000) as cur:
            cur.execute(PK_HYDRATION_SQL, (product_ids,))
            rows = [dict(r) for r in cur.fetchall()]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return rows, elapsed_ms

    # ------------------------------------------------------------------
    # POST /api/v1/search/text
    # ------------------------------------------------------------------
    async def search_text(self, req: TextSearchRequest) -> TextSearchResponse:
        t_start = time.perf_counter()
        wf = LatencyWaterfall()

        effective_chaos = req.chaos_mode
        if effective_chaos is None:
            effective_chaos = await asyncio.to_thread(self._cache.get_chaos_mode)

        signals_epoch = await asyncio.to_thread(self._cache.get_signals_epoch)
        colors = self._resolve_colors(req)

        # Resolve optional auto-parsed USD budget (explicit filter takes priority)
        parsed_min_usd, parsed_max_usd = (
            parse_usd_budget(req.query) if req.auto_parse_budget else (None, None)
        )
        eff_min_usd = req.min_price_usd if req.min_price_usd is not None else parsed_min_usd
        eff_max_usd = req.max_price_usd if req.max_price_usd is not None else parsed_max_usd

        active_filters = {
            k: v
            for k, v in {
                "l1_category_id": req.l1_category_id,
                "l2_category_id": req.l2_category_id,
                "brand_id": req.brand_id,
                "colors": colors or None,
                "min_price_usd": eff_min_usd,
                "max_price_usd": eff_max_usd,
                "in_stock_only": req.in_stock_only or None,
                "ai_filter_prompt": req.ai_filter_prompt.strip() if req.ai_filter_prompt else None,
            }.items()
            if v is not None
        }

        # L1 Head-Query Cache check on Page 1 (normal mode, gate ON, no ai.if prompt)
        l1_cache_key = self._compute_l1_cache_key(req, signals_epoch, eff_min_usd, eff_max_usd)
        can_use_l1 = (
            req.page == 1
            and not req.bypass_cache
            and effective_chaos == "normal"
            and req.gate_enabled
            and not (req.ai_filter_prompt and req.ai_filter_prompt.strip())
        )
        if can_use_l1:
            cached_l1, cache_read_ms = await asyncio.to_thread(
                self._cache.get_l1_cache, l1_cache_key
            )
            wf.cache_ms += cache_read_ms
            if cached_l1:
                page_ids = cached_l1["pool_ids"][: req.page_size]
                hydrated_rows, hydrate_ms = await asyncio.to_thread(
                    self._hydrate_by_pks_sync, page_ids
                )
                wf.alloydb_pk_hydrate_ms = hydrate_ms
                score_map = cached_l1.get("score_map", {})
                items = [
                    _row_to_product_item(
                        row,
                        idx + 1,
                        score_map.get(
                            str(row["product_id"]),
                            {
                                "tier": "2_RRF",
                                "rel_score": 0.0,
                                "stock_factor": float(row["stock_factor"]),
                                "final_score": 0.0,
                            },
                        ),
                    )
                    for idx, row in enumerate(hydrated_rows)
                ]
                wf.total_backend_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                wf.pure_db_and_cache_ms = round(wf.cache_ms + wf.alloydb_pk_hydrate_ms, 2)
                wf.external_ai_wan_ms = 0.0

                xray_data = dict(cached_l1["xray_base"])
                xray_data["waterfall_ms"] = wf.model_dump()
                xray_data["cache_status"] = "L1_HIT"
                xray_data["ai_calls"] = 0
                xray_data["scann_calls"] = 0
                xray_data["express_last_wake_ms"] = self._db.last_wake_ms

                return TextSearchResponse(
                    query=req.query,
                    effective_query=cached_l1["effective_query"],
                    items=items,
                    pagination=PaginationMeta(**cached_l1["pagination"]),
                    rewrite_notice=(
                        RewriteNotice(**cached_l1["rewrite_notice"])
                        if cached_l1.get("rewrite_notice")
                        else None
                    ),
                    xray=XRayTelemetry(**xray_data),
                )

        # Unified Gemini Embedding 2 (768-d) -> pv.multimodal_embedding (idx_pv_multimodal_scann)
        embedding_mode = "unified_ge2"
        vector_column = "multimodal_embedding"
        tau_vec_min = float(self._settings.tau_vec_min)

        # 1. Deterministic < 1 ms Aho-Corasick Intent Router
        effective_query = req.query
        nq = normalize_search_query(effective_query)
        decision = self._router.classify(
            effective_query,
            normalized=nq,
            selective_gating=req.selective_gating,
            page=req.page,
        )
        wf.intent_router_ms = decision.router_ms
        rrf_k = decision.rrf_k or self._settings.rrf_k

        # 2. App-Tier Query Embedding (Unified gemini-embedding-2 @ global)
        emb_res = await asyncio.to_thread(self._embedder.embed_text, effective_query)
        wf.embedding_wan_rtt_ms = emb_res.wan_rtt_ms
        ai_calls = 1
        vec_literal = vector_to_pg_literal(emb_res.vector)

        # 3. Planner-Safe Hybrid SQL + Capped Count
        hybrid_built = build_hybrid_search_sql(
            lexical_mode=req.lexical_mode,
            vec_literal=vec_literal,
            query_tsv=nq.query_tsv,
            query_trgm=nq.query_trgm,
            w_kw=decision.w_kw,
            w_vec=decision.w_vec,
            vector_column=vector_column,
            rrf_k=rrf_k,
            pool_limit=300,
            l1_category_id=req.l1_category_id,
            l2_category_id=req.l2_category_id,
            brand_id=req.brand_id,
            colors=colors,
            min_price_usd=eff_min_usd,
            max_price_usd=eff_max_usd,
            in_stock_only=req.in_stock_only,
        )
        count_built = build_capped_count_sql(
            lexical_mode=req.lexical_mode,
            query_tsv=nq.query_tsv,
            query_trgm=nq.query_trgm,
            l1_category_id=req.l1_category_id,
            l2_category_id=req.l2_category_id,
            brand_id=req.brand_id,
            colors=colors,
            min_price_usd=eff_min_usd,
            max_price_usd=eff_max_usd,
            in_stock_only=req.in_stock_only,
        )

        rows, capped_count, is_capped, hyb_ms, cnt_ms = await asyncio.to_thread(
            self._run_hybrid_and_count_sync,
            hybrid_built,
            count_built,
            scann_leaves=req.scann_num_leaves_to_search,
            scann_pre=req.scann_pre_reordering_num_neighbors,
            vec_literal=vec_literal,
            vector_column=vector_column,
            include_high_sales_probe=(not req.gate_enabled),
        )
        wf.alloydb_hybrid_sql_ms = hyb_ms
        wf.alloydb_capped_count_ms = cnt_ms
        scann_calls = 1

        # 4. Zero-Result Typo Edge Rescue (strictly gated < 1-2% traffic)
        rewrite_notice: RewriteNotice | None = None
        initial_lex_hits = sum(1 for r in rows if r.get("lex_hit"))
        top1_vec_sim = max(
            (float(r["vec_sim"]) for r in rows if r.get("vec_sim") is not None), default=0.0
        )
        if req.enable_zero_result_rewrite and self._router.should_trigger_zero_result_rewrite(
            nq, decision, initial_lex_hits, top1_vec_sim
        ):
            try:
                rewritten_q, rw_ms = await asyncio.to_thread(
                    self._router.rewrite_zero_result_query, req.query
                )
                wf.flash_lite_rewrite_ms = rw_ms
                ai_calls += 1
                if rewritten_q and rewritten_q.strip().lower() != req.query.strip().lower():
                    effective_query = rewritten_q
                    nq = normalize_search_query(effective_query)
                    decision = self._router.classify(
                        effective_query,
                        normalized=nq,
                        selective_gating=req.selective_gating,
                        page=req.page,
                    )
                    emb_res = await asyncio.to_thread(
                        self._embedder.embed_text, effective_query
                    )
                    wf.embedding_wan_rtt_ms = round(wf.embedding_wan_rtt_ms + emb_res.wan_rtt_ms, 2)
                    ai_calls += 1
                    vec_literal = vector_to_pg_literal(emb_res.vector)

                    hybrid_built = build_hybrid_search_sql(
                        lexical_mode=req.lexical_mode,
                        vec_literal=vec_literal,
                        query_tsv=nq.query_tsv,
                        query_trgm=nq.query_trgm,
                        w_kw=decision.w_kw,
                        w_vec=decision.w_vec,
                        vector_column=vector_column,
                        rrf_k=decision.rrf_k or self._settings.rrf_k,
                        pool_limit=300,
                        l1_category_id=req.l1_category_id,
                        l2_category_id=req.l2_category_id,
                        brand_id=req.brand_id,
                        colors=colors,
                        min_price_usd=eff_min_usd,
                        max_price_usd=eff_max_usd,
                        in_stock_only=req.in_stock_only,
                    )
                    count_built = build_capped_count_sql(
                        lexical_mode=req.lexical_mode,
                        query_tsv=nq.query_tsv,
                        query_trgm=nq.query_trgm,
                        l1_category_id=req.l1_category_id,
                        l2_category_id=req.l2_category_id,
                        brand_id=req.brand_id,
                        colors=colors,
                        min_price_usd=eff_min_usd,
                        max_price_usd=eff_max_usd,
                        in_stock_only=req.in_stock_only,
                    )
                    rows, capped_count, is_capped, hyb_ms2, cnt_ms2 = await asyncio.to_thread(
                        self._run_hybrid_and_count_sync,
                        hybrid_built,
                        count_built,
                        scann_leaves=req.scann_num_leaves_to_search,
                        scann_pre=req.scann_pre_reordering_num_neighbors,
                        vec_literal=vec_literal,
                        vector_column=vector_column,
                        include_high_sales_probe=(not req.gate_enabled),
                    )
                    wf.alloydb_hybrid_sql_ms = round(wf.alloydb_hybrid_sql_ms + hyb_ms2, 2)
                    wf.alloydb_capped_count_ms = round(wf.alloydb_capped_count_ms + cnt_ms2, 2)
                    scann_calls += 1
                    rewrite_notice = RewriteNotice(
                        triggered=True,
                        original_query=req.query,
                        rewritten_query=effective_query,
                        model_id=self._settings.flash_lite_model_id,
                        latency_ms=rw_ms,
                        initial_lexical_hits=initial_lex_hits,
                        banner=f'Refined search to "{effective_query}" (0 exact matches for "{req.query}").',
                    )
            except Exception as exc:
                logger.warning("Zero-result edge rewrite skipped cleanly: %s", exc)

        # 5. Optional In-SQL Smart-Batched ai.if() Semantic Filter (UC-04)
        ai_filter_telemetry = AiFilterTelemetry(
            enabled=bool(req.ai_filter_prompt and req.ai_filter_prompt.strip()),
            criterion=req.ai_filter_prompt.strip() if req.ai_filter_prompt else None,
            smart_batching=req.smart_batching,
        )
        if ai_filter_telemetry.enabled and rows:
            pool_slice = rows[: req.ai_filter_pool_size]
            eval_ids = [int(r["product_id"]) for r in pool_slice]
            ai_filter_telemetry.candidates_evaluated = len(eval_ids)
            try:
                verdicts, ai_if_ms, guc_warnings = await asyncio.to_thread(
                    self._run_ai_if_filter_sync,
                    eval_ids,
                    ai_filter_telemetry.criterion or req.query,
                    smart_batching=req.smart_batching,
                )
                wf.ai_if_ms = ai_if_ms
                ai_calls += 1
                passed_rows = []
                for r in pool_slice:
                    pid = int(r["product_id"])
                    if verdicts.get(pid, False):
                        r["ai_if_passed"] = True
                        passed_rows.append(r)
                rows = passed_rows
                ai_filter_telemetry.candidates_passed = len(passed_rows)
                ai_filter_telemetry.latency_ms = ai_if_ms
                ai_filter_telemetry.guc_warnings = guc_warnings
                ai_filter_telemetry.status = "APPLIED"
            except Exception as exc:
                logger.warning("In-SQL ai.if() degraded cleanly to unfiltered RRF: %s", exc)
                ai_filter_telemetry.status = "FALLBACK_UNFILTERED"
                ai_filter_telemetry.error_message = str(exc)

        # 6. Selective ai.rank() Gating + < 200 ms 429 Circuit Breaker (UC-03, UC-05)
        rerank_scores: dict[int, dict[str, Any]] = {}
        ai_rank_status = "SKIPPED_SELECTIVE_GATING"
        ai_rank_candidates = 0
        ai_rank_cost = 0.0
        circuit_state = self._breaker.state
        fault_injected: str | None = None
        governance_alert: str | None = None

        if decision.trigger_rerank and rows:
            top_n = decision.rerank_top_n if decision.rerank_top_n > 0 else self._settings.rerank_top_k
            candidate_ids = [int(r["product_id"]) for r in rows[:top_n]]
            rr_res = await self._breaker.rerank(
                query_text=effective_query,
                candidate_ids=candidate_ids,
                top_n=top_n,
                chaos_mode=effective_chaos,
            )
            wf.ai_rank_ms = rr_res.rerank_ms
            ai_rank_status = rr_res.status
            ai_rank_candidates = rr_res.candidates_sent
            ai_rank_cost = rr_res.estimated_cost_usd
            circuit_state = rr_res.circuit_state
            fault_injected = rr_res.fault_injected
            governance_alert = rr_res.governance_alert
            rerank_scores = rr_res.scores_by_pid
            if rr_res.status == "TRIGGERED":
                ai_calls += 1

        # 7. Two-Tier Bounded Multiplicative Business Fusion
        t_fus = time.perf_counter()
        ranked_rows = apply_two_tier_business_fusion(
            rows,
            rerank_scores=rerank_scores,
            alpha=req.alpha,
            gate_enabled=req.gate_enabled,
            tau_vec_min=tau_vec_min,
            tau_rank_min=self._settings.tau_rank_min,
        )
        wf.business_fusion_ms = round((time.perf_counter() - t_fus) * 1000.0, 2)

        dedup_rows: list[dict[str, Any]] = []
        seen_pids: set[int] = set()
        for r in ranked_rows:
            pid = int(r["product_id"])
            if pid not in seen_pids:
                seen_pids.add(pid)
                dedup_rows.append(r)

        pool_ids = [int(r["product_id"]) for r in dedup_rows]
        score_map = {str(r["product_id"]): r["score_breakdown"] for r in dedup_rows}

        # 8. Store Top-300 Pagination Pool & Query Session in Zero-Cost Pluggable Cache
        pool_key = uuid.uuid4().hex[:16]
        session_id = uuid.uuid4().hex[:16]
        count_source, count_banner = _format_count_banner(
            capped_count,
            is_capped,
            len(pool_ids),
            ai_filtered=(ai_filter_telemetry.status == "APPLIED"),
        )
        max_pages = min(15, max(1, (len(pool_ids) + req.page_size - 1) // req.page_size))

        pool_meta = {
            "pool_key": pool_key,
            "query": req.query,
            "effective_query": effective_query,
            "total_pool_size": len(pool_ids),
            "capped_count": capped_count,
            "count_is_capped": is_capped,
            "count_source": count_source,
            "count_banner": count_banner,
            "intent": decision.intent,
            "weights": {"w_kw": decision.w_kw, "w_vec": decision.w_vec, "k": rrf_k},
            "lexical_mode": req.lexical_mode,
            "embedding_mode": embedding_mode,
            "active_embedding_model": emb_res.model_id,
            "active_embedding_region": emb_res.endpoint_region,
            "active_vector_column": vector_column,
            "alpha": req.alpha,
            "gate_enabled": req.gate_enabled,
            "active_filters": active_filters,
            "query_session_id": session_id,
            "score_map": score_map,
        }
        cache_write_ms = await asyncio.to_thread(
            self._cache.store_pagination_pool,
            pool_key,
            pool_ids,
            pool_meta,
            req.model_dump(),
        )
        wf.cache_ms = round(wf.cache_ms + cache_write_ms, 2)

        session_payload = {
            "session_id": session_id,
            "mode": "text_hybrid",
            "query": req.query,
            "effective_query": effective_query,
            "query_tsv": nq.query_tsv,
            "query_trgm": nq.query_trgm,
            "lexical_mode": req.lexical_mode,
            "w_kw": decision.w_kw,
            "w_vec": decision.w_vec,
            "rrf_k": rrf_k,
            "vector_column": vector_column,
            "embedding_mode": embedding_mode,
            "embedding_model_id": emb_res.model_id,
            "endpoint_region": emb_res.endpoint_region,
            "query_vector": emb_res.vector,
            "l1_category_id": req.l1_category_id,
            "l2_category_id": req.l2_category_id,
            "brand_id": req.brand_id,
            "colors": colors,
            "min_price_usd": eff_min_usd,
            "max_price_usd": eff_max_usd,
            "in_stock_only": req.in_stock_only,
            "scann_num_leaves_to_search": req.scann_num_leaves_to_search,
            "scann_pre_reordering_num_neighbors": req.scann_pre_reordering_num_neighbors,
        }
        await asyncio.to_thread(self._cache.store_query_session, session_id, session_payload)

        start_idx = (req.page - 1) * req.page_size
        end_idx = start_idx + req.page_size
        page_rows = dedup_rows[start_idx:end_idx]
        items = [
            _row_to_product_item(r, start_idx + idx + 1, r["score_breakdown"])
            for idx, r in enumerate(page_rows)
        ]

        is_last = req.page >= max_pages
        pagination = PaginationMeta(
            pool_key=pool_key,
            page=req.page,
            page_size=req.page_size,
            total_pool_size=len(pool_ids),
            max_semantic_pages=max_pages,
            capped_count=capped_count,
            count_is_capped=is_capped,
            count_source=count_source,  # type: ignore[arg-type]
            count_banner=count_banner,
            is_last_semantic_page=is_last,
            boundary_nudge=(
                "All curated semantic results displayed. Try category, color, or USD price filters to refine further."
                if is_last and max_pages >= 10
                else None
            ),
        )

        wf.total_backend_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        wf.pure_db_and_cache_ms = round(
            wf.alloydb_hybrid_sql_ms
            + wf.alloydb_capped_count_ms
            + wf.cache_ms
            + wf.alloydb_pk_hydrate_ms,
            2,
        )
        wf.external_ai_wan_ms = round(
            wf.embedding_wan_rtt_ms + wf.ai_rank_ms + wf.ai_if_ms + wf.flash_lite_rewrite_ms,
            2,
        )

        lex_badge = (
            "[PG18] pg_textsearch BM25 ('english')"
            if req.lexical_mode == "bm25"
            else "[GA] tsvector + pg_trgm"
        )
        xray_embedding_profile = {
            **self._embedder.describe(),
            "active_embedding_mode": embedding_mode,
            "active_model_id": emb_res.model_id,
            "active_endpoint_region": emb_res.endpoint_region,
            "active_vector_column": vector_column,
            "tau_vec_min_applied": tau_vec_min,
            **{
                k: v
                for k, v in emb_res.metadata.items()
                if k in ("wan_hop", "mrl_client_l2_normalized", "raw_l2_norm")
            },
        }

        xray = XRayTelemetry(
            query_session_id=session_id,
            waterfall_ms=wf,
            intent=decision.intent,
            intent_reason=decision.reason,
            weights={"w_kw": decision.w_kw, "w_vec": decision.w_vec, "k": float(rrf_k)},
            lexical_mode=req.lexical_mode,
            lexical_badge=lex_badge,
            ai_rank_status=ai_rank_status,  # type: ignore[arg-type]
            ai_rank_model=self._settings.ranker_model,
            ai_rank_candidates=ai_rank_candidates,
            ai_rank_estimated_cost_usd=ai_rank_cost,
            ai_filter=ai_filter_telemetry,
            circuit_breaker_state=circuit_state,  # type: ignore[arg-type]
            fault_injected=fault_injected,
            governance_alert=governance_alert,
            cache_backend=self._cache.backend_name,  # type: ignore[arg-type]
            cache_status="BYPASSED" if req.bypass_cache else "L1_MISS_POPULATED",
            cache_pool_ttl_s=self._settings.cache_pool_ttl_seconds,
            ai_calls=ai_calls,
            scann_calls=scann_calls,
            cross_page_duplicates=0,
            active_filters=active_filters,
            gate_enabled=req.gate_enabled,
            alpha=req.alpha,
            embedding_mode=embedding_mode,  # type: ignore[arg-type]
            active_embedding_model=emb_res.model_id,
            active_embedding_region=emb_res.endpoint_region,
            active_vector_column=vector_column,
            embedding_profile=xray_embedding_profile,
            express_last_wake_ms=self._db.last_wake_ms,
            sql_summary=(
                f"Planner-Safe Hybrid ({hybrid_built.variant}) + "
                f"Single-Table ScaNN Inline Filter (pv.{vector_column}) + PK Hydration"
            ),
            capped_count_sql=count_built.sql,
        )

        if can_use_l1 and effective_chaos == "normal":
            l1_payload = {
                "effective_query": effective_query,
                "pool_ids": pool_ids,
                "score_map": score_map,
                "pagination": pagination.model_dump(),
                "rewrite_notice": rewrite_notice.model_dump() if rewrite_notice else None,
                "xray_base": xray.model_dump(),
            }
            await asyncio.to_thread(self._cache.set_l1_cache, l1_cache_key, l1_payload)

        return TextSearchResponse(
            query=req.query,
            effective_query=effective_query,
            items=items,
            pagination=pagination,
            rewrite_notice=rewrite_notice,
            xray=xray,
        )

    # ------------------------------------------------------------------
    # GET /api/v1/search/page (Top-300 Cached Pagination + Live PK Hydration)
    # ------------------------------------------------------------------
    async def search_page(
        self,
        *,
        pool_key: str,
        page: int = 2,
        page_size: int = 20,
    ) -> TextSearchResponse:
        t_start = time.perf_counter()
        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size - 1

        slice_ids, meta, cache_ms = await asyncio.to_thread(
            self._cache.read_pagination_slice, pool_key, start_idx, end_idx
        )

        if meta is None:
            recovery_spec = await asyncio.to_thread(self._cache.get_recovery_spec, pool_key)
            if recovery_spec is None:
                raise KeyError(
                    f"Pagination pool '{pool_key}' expired or not found. Re-run Page 1 search."
                )
            recovery_spec["page"] = page
            recovery_spec["page_size"] = page_size
            recovery_spec["bypass_cache"] = True
            recovered = await self.search_text(TextSearchRequest(**recovery_spec))
            recovered.xray.cache_status = "POOL_RECOVERED"
            return recovered

        hydrated_rows, hydrate_ms = await asyncio.to_thread(self._hydrate_by_pks_sync, slice_ids)
        score_map = meta.get("score_map", {})
        items = [
            _row_to_product_item(
                row,
                start_idx + idx + 1,
                score_map.get(
                    str(row["product_id"]),
                    {
                        "tier": "2_RRF",
                        "rel_score": 0.0,
                        "stock_factor": float(row["stock_factor"]),
                        "final_score": 0.0,
                    },
                ),
            )
            for idx, row in enumerate(hydrated_rows)
        ]

        total_pool = int(meta["total_pool_size"])
        max_pages = min(15, max(1, (total_pool + page_size - 1) // page_size))
        is_last = page >= max_pages
        total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

        wf = LatencyWaterfall(
            cache_ms=cache_ms,
            alloydb_pk_hydrate_ms=hydrate_ms,
            total_backend_ms=total_ms,
            pure_db_and_cache_ms=round(cache_ms + hydrate_ms, 2),
            external_ai_wan_ms=0.0,
        )
        lex_mode = meta.get("lexical_mode", "bm25")
        lex_badge = (
            "[PG18] pg_textsearch BM25 ('english')"
            if lex_mode == "bm25"
            else "[GA] tsvector + pg_trgm"
        )

        pagination = PaginationMeta(
            pool_key=pool_key,
            page=page,
            page_size=page_size,
            total_pool_size=total_pool,
            max_semantic_pages=max_pages,
            capped_count=int(meta["capped_count"]),
            count_is_capped=bool(meta["count_is_capped"]),
            count_source=meta["count_source"],
            count_banner=meta["count_banner"],
            is_last_semantic_page=is_last,
            boundary_nudge=(
                "All curated semantic results displayed. Try category or USD price filters to refine further."
                if is_last
                else None
            ),
        )
        xray = XRayTelemetry(
            query_session_id=str(meta.get("query_session_id", "")),
            waterfall_ms=wf,
            intent=str(meta.get("intent", "PAGINATION")),
            intent_reason=f"Served from {self._cache.backend_name} Top-300 pool + live AlloyDB PK hydration (0 AI / ScaNN calls)",
            weights=meta.get("weights", {}),
            lexical_mode=lex_mode,
            lexical_badge=lex_badge,
            ai_rank_status="SKIPPED_SELECTIVE_GATING",
            ai_rank_model=self._settings.ranker_model,
            ai_rank_candidates=0,
            ai_rank_estimated_cost_usd=0.0,
            circuit_breaker_state=self._breaker.state,  # type: ignore[arg-type]
            cache_backend=self._cache.backend_name,  # type: ignore[arg-type]
            cache_status="POOL_HIT",
            cache_pool_ttl_s=int(meta.get("remaining_ttl_s", 0)),
            ai_calls=0,
            scann_calls=0,
            cross_page_duplicates=0,
            active_filters=meta.get("active_filters", {}),
            gate_enabled=bool(meta.get("gate_enabled", True)),
            alpha=float(meta.get("alpha", 0.20)),
            embedding_mode=meta.get("embedding_mode"),
            active_embedding_model=meta.get("active_embedding_model"),
            active_embedding_region=meta.get("active_embedding_region"),
            active_vector_column=meta.get("active_vector_column"),
            embedding_profile=self._embedder.describe(),
            express_last_wake_ms=self._db.last_wake_ms,
            sql_summary="Cached Top-300 Slice + Single AlloyDB Live PK Batch Hydration (UNNEST WITH ORDINALITY)",
        )
        return TextSearchResponse(
            query=str(meta.get("query", "")),
            effective_query=str(meta.get("effective_query", "")),
            items=items,
            pagination=pagination,
            rewrite_notice=None,
            xray=xray,
        )

    # ------------------------------------------------------------------
    # POST /api/v1/search/image-cir (UC-02 Visual + Dual-Track CIR in USD)
    # ------------------------------------------------------------------
    async def search_image_cir(
        self,
        *,
        raw_image_bytes: bytes | None = None,
        preset_photo_key: str | None = None,
        modifier_text: str = "",
        cir_mode: str = "dual_track",
        l1_category_override: int | None = None,
        alpha: float = 0.20,
        in_stock_only: bool = False,
    ) -> ImageCirSearchResponse:
        t_start = time.perf_counter()
        wf = LatencyWaterfall()
        modifier_clean = (modifier_text or "").strip()
        is_cir = bool(modifier_clean)
        effective_cir_mode = "pure_vector" if cir_mode == "pure_vector" else "dual_track"

        if raw_image_bytes is None:
            if not preset_photo_key:
                raise ValueError("Provide either an uploaded image file or preset_photo_key.")
            raw_image_bytes = await asyncio.to_thread(
                self._load_preset_photo_bytes, preset_photo_key
            )

        # 1. Cloud Vision OBJECT_LOCALIZATION foreground crop -> 512x512 RGB JPEG
        crop_res = await asyncio.to_thread(self._vision.detect_and_crop, raw_image_bytes)
        wf.vision_crop_ms = crop_res.vision_latency_ms

        # 2. Parallel Track A (gemini-embedding-2) & Track B (<1ms English/USD CIR parser)
        ai_calls = 1
        if is_cir:
            ai_calls += 1
            img_emb_task = asyncio.to_thread(
                self._embedder.embed_image, crop_res.cropped_jpeg_bytes
            )
            cir_emb_task = asyncio.to_thread(
                self._embedder.embed_cir, crop_res.cropped_jpeg_bytes, modifier_clean
            )
            track_b_task = asyncio.to_thread(
                self._router.parse_cir_modifier_with_fallback, modifier_clean
            )
            img_emb, cir_emb, track_b = await asyncio.gather(
                img_emb_task, cir_emb_task, track_b_task
            )
            wf.embedding_wan_rtt_ms = round(max(img_emb.wan_rtt_ms, cir_emb.wan_rtt_ms), 2)
            wf.track_b_parser_ms = track_b.extractor_ms
            if track_b.extractor not in ("none", "rule_dict"):
                ai_calls += 1
            active_emb = cir_emb
            active_search_vec = cir_emb.vector
            vector_column = "multimodal_embedding"
        else:
            img_emb = await asyncio.to_thread(
                self._embedder.embed_image, crop_res.cropped_jpeg_bytes
            )
            wf.embedding_wan_rtt_ms = img_emb.wan_rtt_ms
            track_b = self._router.parse_cir_modifier("")
            active_emb = img_emb
            active_search_vec = img_emb.vector
            vector_column = "image_embedding"

        # 3. < 2 ms AlloyDB Category Centroid 3-Tier Routing
        centroid_res = await asyncio.to_thread(
            self._vision.route_category_centroids,
            img_emb.vector,
            self._settings.centroid_softmax_temperature,
        )
        wf.centroid_routing_ms = centroid_res.centroid_query_ms

        inline_l1: int | None = (
            l1_category_override
            if l1_category_override is not None
            else centroid_res.inline_filter_l1_id
        )
        inline_color: str | None = (
            track_b.target_color if (is_cir and effective_cir_mode == "dual_track") else None
        )
        min_price = (
            track_b.min_price_usd if (is_cir and effective_cir_mode == "dual_track") else None
        )
        max_price = (
            track_b.max_price_usd if (is_cir and effective_cir_mode == "dual_track") else None
        )

        vec_literal = vector_to_pg_literal(active_search_vec)

        def _exec_visual_sql(built: BuiltSQL) -> tuple[list[dict[str, Any]], float]:
            t0 = time.perf_counter()
            with self._db.read_transaction(
                scann_num_leaves=self._settings.scann_num_leaves_to_search,
                scann_pre_reordering=self._settings.scann_pre_reordering_num_neighbors,
                statement_timeout_ms=10000,
            ) as cur:
                cur.execute(built.sql, built.params)
                res_rows = [dict(r) for r in cur.fetchall()]
            return res_rows, round((time.perf_counter() - t0) * 1000.0, 2)

        built_sql = build_visual_cir_sql(
            vector_column=vector_column,
            vec_literal=vec_literal,
            l1_category_id=inline_l1,
            color_group=inline_color,
            min_price_usd=min_price,
            max_price_usd=max_price,
            in_stock_only=in_stock_only,
            limit=80,
        )
        rows, sql_ms = await asyncio.to_thread(_exec_visual_sql, built_sql)
        wf.alloydb_hybrid_sql_ms = sql_ms
        scann_calls = 1

        # Auto-fallback to unfiltered L1 if Tier 1 inline filter yielded < 5 items
        inline_fallback_triggered = False
        if len(rows) < 5 and inline_l1 is not None and l1_category_override is None:
            inline_fallback_triggered = True
            fallback_sql = build_visual_cir_sql(
                vector_column=vector_column,
                vec_literal=vec_literal,
                l1_category_id=None,
                color_group=inline_color,
                min_price_usd=min_price,
                max_price_usd=max_price,
                in_stock_only=in_stock_only,
                limit=80,
            )
            rows, sql_ms2 = await asyncio.to_thread(_exec_visual_sql, fallback_sql)
            wf.alloydb_hybrid_sql_ms = round(wf.alloydb_hybrid_sql_ms + sql_ms2, 2)
            built_sql = fallback_sql
            inline_l1 = None
            scann_calls += 1

        # Soft attribute boost for Dual-Track CIR attributes
        if is_cir and effective_cir_mode == "dual_track" and track_b.attributes:
            for r in rows:
                text_blob = f"{r.get('title', '')} {r.get('specs_short', '')}".lower()
                if any(attr.lower() in text_blob for attr in track_b.attributes):
                    r["vec_sim"] = min(1.0, float(r["vec_sim"]) + 0.03)
            rows.sort(key=lambda x: (-float(x["vec_sim"]), int(x["product_id"])))

        trimmed_rows, cutoff_dict = apply_relative_gap_cutoff(
            rows,
            tau_l1_min=centroid_res.tau_l1_min,
            relative_gap_drop=self._settings.relative_gap_drop,
            min_keep=5,
        )

        soft_boost_l1s: set[int] = set()
        if centroid_res.tier == "TIER_2_SOFT_BOOST_1.20X" and l1_category_override is None:
            soft_boost_l1s = {int(c["category_id"]) for c in centroid_res.top3_categories[:3]}

        t_fus = time.perf_counter()
        fused_rows = apply_two_tier_business_fusion(
            trimmed_rows,
            alpha=alpha,
            gate_enabled=True,
            tau_vec_min=min(0.45, centroid_res.tau_l1_min),
            soft_boost_l1_ids=soft_boost_l1s,
            soft_boost_factor=1.20,
            visual_mode=True,
        )
        wf.business_fusion_ms = round((time.perf_counter() - t_fus) * 1000.0, 2)

        # Dynamic category facets from DB-hydrated names
        l1_name_lookup: dict[int, str] = {}
        facet_counter: collections.Counter[int] = collections.Counter()
        for r in fused_rows:
            cid = int(r["l1_category_id"])
            facet_counter[cid] += 1
            if cid not in l1_name_lookup:
                l1_name_lookup[cid] = str(r.get("l1_category_name") or f"Category {cid}")

        dynamic_facets = [
            {"category_id": l1_id, "name": l1_name_lookup[l1_id], "count": cnt}
            for l1_id, cnt in facet_counter.most_common()
        ]

        top_items = [
            _row_to_product_item(r, idx + 1, r["score_breakdown"])
            for idx, r in enumerate(fused_rows[:24])
        ]

        # Top-5 Color & USD Price Accuracy Telemetry
        eval_slice = top_items[:5]
        eval_n = len(eval_slice)
        color_hits = (
            sum(1 for it in eval_slice if it.color_group == track_b.target_color)
            if track_b.target_color
            else 0
        )
        price_hits = (
            sum(1 for it in eval_slice if it.price_usd <= track_b.max_price_usd)
            if track_b.max_price_usd is not None
            else 0
        )
        combined_hits = sum(
            1
            for it in eval_slice
            if (not track_b.target_color or it.color_group == track_b.target_color)
            and (track_b.max_price_usd is None or it.price_usd <= track_b.max_price_usd)
        )
        accuracy = ColorPriceAccuracy(
            evaluated_top_n=eval_n,
            target_color=track_b.target_color,
            max_price_usd=track_b.max_price_usd,
            color_match_count=color_hits,
            color_accuracy_pct=(
                round((color_hits / eval_n) * 100.0, 1)
                if (eval_n > 0 and track_b.target_color)
                else None
            ),
            price_compliant_count=price_hits,
            price_compliance_pct=(
                round((price_hits / eval_n) * 100.0, 1)
                if (eval_n > 0 and track_b.max_price_usd is not None)
                else None
            ),
            combined_pass_pct=(
                round((combined_hits / eval_n) * 100.0, 1)
                if (eval_n > 0 and (track_b.target_color or track_b.max_price_usd is not None))
                else None
            ),
        )

        # Active filter pills (100% English + USD)
        pills: list[dict[str, str]] = []
        if inline_l1 is not None:
            cat_label = l1_name_lookup.get(inline_l1) or next(
                (c["category_name"] for c in centroid_res.top3_categories if int(c["category_id"]) == inline_l1),
                f"Category {inline_l1}",
            )
            pills.append({"type": "category", "label": f"Category: {cat_label}"})
        if inline_color:
            pills.append({"type": "color", "label": f"Color: {track_b.target_color_label or inline_color.title()}"})
        if max_price is not None:
            pills.append({"type": "price", "label": f"Price <= ${max_price:,.2f}"})
        if min_price is not None:
            pills.append({"type": "price", "label": f"Price >= ${min_price:,.2f}"})
        for attr in track_b.attributes:
            pills.append({"type": "attribute", "label": f"Attribute: {attr}"})

        session_id = uuid.uuid4().hex[:16]
        session_payload = {
            "session_id": session_id,
            "mode": "visual_cir",
            "vector_column": vector_column,
            "embedding_mode": "visual_ge2",
            "embedding_model_id": active_emb.model_id,
            "endpoint_region": active_emb.endpoint_region,
            "query_vector": active_search_vec,
            "l1_category_id": inline_l1,
            "color_group": inline_color,
            "min_price_usd": min_price,
            "max_price_usd": max_price,
            "in_stock_only": in_stock_only,
            "scann_num_leaves_to_search": self._settings.scann_num_leaves_to_search,
            "scann_pre_reordering_num_neighbors": self._settings.scann_pre_reordering_num_neighbors,
        }
        await asyncio.to_thread(self._cache.store_query_session, session_id, session_payload)

        wf.total_backend_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        wf.pure_db_and_cache_ms = round(
            wf.centroid_routing_ms + wf.alloydb_hybrid_sql_ms + wf.cache_ms, 2
        )
        wf.external_ai_wan_ms = round(wf.vision_crop_ms + wf.embedding_wan_rtt_ms, 2)

        response_mode: str = (
            "visual"
            if not is_cir
            else ("dual_track_cir" if effective_cir_mode == "dual_track" else "pure_vector_cir")
        )
        applied_inline_filters = {
            k: v
            for k, v in {
                "l1_category_id": inline_l1,
                "color_group": inline_color,
                "min_price_usd": min_price,
                "max_price_usd": max_price,
                "in_stock_only": in_stock_only or None,
            }.items()
            if v is not None
        }

        xray = XRayTelemetry(
            query_session_id=session_id,
            waterfall_ms=wf,
            intent=f"VISUAL_{centroid_res.tier}" if not is_cir else f"CIR_{effective_cir_mode.upper()}",
            intent_reason=(
                f"Vision crop ({crop_res.selected_label or 'FULL_IMAGE'}) -> "
                f"L2_max->L1 centroid p_top1={centroid_res.p_top1:.3f} ({centroid_res.tier})"
            ),
            weights={"w_kw": 0.0, "w_vec": 1.0},
            lexical_mode="cir_multimodal" if is_cir else "visual_only",
            lexical_badge=(
                "Dual-Track CIR (gemini-embedding-2 + ScaNN Inline Filter)"
                if response_mode == "dual_track_cir"
                else (
                    "Pure Vector CIR Baseline (Track A Only)"
                    if response_mode == "pure_vector_cir"
                    else f"Pure Visual ScaNN ({centroid_res.tier})"
                )
            ),
            ai_rank_status="NOT_APPLICABLE",
            ai_rank_model=self._settings.ranker_model,
            circuit_breaker_state=self._breaker.state,  # type: ignore[arg-type]
            cache_backend=self._cache.backend_name,  # type: ignore[arg-type]
            cache_status="BYPASSED",
            ai_calls=ai_calls,
            scann_calls=scann_calls,
            active_filters=applied_inline_filters,
            gate_enabled=True,
            alpha=alpha,
            embedding_mode="visual_ge2",
            active_embedding_model=active_emb.model_id,
            active_embedding_region=active_emb.endpoint_region,
            active_vector_column=vector_column,
            embedding_profile={
                **self._embedder.describe(),
                "active_model_id": active_emb.model_id,
                "active_endpoint_region": active_emb.endpoint_region,
                "active_vector_column": vector_column,
            },
            express_last_wake_ms=self._db.last_wake_ms,
            sql_summary=f"Planner-Safe Single-Table ScaNN ({built_sql.variant}) + <2ms Centroid Router",
        )

        return ImageCirSearchResponse(
            mode=response_mode,  # type: ignore[arg-type]
            cir_mode=effective_cir_mode,  # type: ignore[arg-type]
            modifier_text=modifier_clean,
            preset_photo_key=preset_photo_key,
            items=top_items,
            active_filter_pills=pills,
            vision_crop=VisionCropTelemetry(
                crop_applied=crop_res.crop_applied,
                detected_objects=crop_res.detected_objects,
                ignored_background_objects=crop_res.ignored_background_objects,
                selected_label=crop_res.selected_label,
                selected_score=crop_res.selected_score,
                normalized_bbox=crop_res.normalized_bbox,
                cropped_image_b64=crop_res.cropped_image_b64,
                vision_latency_ms=crop_res.vision_latency_ms,
            ),
            centroid_routing=CentroidRoutingTelemetry(
                tier=centroid_res.tier,  # type: ignore[arg-type]
                p_top1=centroid_res.p_top1,
                softmax_temperature=centroid_res.softmax_temperature,
                centroid_query_ms=centroid_res.centroid_query_ms,
                inline_filter_l1_id=inline_l1,
                inline_fallback_triggered=inline_fallback_triggered,
                top3_categories=[CentroidCandidate(**c) for c in centroid_res.top3_categories],
                category_chips=centroid_res.category_chips,
                dynamic_facets=dynamic_facets,
            ),
            track_b_extraction=TrackBExtraction(
                raw_modifier_text=track_b.raw_modifier_text,
                target_color=track_b.target_color,
                target_color_label=track_b.target_color_label,
                min_price_usd=track_b.min_price_usd,
                max_price_usd=track_b.max_price_usd,
                attributes=track_b.attributes,
                extractor=track_b.extractor,
                extractor_ms=track_b.extractor_ms,
                applied_inline_filters=applied_inline_filters,
            ),
            cutoff_telemetry=CutoffTelemetry(**cutoff_dict),
            color_price_accuracy=accuracy,
            xray=xray,
        )

    # ------------------------------------------------------------------
    # POST /api/v1/search/combo (UC-10: Ultimate Best Combo Hero Query)
    # ------------------------------------------------------------------
    async def search_combo(self, req: ComboSearchRequest) -> ComboSearchResponse:
        """Execute unified ScaNN+BM25 + OLTP Stock + Iceberg + ai.if() + ai.rank() + ai.agg_summarize()."""
        t_start = time.perf_counter()

        nq = normalize_search_query(req.query)
        decision = self._router.classify(req.query, normalized=nq, selective_gating=False, page=1)

        parsed_min_usd, parsed_max_usd = parse_usd_budget(req.query)
        eff_min_usd = req.min_price_usd if req.min_price_usd is not None else parsed_min_usd
        eff_max_usd = req.max_price_usd if req.max_price_usd is not None else parsed_max_usd
        sql_max_price = eff_max_usd if eff_max_usd is not None else 999999.99

        ai_prompt = (
            req.ai_filter_prompt.strip()
            if (req.ai_filter_prompt and req.ai_filter_prompt.strip())
            else f"Product strongly matches shopper request: {req.query}"
        )

        emb_res = await asyncio.to_thread(self._embedder.embed_text, req.query)
        vec_literal = vector_to_pg_literal(emb_res.vector)

        built = build_combo_search_sql(
            vec_literal=vec_literal,
            query_text=req.query,
            query_tsv=nq.query_tsv,
            query_trgm=nq.query_trgm,
            ai_filter_prompt=ai_prompt,
            w_kw=decision.w_kw,
            w_vec=decision.w_vec,
            max_price_usd=sql_max_price,
            min_price_usd=eff_min_usd,
            top_k=req.top_k,
            ranker_model=self._settings.ranker_model,
            lexical_mode=req.lexical_mode,
            l1_category_id=req.l1_category_id,
            candidate_pool_size=req.candidate_pool_size,
        )

        pillar = ComboPillarTelemetry(
            smart_batching_enabled=req.smart_batching,
            ai_functions_model_id=self._settings.ai_functions_model_id,
            ranker_model=self._settings.ranker_model,
        )
        degraded_stages: list[dict[str, Any]] = []
        execution_mode = "SINGLE_COMPOSITE_SQL"
        explain_summary: dict[str, Any] | None = None

        def _exec_single_composite() -> tuple[list[dict[str, Any]], float, list[str]]:
            guc_warnings: list[str] = []
            t0 = time.perf_counter()
            with self._db.read_transaction(
                scann_num_leaves=req.scann_num_leaves_to_search,
                scann_pre_reordering=req.scann_pre_reordering_num_neighbors,
                statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
                ai_function_acceleration=req.smart_batching,
                guc_warnings=guc_warnings,
            ) as cur:
                cur.execute(built.sql, built.params)
                res_rows = [dict(r) for r in cur.fetchall()]
            return res_rows, round((time.perf_counter() - t0) * 1000.0, 2), guc_warnings

        rows: list[dict[str, Any]] = []
        sql_ms = 0.0
        try:
            rows, sql_ms, guc_warnings = await asyncio.to_thread(_exec_single_composite)
            pillar.guc_warnings = guc_warnings
            # If ai.if() filtered out every single candidate, transparently relax to top RRF + Iceberg
            if not rows:
                degraded_stages.append(
                    {
                        "stage": "ai.if_zero_survivors",
                        "message": "ai.if() filtered all top candidates; running graceful fallback enrichment.",
                    }
                )
                execution_mode = "DEGRADED_FALLBACK"
                rows, fallback_ms = await self._run_combo_graceful_fallback(
                    req=req,
                    nq=nq,
                    decision=decision,
                    vec_literal=vec_literal,
                    ai_prompt=ai_prompt,
                    eff_min_usd=eff_min_usd,
                    sql_max_price=sql_max_price,
                    pillar=pillar,
                    degraded_stages=degraded_stages,
                    skip_ai_if=True,
                )
                sql_ms = round(sql_ms + fallback_ms, 2)
        except Exception as exc:
            logger.warning("Unified Combo SQL failed (%s); executing graceful stage fallback.", exc)
            execution_mode = "DEGRADED_FALLBACK"
            degraded_stages.append(
                {"stage": "single_composite_sql", "error": str(exc)}
            )
            rows, sql_ms = await self._run_combo_graceful_fallback(
                req=req,
                nq=nq,
                decision=decision,
                vec_literal=vec_literal,
                ai_prompt=ai_prompt,
                eff_min_usd=eff_min_usd,
                sql_max_price=sql_max_price,
                pillar=pillar,
                degraded_stages=degraded_stages,
                skip_ai_if=False,
            )

        if req.include_explain and execution_mode == "SINGLE_COMPOSITE_SQL":
            try:
                def _explain_combo() -> dict[str, Any]:
                    with self._db.read_transaction(
                        scann_num_leaves=req.scann_num_leaves_to_search,
                        scann_pre_reordering=req.scann_pre_reordering_num_neighbors,
                        statement_timeout_ms=60000,
                        ai_function_acceleration=req.smart_batching,
                        rollback_on_exit=True,
                    ) as cur:
                        cur.execute(f"EXPLAIN (FORMAT JSON)\n{built.sql}", built.params)
                        raw = cur.fetchone()
                        plan = list(raw.values())[0] if raw else []
                        if isinstance(plan, str):
                            plan = json.loads(plan)
                        blob = json.dumps(plan).lower()
                        return {
                            "scann_used": "scann" in blob or "idx_pv_multimodal_scann" in blob,
                            "bm25_used": "idx_pc_bm25" in blob or "bm25" in blob,
                            "iceberg_or_columnar_used": "iceberg" in blob or "columnar" in blob,
                        }

                explain_summary = await asyncio.to_thread(_explain_combo)
            except Exception as exc:
                explain_summary = {"error": str(exc)}

        session_id = uuid.uuid4().hex[:16]
        await asyncio.to_thread(
            self._cache.store_query_session,
            session_id,
            {
                "session_id": session_id,
                "mode": "text_hybrid",
                "query": req.query,
                "effective_query": req.query,
                "query_tsv": nq.query_tsv,
                "query_trgm": nq.query_trgm,
                "lexical_mode": req.lexical_mode,
                "w_kw": decision.w_kw,
                "w_vec": decision.w_vec,
                "vector_column": "multimodal_embedding",
                "embedding_mode": "unified_ge2",
                "query_vector": emb_res.vector,
                "l1_category_id": req.l1_category_id,
                "min_price_usd": eff_min_usd,
                "max_price_usd": eff_max_usd,
                "in_stock_only": True,
                "scann_num_leaves_to_search": req.scann_num_leaves_to_search,
                "scann_pre_reordering_num_neighbors": req.scann_pre_reordering_num_neighbors,
            },
        )

        items = [
            ComboProductItem(
                rank=idx + 1,
                product_id=int(r["product_id"]),
                sku_code=str(r["sku_code"]),
                title=str(r["title"]),
                brand_name=str(r.get("brand_name") or "Generic"),
                specs_short=str(r.get("specs_short") or ""),
                image_gcs_uri=str(r["image_gcs_uri"]),
                image_key=gcs_uri_to_image_key(str(r["image_gcs_uri"])),
                l1_category_id=int(r["l1_category_id"]),
                l1_category_name=str(r.get("l1_category_name") or f"Category {r['l1_category_id']}"),
                color_group=r.get("color_group"),
                fulfillment_badge=r.get("fulfillment_badge"),
                price_usd=round(float(r["price_usd"]), 2),
                original_price_usd=round(float(r["original_price_usd"]), 2),
                stock_qty=int(r["stock_qty"]),
                stock_status=str(r["stock_status"]),
                promo_badge=r.get("promo_badge"),
                flash_sale_flag=bool(r.get("flash_sale_flag", False)),
                vec_sim=round(float(r["vec_sim"]), 4) if r.get("vec_sim") is not None else None,
                bm25_score=round(float(r["bm25_score"]), 4) if r.get("bm25_score") is not None else None,
                rrf_score=round(float(r.get("rrf_score") or 0.0), 6),
                ai_if_passed=bool(r.get("ai_if_passed", True)),
                ai_rank_score=round(float(r["ai_rank_score"]), 4) if r.get("ai_rank_score") is not None else None,
                iceberg_units_30d=int(r.get("iceberg_units_30d") or 0),
                iceberg_revenue_30d_usd=round(float(r.get("iceberg_revenue_30d_usd") or 0.0), 2),
                iceberg_return_rate_12m_pct=round(float(r.get("iceberg_return_rate_12m_pct") or 0.0), 2),
                verified_review_sample_count=int(r.get("verified_review_sample_count") or 0),
                verified_review_avg_rating=round(float(r.get("verified_review_avg_rating") or 0.0), 2),
                ai_review_consensus=str(r["ai_review_consensus"]) if r.get("ai_review_consensus") else None,
            )
            for idx, r in enumerate(rows[: req.top_k])
        ]

        return ComboSearchResponse(
            query=req.query,
            ai_filter_prompt=ai_prompt,
            max_price_usd=eff_max_usd,
            smart_batching=req.smart_batching,
            execution_mode=execution_mode,  # type: ignore[arg-type]
            degraded_stages=degraded_stages,
            items=items,
            pillar_telemetry=pillar,
            query_session_id=session_id,
            intent=decision.intent,
            weights={"w_kw": decision.w_kw, "w_vec": decision.w_vec, "k": 60.0},
            intent_router_ms=decision.router_ms,
            embedding_wan_rtt_ms=emb_res.wan_rtt_ms,
            composite_sql_ms=sql_ms,
            total_backend_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
            express_last_wake_ms=self._db.last_wake_ms,
            sql_executed=built.sql,
            explain_summary=explain_summary,
        )

    async def _run_combo_graceful_fallback(
        self,
        *,
        req: ComboSearchRequest,
        nq,
        decision,
        vec_literal: str,
        ai_prompt: str,
        eff_min_usd: float | None,
        sql_max_price: float,
        pillar: ComboPillarTelemetry,
        degraded_stages: list[dict[str, Any]],
        skip_ai_if: bool = False,
    ) -> tuple[list[dict[str, Any]], float]:
        """Stepwise fallback preserving every healthy pillar if one preview AI/Iceberg stage fails."""
        t0 = time.perf_counter()

        # Stage 1: Hybrid Search + Live OLTP Stock & Budget
        hyb_built = build_hybrid_search_sql(
            lexical_mode=req.lexical_mode,
            vec_literal=vec_literal,
            query_tsv=nq.query_tsv,
            query_trgm=nq.query_trgm,
            w_kw=decision.w_kw,
            w_vec=decision.w_vec,
            vector_column="multimodal_embedding",
            rrf_k=60,
            pool_limit=req.candidate_pool_size,
            l1_category_id=req.l1_category_id,
            min_price_usd=eff_min_usd,
            max_price_usd=sql_max_price,
            in_stock_only=True,
        )

        def _fetch_base() -> list[dict[str, Any]]:
            with self._db.read_transaction(
                scann_num_leaves=req.scann_num_leaves_to_search,
                scann_pre_reordering=req.scann_pre_reordering_num_neighbors,
                statement_timeout_ms=15000,
            ) as cur:
                cur.execute(hyb_built.sql, hyb_built.params)
                return [dict(r) for r in cur.fetchall()]

        rows = await asyncio.to_thread(_fetch_base)
        for r in rows:
            r["bm25_score"] = r.get("lex_score")
            r["ai_if_passed"] = True
            r["ai_rank_score"] = None
            r["iceberg_units_30d"] = 0
            r["iceberg_revenue_30d_usd"] = 0.0
            r["iceberg_return_rate_12m_pct"] = 0.0
            r["verified_review_sample_count"] = 0
            r["verified_review_avg_rating"] = round(float(r.get("rating_avg") or 0.0), 2)
            r["ai_review_consensus"] = None

        if not rows:
            return [], round((time.perf_counter() - t0) * 1000.0, 2)

        cand_ids = [int(r["product_id"]) for r in rows]

        # Stage 2: Direct Iceberg Order Velocity (GCS Parquet)
        try:
            def _fetch_iceberg_vel() -> dict[int, dict[str, Any]]:
                with self._db.read_transaction(statement_timeout_ms=20000) as cur:
                    cur.execute(
                        """
                        SELECT
                            oh.product_id,
                            SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty ELSE 0 END)::bigint AS iceberg_units_30d,
                            ROUND(SUM(CASE WHEN oh.order_date >= (CURRENT_DATE - 30) THEN oh.qty * oh.unit_price_usd ELSE 0 END)::numeric, 2) AS iceberg_revenue_30d_usd,
                            ROUND((SUM(CASE WHEN oh.returned_flag THEN oh.qty ELSE 0 END)::numeric / NULLIF(SUM(oh.qty)::numeric, 0)) * 100.0, 2) AS iceberg_return_rate_12m_pct
                        FROM iceberg_order_history AS oh
                        WHERE oh.product_id = ANY(%s::bigint[])
                          AND oh.order_date >= (CURRENT_DATE - 365)
                        GROUP BY oh.product_id
                        """,
                        (cand_ids,),
                    )
                    return {int(r["product_id"]): dict(r) for r in cur.fetchall()}

            vel_map = await asyncio.to_thread(_fetch_iceberg_vel)
            for r in rows:
                v = vel_map.get(int(r["product_id"]))
                if v:
                    r["iceberg_units_30d"] = int(v["iceberg_units_30d"] or 0)
                    r["iceberg_revenue_30d_usd"] = float(v["iceberg_revenue_30d_usd"] or 0.0)
                    r["iceberg_return_rate_12m_pct"] = float(v["iceberg_return_rate_12m_pct"] or 0.0)
        except Exception as exc:
            pillar.direct_iceberg_status = "DEGRADED"
            degraded_stages.append({"stage": "iceberg_order_history", "error": str(exc)})

        # Stage 3: Smart-Batched ai.if()
        if skip_ai_if:
            pillar.ai_if_smart_batch_status = "RELAXED_ZERO_SURVIVORS"
        else:
            try:
                verdicts, _, guc_warnings = await asyncio.to_thread(
                    self._run_ai_if_filter_sync,
                    cand_ids,
                    ai_prompt,
                    smart_batching=req.smart_batching,
                )
                pillar.guc_warnings.extend(guc_warnings)
                filtered = [r for r in rows if verdicts.get(int(r["product_id"]), False)]
                if filtered:
                    rows = filtered
                else:
                    pillar.ai_if_smart_batch_status = "RELAXED_ZERO_SURVIVORS"
            except Exception as exc:
                pillar.ai_if_smart_batch_status = "DEGRADED"
                degraded_stages.append({"stage": "ai.if", "error": str(exc)})

        # Stage 4: ai.rank()
        top_ids = [int(r["product_id"]) for r in rows[: req.candidate_pool_size]]
        rr = await self._breaker.rerank(
            query_text=req.query, candidate_ids=top_ids, top_n=req.top_k, chaos_mode="normal"
        )
        if rr.status == "TRIGGERED" and rr.scores_by_pid:
            for r in rows:
                sc = rr.scores_by_pid.get(int(r["product_id"]))
                if sc:
                    r["ai_rank_score"] = sc["ai_rank_score"]
            rows.sort(
                key=lambda x: (
                    -(x["ai_rank_score"] if x["ai_rank_score"] is not None else -1.0),
                    -int(x["iceberg_units_30d"]),
                    -float(x["rrf_score"]),
                )
            )
        else:
            pillar.ai_rank_status = "FALLBACK_RRF"
            degraded_stages.append(
                {"stage": "ai.rank", "error": rr.fault_injected or "Reranker fallback"}
            )

        winners = rows[: req.top_k]
        winner_ids = [int(r["product_id"]) for r in winners]

        # Stage 5: Iceberg Verified Reviews + ai.agg_summarize()
        try:
            def _fetch_review_consensus() -> dict[int, dict[str, Any]]:
                with self._db.read_transaction(
                    statement_timeout_ms=self._settings.ai_functions_sql_timeout_ms,
                    ai_function_acceleration=req.smart_batching,
                ) as cur:
                    cur.execute(
                        """
                        WITH bounded AS (
                            SELECT
                                r.product_id,
                                r.rating,
                                TRIM(CONCAT_WS(': ', NULLIF(r.review_title, ''), r.review_text)) AS review_body,
                                ROW_NUMBER() OVER (PARTITION BY r.product_id ORDER BY r.review_date DESC, r.review_id DESC) AS rn
                            FROM iceberg_customer_reviews AS r
                            WHERE r.product_id = ANY(%s::bigint[])
                              AND r.verified_purchase = TRUE
                        )
                        SELECT
                            product_id,
                            COUNT(*)::int AS verified_review_sample_count,
                            ROUND(AVG(rating)::numeric, 2) AS verified_review_avg_rating,
                            ai.agg_summarize(review_body) AS ai_review_consensus
                        FROM bounded
                        WHERE rn <= 15
                        GROUP BY product_id
                        """,
                        (winner_ids,),
                    )
                    return {int(r["product_id"]): dict(r) for r in cur.fetchall()}

            rev_map = await asyncio.to_thread(_fetch_review_consensus)
            for r in winners:
                rv = rev_map.get(int(r["product_id"]))
                if rv:
                    r["verified_review_sample_count"] = int(rv["verified_review_sample_count"] or 0)
                    r["verified_review_avg_rating"] = float(rv["verified_review_avg_rating"] or 0.0)
                    r["ai_review_consensus"] = rv.get("ai_review_consensus")
        except Exception as exc:
            pillar.ai_agg_summarize_status = "DEGRADED"
            degraded_stages.append({"stage": "ai.agg_summarize", "error": str(exc)})

        return winners, round((time.perf_counter() - t0) * 1000.0, 2)
