"""Architect X-Ray Diagnostics: EXPLAIN ANALYZE, Recall@50, Flash-Sale HOT Ops & Express Telemetry.

Powers UC-11 & UC-12 directly against live AlloyDB Express PG18:
  1. `run_explain()`: Rolled-back `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` highlighting
     `Bitmap assisted vector Scan`, `idx_pc_bm25`, and Columnar / Direct Iceberg Scan.
  2. `run_recall()`: Live `evaluate_query_recall()` on Primary with strict 768-d numeric
     vector validation (zero SQL injection).
  3. `mutate_flash_sale()` / `reset_flash_sale()`: PK-only HOT update(s) strictly on
     `product_live_signals` with before/after `pg_stat_user_tables` proving `product_vectors`
     write delta = `0`.
  4. `get_express_telemetry()`: Live DB size vs 2 GB Free Tier / 20 GB cap, 400 MB Columnar
     Engine relations & memory, `attstorage='e'`, active flags, HOT stats & Express wake-up ms.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Any

from app.cache.base import CacheStore
from app.config import Settings
from app.db.alloydb import AlloyDBPool
from app.models.schemas import (
    ColumnarRelationItem,
    ExplainRequest,
    ExplainResponse,
    ExpressTelemetryResponse,
    FlashSaleRequest,
    FlashSaleResponse,
    HotUpdateAuditItem,
    RecallRequest,
    RecallResponse,
    StorageTableBreakdown,
    TableStatDelta,
    VectorStorageAuditItem,
)
from app.services.embedding.base import EmbeddingProvider
from app.services.iceberg_analytics import PRODUCT_ICEBERG_MONTHLY_SQL, RADAR_RISK_SQL
from app.services.intent_router import IntentRouter
from app.services.search_engine import (
    ALLOWED_VECTOR_COLUMNS,
    BuiltSQL,
    build_hybrid_search_sql,
    build_visual_cir_sql,
    vector_to_pg_literal,
)
from app.services.text_normalizer import normalize_search_query

logger = logging.getLogger(__name__)

# Baseline initial state for hero SKU 9843211 (Dyson V15 Detect USD)
HERO_9843211_BASELINE_USD: dict[str, Any] = {
    "product_id": 9843211,
    "price_usd": 749.00,
    "original_price_usd": 849.00,
    "promo_badge": "Best Seller",
    "stock_qty": 45,
    "stock_status": "IN_STOCK",
    "stock_factor": 1.0,
    "flash_sale_flag": False,
}

# Strict allowlist of mutable columns on product_live_signals (zero SQL injection)
_ALLOWED_FLASH_SALE_COLUMNS: frozenset[str] = frozenset(
    {
        "price_usd",
        "stock_qty",
        "stock_status",
        "stock_factor",
        "promo_badge",
        "flash_sale_flag",
    }
)


def _walk_plan_nodes(node: dict[str, Any], acc: list[dict[str, Any]]) -> None:
    acc.append(node)
    for child in node.get("Plans", []) or []:
        _walk_plan_nodes(child, acc)


def format_vector_strict(vec: list[float], expected_dim: int = 768) -> str:
    """Strictly validate finite numeric vector components before building recall SQL."""
    if len(vec) != expected_dim:
        raise ValueError(f"Expected {expected_dim}-d vector for recall audit, got {len(vec)}")
    cleaned: list[str] = []
    for x in vec:
        fx = float(x)
        if not math.isfinite(fx):
            raise ValueError("Non-finite float detected in vector.")
        cleaned.append(f"{fx:.7f}")
    return "[" + ",".join(cleaned) + "]"


class DiagnosticsService:
    """Live AlloyDB Express PG18 diagnostics, recall benchmark, HOT mutator & telemetry."""

    def __init__(
        self,
        settings: Settings,
        db: AlloyDBPool,
        cache: CacheStore,
        embedder: EmbeddingProvider,
        router: IntentRouter,
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._embedder = embedder
        self._router = router

    def _query_vector_storage_modes(self, cur) -> dict[str, str]:
        cur.execute(
            """
            SELECT c.relname, a.attname, a.attstorage
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('product_vectors', 'category_centroids')
              AND a.attname IN ('multimodal_embedding', 'image_embedding', 'centroid_embedding')
            ORDER BY c.relname, a.attname
            """
        )
        labels = {"e": "EXTERNAL", "x": "EXTENDED", "m": "MAIN", "p": "PLAIN"}
        return {
            f"{r['relname']}.{r['attname']}": f"{r['attstorage']} ({labels.get(str(r['attstorage']), str(r['attstorage']))})"
            for r in cur.fetchall()
        }

    # ------------------------------------------------------------------
    # POST /api/v1/diagnostics/explain
    # ------------------------------------------------------------------
    async def run_explain(self, req: ExplainRequest) -> ExplainResponse:
        leaves = req.scann_num_leaves_to_search
        pre = req.scann_pre_reordering_num_neighbors

        if req.target == "iceberg_analytics":
            pid = int(req.product_id or 9843211)
            built = BuiltSQL(
                sql=PRODUCT_ICEBERG_MONTHLY_SQL,
                params=[pid],
                variant="iceberg_product_analytics_columnar",
            )
        elif req.target == "iceberg_radar":
            built = BuiltSQL(
                sql=RADAR_RISK_SQL,
                params=[req.l1_category_id, req.l1_category_id, 25, 25],
                variant="iceberg_merchandising_radar_columnar",
            )
        else:
            session: dict[str, Any] | None = None
            if req.query_session_id:
                session = await asyncio.to_thread(
                    self._cache.get_query_session, req.query_session_id
                )

            if session is not None and session.get("mode") == "visual_cir":
                vec_literal = vector_to_pg_literal(session["query_vector"])
                built = build_visual_cir_sql(
                    vector_column=session.get("vector_column", "multimodal_embedding"),
                    vec_literal=vec_literal,
                    l1_category_id=(
                        req.l1_category_id
                        if req.l1_category_id is not None
                        else session.get("l1_category_id")
                    ),
                    color_group=(
                        req.color_group
                        if req.color_group is not None
                        else session.get("color_group")
                    ),
                    min_price_usd=(
                        req.min_price_usd
                        if req.min_price_usd is not None
                        else session.get("min_price_usd")
                    ),
                    max_price_usd=(
                        req.max_price_usd
                        if req.max_price_usd is not None
                        else session.get("max_price_usd")
                    ),
                    in_stock_only=req.in_stock_only or bool(session.get("in_stock_only", False)),
                    limit=80,
                )
                leaves = int(session.get("scann_num_leaves_to_search", leaves))
                pre = int(session.get("scann_pre_reordering_num_neighbors", pre))
            else:
                if session is not None and not req.query:
                    query_text = str(
                        session.get("effective_query")
                        or session.get("query")
                        or "noise cancelling wireless headphones under $200"
                    )
                    query_vec = session["query_vector"]
                    session_vc = session.get("vector_column")
                    vec_col = (
                        str(session_vc)
                        if session_vc in ALLOWED_VECTOR_COLUMNS
                        else "multimodal_embedding"
                    )
                    lex_mode = req.lexical_mode or str(session.get("lexical_mode", "bm25"))
                    l1 = req.l1_category_id if req.l1_category_id is not None else session.get("l1_category_id")
                    brand_id = req.brand_id if req.brand_id is not None else session.get("brand_id")
                    colors = req.colors or ([req.color_group] if req.color_group else session.get("colors", []))
                    min_p = req.min_price_usd if req.min_price_usd is not None else session.get("min_price_usd")
                    max_p = req.max_price_usd if req.max_price_usd is not None else session.get("max_price_usd")
                    in_stock = req.in_stock_only or bool(session.get("in_stock_only", False))
                else:
                    query_text = req.query or "noise cancelling wireless headphones under $200"
                    vec_col = "multimodal_embedding"
                    emb_res = await asyncio.to_thread(self._embedder.embed_text, query_text)
                    query_vec = emb_res.vector
                    lex_mode = req.lexical_mode or "bm25"
                    l1 = req.l1_category_id
                    brand_id = req.brand_id
                    colors = list(req.colors or [])
                    if req.color_group and req.color_group not in colors:
                        colors.append(req.color_group)
                    min_p = req.min_price_usd
                    max_p = req.max_price_usd
                    in_stock = req.in_stock_only

                nq = normalize_search_query(query_text)
                decision = self._router.classify(query_text, normalized=nq)
                built = build_hybrid_search_sql(
                    lexical_mode=lex_mode,
                    vec_literal=vector_to_pg_literal(query_vec),
                    query_tsv=nq.query_tsv,
                    query_trgm=nq.query_trgm,
                    w_kw=decision.w_kw,
                    w_vec=decision.w_vec,
                    vector_column=vec_col,
                    rrf_k=decision.rrf_k or self._settings.rrf_k,
                    pool_limit=300,
                    l1_category_id=l1,
                    brand_id=brand_id,
                    colors=colors,
                    min_price_usd=min_p,
                    max_price_usd=max_p,
                    in_stock_only=in_stock,
                )

        def _exec_explain() -> tuple[list[dict[str, Any]], dict[str, str]]:
            with self._db.read_transaction(
                scann_num_leaves=leaves,
                scann_pre_reordering=pre,
                statement_timeout_ms=25000,
                rollback_on_exit=True,
            ) as cur:
                cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)\n{built.sql}", built.params)
                raw = cur.fetchone()
                plan_json = list(raw.values())[0] if raw else []
                if isinstance(plan_json, str):
                    plan_json = json.loads(plan_json)
                storage_modes = self._query_vector_storage_modes(cur)
                return plan_json, storage_modes

        raw_plan, storage_modes = await asyncio.to_thread(_exec_explain)
        top_entry = raw_plan[0] if raw_plan else {}
        root_plan = top_entry.get("Plan", {})
        all_nodes: list[dict[str, Any]] = []
        if root_plan:
            _walk_plan_nodes(root_plan, all_nodes)

        scan_nodes: list[str] = []
        scann_used = False
        bitmap_assisted = False
        inline_filter_verified = False
        bm25_used = False
        trgm_used = False
        columnar_used = False
        iceberg_used = False
        vector_scan_node: str | None = None
        rows_removed_vec = 0
        colocated_pv_indexes = (
            "idx_pv_l1_cat",
            "idx_pv_l2_cat",
            "idx_pv_brand",
            "idx_pv_color",
            "idx_pv_is_active",
            "idx_pv_active_l1",
            "idx_pv_active_color",
        )

        for n in all_nodes:
            ntype = str(n.get("Node Type", ""))
            custom_provider = str(n.get("Custom Plan Provider", ""))
            idx_name = str(n.get("Index Name", ""))
            rel_name = str(n.get("Relation Name", ""))
            scan_method = str(n.get("Scan Method", "") or n.get("Vector Scan Method", "") or "")

            label = f"{ntype} ({custom_provider})" if custom_provider else ntype
            if idx_name and not custom_provider:
                label = f"{label} using {idx_name}"
            if rel_name and "using" not in label and "on " not in label:
                label = f"{label} on {rel_name}"
            if scan_method:
                label = f"{label} [{scan_method}]"

            node_blob = json.dumps(n).lower()
            if any(k in node_blob for k in ("scan", "scann", "vector", "bm25", "trgm", "bitmap", "columnar", "iceberg")):
                scan_nodes.append(label)

            if "idx_pc_bm25" in node_blob or "bm25" in idx_name.lower():
                bm25_used = True
            if "idx_pc_trgm" in node_blob or "trgm" in idx_name.lower():
                trgm_used = True
            if "columnar" in node_blob:
                columnar_used = True
            if "iceberg" in node_blob or rel_name.startswith("iceberg_"):
                iceberg_used = True

            if (
                "scann" in node_blob
                or "idx_pv_multimodal_scann" in node_blob
                or "idx_pv_image_scann" in node_blob
            ):
                scann_used = True
                if vector_scan_node is None:
                    vector_scan_node = label
                rows_removed_vec += int(n.get("Rows Removed by Filter", 0) or 0)
                if "bitmap assisted vector" in node_blob:
                    bitmap_assisted = True
                    inline_filter_verified = True
                elif (
                    "inline" in node_blob
                    or ("bitmap" in node_blob and rel_name == "product_vectors")
                    or (rel_name == "product_vectors" and int(n.get("Rows Removed by Filter", 0) or 0) == 0)
                ):
                    inline_filter_verified = True
            elif idx_name in colocated_pv_indexes:
                inline_filter_verified = True
                if vector_scan_node is None:
                    vector_scan_node = f"Adaptive Single-Table Pre-Filter ({label})"

        if scann_used and any("bitmap" in s.lower() for s in scan_nodes) and rows_removed_vec == 0:
            inline_filter_verified = True

        shared_hit = int(root_plan.get("Shared Hit Blocks", 0) or 0)
        shared_read = int(root_plan.get("Shared Read Blocks", 0) or 0)
        total_blocks = shared_hit + shared_read
        hit_ratio = round((shared_hit / total_blocks) * 100.0, 2) if total_blocks > 0 else 100.0

        return ExplainResponse(
            query_session_id=req.query_session_id,
            sql_variant=built.variant,
            planning_time_ms=round(float(top_entry.get("Planning Time", 0.0)), 3),
            execution_time_ms=round(float(top_entry.get("Execution Time", 0.0)), 3),
            shared_hit_blocks=shared_hit,
            shared_read_blocks=shared_read,
            buffer_hit_ratio_pct=hit_ratio,
            scann_used=scann_used,
            inline_filter_verified=inline_filter_verified,
            bitmap_assisted_vector_scan=bitmap_assisted,
            bm25_index_used=bm25_used,
            trgm_index_used=trgm_used,
            columnar_engine_used=columnar_used,
            iceberg_scan_used=iceberg_used,
            vector_scan_node=vector_scan_node,
            rows_removed_by_vector_filter=rows_removed_vec,
            scan_nodes=scan_nodes,
            vector_storage_modes=storage_modes,
            sql_text=built.sql,
            raw_plan_json=raw_plan,
        )

    # ------------------------------------------------------------------
    # POST /api/v1/diagnostics/recall (UC-12: Native evaluate_query_recall)
    # ------------------------------------------------------------------
    async def run_recall(self, req: RecallRequest) -> RecallResponse:
        query_vec: list[float] | None = None
        vec_col = req.vector_column

        if req.query_session_id:
            session = await asyncio.to_thread(
                self._cache.get_query_session, req.query_session_id
            )
            if session and session.get("query_vector"):
                query_vec = session["query_vector"]
                if session.get("vector_column") in ALLOWED_VECTOR_COLUMNS:
                    vec_col = str(session["vector_column"])

        if vec_col not in ALLOWED_VECTOR_COLUMNS:
            raise ValueError(f"Unsupported vector_column: {vec_col!r}")

        def _exec_recall() -> dict[str, Any]:
            with self._db.write_transaction(statement_timeout_ms=25000) as cur:
                if query_vec is not None:
                    vec_lit = format_vector_strict(query_vec, self._settings.embedding_dim)
                else:
                    cur.execute(
                        f"SELECT {vec_col}::text AS vec_txt FROM product_vectors WHERE is_active = TRUE ORDER BY product_id ASC LIMIT 1"
                    )
                    r = cur.fetchone()
                    if not r:
                        raise RuntimeError("No active vectors found in product_vectors for recall audit.")
                    parsed = [float(x) for x in str(r["vec_txt"]).strip("[]").split(",")]
                    vec_lit = format_vector_strict(parsed, self._settings.embedding_dim)

                eval_sql = (
                    f"SELECT product_id FROM product_vectors "
                    f"WHERE is_active = TRUE "
                    f"ORDER BY {vec_col} <=> '{vec_lit}'::vector({self._settings.embedding_dim}) "
                    f"LIMIT {int(req.top_k)}"
                )
                cfg_obj = {
                    "scann.num_leaves_to_search": int(req.num_leaves_to_search),
                    "scann.pre_reordering_num_neighbors": int(req.pre_reordering_num_neighbors),
                }
                cur.execute(
                    """
                    SELECT
                        id,
                        recall,
                        ann_execution_time,
                        ground_truth_execution_time,
                        index_type
                    FROM evaluate_query_recall(
                        %s::text,
                        %s::json,
                        ARRAY['scann']::text[]
                    )
                    """,
                    (eval_sql, json.dumps(cfg_obj)),
                )
                row = cur.fetchone()
                if not row:
                    raise RuntimeError("evaluate_query_recall() returned zero rows.")
                return {"row": dict(row), "cfg": cfg_obj}

        res = await asyncio.to_thread(_exec_recall)
        row = res["row"]
        recall = float(row["recall"])
        ann_ms = float(row["ann_execution_time"])
        gt_ms = float(row["ground_truth_execution_time"])
        speedup = round(gt_ms / ann_ms, 2) if ann_ms > 0 else None

        return RecallResponse(
            query_session_id=req.query_session_id,
            vector_column=vec_col,
            top_k=req.top_k,
            recall=round(recall, 4),
            recall_pct=round(recall * 100.0, 2),
            target_met=(recall >= 0.95),
            ann_execution_time_ms=round(ann_ms, 3),
            ground_truth_execution_time_ms=round(gt_ms, 3),
            speedup_x=speedup,
            index_type=str(row["index_type"]),
            query_time_configurations=res["cfg"],
            dba_best_practice_notice=(
                "Executes on the 10k-SKU AlloyDB Express showcase Primary because evaluate_query_recall() "
                "creates internal TEMP TABLEs. For multi-million-SKU production clusters, execute on a "
                "cloned test Primary rather than live production Primary or read-only Read Pools."
            ),
        )

    # ------------------------------------------------------------------
    # POST /api/v1/demo/flash-sale & /reset (UC-11 HOT-Update Isolation)
    # ------------------------------------------------------------------
    def _read_table_stats(self, force_flush: bool = True) -> dict[str, tuple[int, int]]:
        with self._db.read_transaction(statement_timeout_ms=5000) as cur:
            if force_flush:
                cur.execute("SAVEPOINT sp_flush")
                try:
                    cur.execute("SELECT pg_stat_force_next_flush()")
                    cur.execute("RELEASE SAVEPOINT sp_flush")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_flush")
            cur.execute("SELECT pg_stat_clear_snapshot()")
            cur.execute(
                """
                SELECT relname,
                       COALESCE(n_tup_upd, 0)::bigint AS n_tup_upd,
                       COALESCE(n_tup_hot_upd, 0)::bigint AS n_tup_hot_upd
                FROM pg_stat_user_tables
                WHERE relname IN ('product_live_signals', 'product_vectors')
                """
            )
            return {
                str(r["relname"]): (int(r["n_tup_upd"]), int(r["n_tup_hot_upd"]))
                for r in cur.fetchall()
            }

    async def mutate_flash_sale(self, req: FlashSaleRequest) -> FlashSaleResponse:
        if req.action == "stockout":
            updates: dict[str, Any] = {
                "stock_qty": 0 if req.stock_qty is None else req.stock_qty,
                "stock_status": req.stock_status or "OUT_OF_STOCK",
                "stock_factor": 0.20 if req.stock_factor is None else req.stock_factor,
                "promo_badge": req.promo_badge if req.promo_badge is not None else "Restocking Soon",
                "flash_sale_flag": False if req.flash_sale_flag is None else req.flash_sale_flag,
            }
            if req.price_usd is not None:
                updates["price_usd"] = round(float(req.price_usd), 2)
        elif req.action in ("restock_flash_sale", "flash_sale_burst"):
            updates = {
                "stock_qty": 30 if req.stock_qty is None else req.stock_qty,
                "stock_status": req.stock_status or "IN_STOCK",
                "stock_factor": 1.00 if req.stock_factor is None else req.stock_factor,
                "price_usd": round(float(req.price_usd), 2) if req.price_usd is not None else 599.00,
                "promo_badge": req.promo_badge if req.promo_badge is not None else "Flash Sale",
                "flash_sale_flag": True if req.flash_sale_flag is None else req.flash_sale_flag,
            }
        else:
            updates = {}
            for field_name in _ALLOWED_FLASH_SALE_COLUMNS:
                val = getattr(req, field_name)
                if val is not None:
                    updates[field_name] = round(float(val), 2) if field_name == "price_usd" else val
            if not updates:
                updates = {"stock_qty": 0, "stock_status": "OUT_OF_STOCK", "stock_factor": 0.20}

        # Strict column allowlist validation
        for col in updates:
            if col not in _ALLOWED_FLASH_SALE_COLUMNS:
                raise ValueError(f"Disallowed column mutation: {col!r}")

        iterations = req.burst_updates if req.action == "flash_sale_burst" else max(1, req.burst_updates)

        def _execute_isolated_update() -> tuple[
            dict[str, tuple[int, int]], dict[str, tuple[int, int]], float, dict[str, Any]
        ]:
            before = self._read_table_stats(force_flush=True)

            set_clauses = [f"{col} = %s" for col in updates.keys()]
            set_clauses.append("updated_at = now()")
            sql = (
                f"UPDATE product_live_signals SET {', '.join(set_clauses)} "
                f"WHERE product_id = %s::bigint "
                f"RETURNING product_id, price_usd, original_price_usd, promo_badge, "
                f"stock_qty, stock_status, stock_factor, flash_sale_flag, updated_at"
            )

            t0 = time.perf_counter()
            updated_row: dict[str, Any] | None = None
            with self._db.write_transaction(statement_timeout_ms=15000) as cur:
                for step in range(iterations):
                    step_updates = dict(updates)
                    if iterations > 1 and "stock_qty" in step_updates:
                        step_updates["stock_qty"] = max(1, int(step_updates["stock_qty"]) + (iterations - 1 - step) % 5)
                    params = [step_updates[col] for col in updates.keys()] + [int(req.product_id)]
                    cur.execute(sql, params)
                    row = cur.fetchone()
                    if not row:
                        raise KeyError(
                            f"product_id {req.product_id} not found in product_live_signals."
                        )
                    updated_row = dict(row)
            update_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            after = before
            for _ in range(5):
                time.sleep(0.15)
                after = self._read_table_stats(force_flush=True)
                if after.get("product_live_signals", (0, 0))[0] > before.get("product_live_signals", (0, 0))[0]:
                    break

            assert updated_row is not None
            updated_row["price_usd"] = round(float(updated_row["price_usd"]), 2)
            updated_row["original_price_usd"] = round(float(updated_row["original_price_usd"]), 2)
            updated_row["stock_factor"] = round(float(updated_row["stock_factor"]), 2)
            if hasattr(updated_row["updated_at"], "isoformat"):
                updated_row["updated_at"] = updated_row["updated_at"].isoformat()
            return before, after, update_ms, updated_row

        before, after, update_ms, updated_row = await asyncio.to_thread(_execute_isolated_update)
        epoch = await asyncio.to_thread(self._cache.bump_signals_epoch)

        pls_b = before.get("product_live_signals", (0, 0))
        pls_a = after.get("product_live_signals", (0, 0))
        pv_b = before.get("product_vectors", (0, 0))
        pv_a = after.get("product_vectors", (0, 0))

        pls_d_upd = pls_a[0] - pls_b[0]
        pls_d_hot = pls_a[1] - pls_b[1]
        pv_d_upd = pv_a[0] - pv_b[0]
        pv_d_hot = pv_a[1] - pv_b[1]

        pls_delta = TableStatDelta(
            table_name="product_live_signals",
            before_tup_upd=pls_b[0],
            after_tup_upd=pls_a[0],
            delta_tup_upd=pls_d_upd,
            before_hot_upd=pls_b[1],
            after_hot_upd=pls_a[1],
            delta_hot_upd=pls_d_hot,
            hot_ratio_pct=round((pls_d_hot / pls_d_upd) * 100.0, 1) if pls_d_upd > 0 else None,
        )
        pv_delta = TableStatDelta(
            table_name="product_vectors",
            before_tup_upd=pv_b[0],
            after_tup_upd=pv_a[0],
            delta_tup_upd=pv_d_upd,
            before_hot_upd=pv_b[1],
            after_hot_upd=pv_a[1],
            delta_hot_upd=pv_d_hot,
            hot_ratio_pct=None,
        )

        return FlashSaleResponse(
            status="OK",
            action=req.action,
            product_id=req.product_id,
            updates_executed=iterations,
            update_latency_ms=update_ms,
            hot_update_verified=(pls_delta.delta_hot_upd >= 1),
            zero_vector_churn_verified=(pv_delta.delta_tup_upd == 0),
            product_live_signals_stats=pls_delta,
            product_vectors_stats=pv_delta,
            updated_signal=updated_row,
            signals_epoch=epoch,
        )

    async def reset_flash_sale(self, product_id: int = 9843211) -> FlashSaleResponse:
        req = FlashSaleRequest(
            product_id=product_id,
            action="custom",
            price_usd=HERO_9843211_BASELINE_USD["price_usd"] if product_id == 9843211 else None,
            stock_qty=HERO_9843211_BASELINE_USD["stock_qty"] if product_id == 9843211 else 40,
            stock_status="IN_STOCK",
            stock_factor=1.0,
            promo_badge=HERO_9843211_BASELINE_USD["promo_badge"] if product_id == 9843211 else "Express 24h",
            flash_sale_flag=False,
        )
        res = await self.mutate_flash_sale(req)
        res.action = "reset_to_baseline"
        return res

    # ------------------------------------------------------------------
    # GET /api/v1/diagnostics/express-telemetry (UC-11, UC-12)
    # ------------------------------------------------------------------
    async def get_express_telemetry(self) -> ExpressTelemetryResponse:
        def _collect() -> dict[str, Any]:
            t0 = time.perf_counter()
            with self._db.read_transaction(statement_timeout_ms=10000) as cur:
                # 1. Operational DB footprint vs 2 GB Free Tier & 20 GB Express cap
                cur.execute(
                    """
                    SELECT
                        current_database() AS database_name,
                        pg_database_size(current_database())::bigint AS db_size_bytes,
                        ROUND(pg_database_size(current_database()) / (1024.0 * 1024.0), 2) AS db_size_mb,
                        pg_size_pretty(pg_database_size(current_database())) AS db_size_pretty,
                        ROUND((pg_database_size(current_database()) / (2.0 * 1024 * 1024 * 1024)) * 100.0, 2) AS pct_of_2gb_free_tier,
                        ROUND((pg_database_size(current_database()) / (20.0 * 1024 * 1024 * 1024)) * 100.0, 2) AS pct_of_20gb_express_cap,
                        CASE
                            WHEN pg_database_size(current_database()) < (400::bigint * 1024 * 1024) THEN 'OPTIMAL (< 400 MB target)'
                            WHEN pg_database_size(current_database()) < (2::bigint * 1024 * 1024 * 1024) THEN 'WITHIN_FREE_TIER (< 2 GB)'
                            ELSE 'MONITOR_EXPRESS_20GB_CAP'
                        END AS storage_budget_status
                    """
                )
                footprint = dict(cur.fetchone() or {})

                # 2. Per-table storage breakdown (0 B local disk proof for Iceberg tables)
                cur.execute(
                    """
                    SELECT
                        c.relname AS relation_name,
                        am.amname AS access_method,
                        COALESCE(pg_total_relation_size(c.oid), 0)::bigint AS total_bytes,
                        ROUND(COALESCE(pg_total_relation_size(c.oid), 0) / (1024.0 * 1024.0), 2) AS total_mb,
                        pg_size_pretty(COALESCE(pg_total_relation_size(c.oid), 0)) AS total_pretty,
                        pg_size_pretty(COALESCE(pg_relation_size(c.oid), 0)) AS heap_pretty,
                        pg_size_pretty(COALESCE(pg_indexes_size(c.oid), 0)) AS indexes_pretty,
                        c.reltuples::bigint AS est_rows
                    FROM pg_class AS c
                    JOIN pg_namespace AS n ON n.oid = c.relnamespace
                    LEFT JOIN pg_am AS am ON am.oid = c.relam
                    WHERE n.nspname = 'public'
                      AND c.relkind IN ('r', 'p')
                      AND c.relname IN (
                          'brand_dictionary', 'product_catalog', 'product_vectors',
                          'product_live_signals', 'category_centroids', 'intent_router_terms',
                          'intent_router_policies', 'iceberg_order_history', 'iceberg_customer_reviews'
                      )
                    ORDER BY COALESCE(pg_total_relation_size(c.oid), 0) DESC, c.relname ASC
                    """
                )
                tables = [dict(r) for r in cur.fetchall()]

                # 3. Active AlloyDB Express flags
                cur.execute(
                    """
                    SELECT name, setting
                    FROM pg_settings
                    WHERE name IN (
                        'google_columnar_engine.enabled',
                        'google_columnar_engine.enable_iceberg_reads',
                        'google_columnar_engine.memory_size_in_mb',
                        'google_ml_integration.enable_model_support',
                        'google_ml_integration.enable_ai_query_engine',
                        'google_ml_integration.enable_ai_function_acceleration',
                        'google_ml_integration.enable_preview_ai_functions',
                        'scann.enable_inline_filtering',
                        'max_connections'
                    )
                    ORDER BY name
                    """
                )
                flags = {str(r["name"]): str(r["setting"]) for r in cur.fetchall()}

                # 3a. Installed PostgreSQL extensions (built-in pg_trgm, ScaNN, AI, BM25)
                extensions: dict[str, str] = {}
                cur.execute("SAVEPOINT sp_ext_audit")
                try:
                    cur.execute(
                        """
                        SELECT extname, extversion
                        FROM pg_extension
                        WHERE extname IN (
                            'pg_trgm', 'vector', 'alloydb_scann',
                            'google_ml_integration', 'pg_textsearch'
                        )
                        ORDER BY extname
                        """
                    )
                    extensions = {str(r["extname"]): str(r["extversion"]) for r in cur.fetchall()}
                    cur.execute("RELEASE SAVEPOINT sp_ext_audit")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_ext_audit")

                # 3b. Columnar Engine memory & cached relations (defensively guarded)
                col_mem = None
                cur.execute("SAVEPOINT sp_col_mem")
                try:
                    cur.execute("SELECT google_columnar_engine_memory_available() AS avail")
                    cm = cur.fetchone()
                    col_mem = cm["avail"] if cm else None
                    cur.execute("RELEASE SAVEPOINT sp_col_mem")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_col_mem")

                col_relations: list[dict[str, Any]] = []
                cur.execute("SAVEPOINT sp_col_rel")
                try:
                    cur.execute(
                        """
                        SELECT database_name, schema_name, relation_name, status,
                               total_block_count, invalid_block_count, invalid_percentage
                        FROM g_columnar_relations
                        ORDER BY schema_name, relation_name
                        """
                    )
                    col_relations = [dict(r) for r in cur.fetchall()]
                    cur.execute("RELEASE SAVEPOINT sp_col_rel")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_col_rel")

                # 4. HOT-update isolation stats
                cur.execute(
                    """
                    SELECT
                        s.relname AS table_name,
                        c.reloptions AS storage_options,
                        (SELECT COUNT(*)::int FROM pg_indexes i WHERE i.schemaname = 'public' AND i.tablename = s.relname) AS index_count,
                        COALESCE(s.n_live_tup, 0)::bigint AS n_live_tup,
                        COALESCE(s.n_dead_tup, 0)::bigint AS n_dead_tup,
                        COALESCE(s.n_tup_ins, 0)::bigint AS n_tup_ins,
                        COALESCE(s.n_tup_upd, 0)::bigint AS n_tup_upd,
                        COALESCE(s.n_tup_hot_upd, 0)::bigint AS n_tup_hot_upd,
                        CASE
                            WHEN s.n_tup_upd > 0 THEN ROUND((s.n_tup_hot_upd::numeric / s.n_tup_upd::numeric) * 100.0, 2)
                            ELSE NULL
                        END AS hot_update_ratio_pct
                    FROM pg_stat_user_tables AS s
                    JOIN pg_class AS c ON c.oid = s.relid
                    WHERE s.relname IN ('product_live_signals', 'product_vectors', 'product_catalog')
                    ORDER BY s.relname
                    """
                )
                hot_stats = [dict(r) for r in cur.fetchall()]

                # 5. Vector STORAGE EXTERNAL (attstorage = 'e') guardrail audit
                cur.execute(
                    """
                    SELECT
                        c.relname AS table_name,
                        a.attname AS column_name,
                        a.attstorage::text AS attstorage,
                        CASE a.attstorage
                            WHEN 'e' THEN 'PASS (STORAGE EXTERNAL)'
                            WHEN 'x' THEN 'CHECK (EXTENDED)'
                            WHEN 'm' THEN 'FAIL (MAIN)'
                            WHEN 'p' THEN 'FAIL (PLAIN)'
                            ELSE a.attstorage::text
                        END AS storage_status
                    FROM pg_attribute AS a
                    JOIN pg_class AS c ON c.oid = a.attrelid
                    JOIN pg_namespace AS n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname IN ('product_vectors', 'category_centroids')
                      AND a.attname IN ('multimodal_embedding', 'image_embedding', 'centroid_embedding')
                    ORDER BY c.relname, a.attname
                    """
                )
                vec_audit = [dict(r) for r in cur.fetchall()]

                # 6. Active connections snapshot vs 200 Express cap
                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE backend_type = 'client backend')::int AS client_connections,
                        COUNT(*) FILTER (WHERE backend_type = 'client backend' AND state = 'active')::int AS active_client_queries,
                        COUNT(*) FILTER (WHERE backend_type = 'client backend' AND state = 'idle')::int AS idle_client_connections,
                        current_setting('max_connections')::int AS max_connections
                    FROM pg_stat_activity
                    """
                )
                conns = dict(cur.fetchone() or {})

            return {
                "footprint": footprint,
                "tables": tables,
                "flags": flags,
                "extensions": extensions,
                "col_mem": col_mem,
                "col_relations": col_relations,
                "hot_stats": hot_stats,
                "vec_audit": vec_audit,
                "conns": conns,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        data = await asyncio.to_thread(_collect)
        fp = data["footprint"]
        vec_items = [VectorStorageAuditItem(**v) for v in data["vec_audit"]]
        all_ext = bool(vec_items) and all(v.attstorage == "e" for v in vec_items)
        col_cap_mb = int(data["flags"].get("google_columnar_engine.memory_size_in_mb", 400) or 400)

        return ExpressTelemetryResponse(
            database_name=str(fp.get("database_name") or self._settings.alloydb_db_name),
            db_size_bytes=int(fp.get("db_size_bytes") or 0),
            db_size_mb=round(float(fp.get("db_size_mb") or 0.0), 2),
            db_size_pretty=str(fp.get("db_size_pretty") or "0 bytes"),
            pct_of_2gb_free_tier=round(float(fp.get("pct_of_2gb_free_tier") or 0.0), 2),
            pct_of_20gb_express_cap=round(float(fp.get("pct_of_20gb_express_cap") or 0.0), 2),
            storage_budget_status=str(fp.get("storage_budget_status") or "UNKNOWN"),
            table_storage=[
                StorageTableBreakdown(
                    relation_name=str(t["relation_name"]),
                    access_method=str(t["access_method"]) if t.get("access_method") else None,
                    total_bytes=int(t["total_bytes"]),
                    total_mb=round(float(t["total_mb"]), 2),
                    total_pretty=str(t["total_pretty"]),
                    heap_pretty=str(t["heap_pretty"]),
                    indexes_pretty=str(t["indexes_pretty"]),
                    est_rows=max(0, int(t["est_rows"] or 0)),
                )
                for t in data["tables"]
            ],
            columnar_engine_cap_mb=col_cap_mb,
            columnar_memory_available=data["col_mem"],
            columnar_relations=[
                ColumnarRelationItem(
                    database_name=str(cr["database_name"]),
                    schema_name=str(cr["schema_name"]),
                    relation_name=str(cr["relation_name"]),
                    status=str(cr["status"]),
                    total_block_count=int(cr.get("total_block_count") or 0),
                    invalid_block_count=int(cr.get("invalid_block_count") or 0),
                    invalid_percentage=round(float(cr.get("invalid_percentage") or 0.0), 2),
                )
                for cr in data["col_relations"]
            ],
            active_flags=data["flags"],
            active_extensions=data["extensions"],
            vector_index_label="ScaNN SQ8 (Multimodal + Visual)",
            vector_storage_audit=vec_items,
            all_vectors_external=all_ext,
            hot_update_audit=[
                HotUpdateAuditItem(
                    table_name=str(h["table_name"]),
                    storage_options=list(h.get("storage_options") or []),
                    index_count=int(h["index_count"]),
                    n_live_tup=int(h["n_live_tup"]),
                    n_dead_tup=int(h["n_dead_tup"]),
                    n_tup_ins=int(h["n_tup_ins"]),
                    n_tup_upd=int(h["n_tup_upd"]),
                    n_tup_hot_upd=int(h["n_tup_hot_upd"]),
                    hot_update_ratio_pct=(
                        round(float(h["hot_update_ratio_pct"]), 2)
                        if h.get("hot_update_ratio_pct") is not None
                        else None
                    ),
                )
                for h in data["hot_stats"]
            ],
            connections=data["conns"],
            express_lifecycle=self._db.get_express_telemetry(),
            cache_backend=self._cache.backend_name,
            sql_latency_ms=float(data["elapsed_ms"]),
        )
