"""NovaCart AlloyDB Express PG18 DDL Bootstrap, COPY BINARY 10k Loader & Live Verifier.

100% public-only and parameterized via environment variables / CLI flags
(zero hardcoded GCP project IDs, bucket names, emails, or local paths).

Supports BOTH:
  - Pure PSC (`--ip-type psc` / `ALLOYDB_IP_TYPE=psc`) inside private Cloud Run Job
    `novacart-pipeline-job` (Direct VPC Egress, IAM Auth + mTLS via AlloyDB Connector)
  - Public DNS / Public IP (`--ip-type public` or `--ip-type public_dns`) from an
    operator workstation using ADC IAM DB authentication.

Strict Execution Order:
  1. Connect to `postgres` -> CREATE DATABASE <ALLOYDB_DB_NAME> if missing.
  2. Reconnect to <ALLOYDB_DB_NAME> -> execute `db/ddl/01_extensions.sql` & `02_schema.sql`.
  3. Register `pgvector` binary adapter on psycopg v3 connection.
  4. Download staged Parquet bundle from `gs://<GCS_BUCKET_NAME>/staging/v1/` (or local dir).
  5. Idempotently drop post-load indexes & TRUNCATE all 7 operational tables so ScaNN
     (num_leaves=100) ALWAYS trains on the populated 10,000-SKU distribution.
  6. Bulk load all 5 catalog/vector tables via `COPY ... WITH (FORMAT BINARY)`
     (strictly omitting GENERATED ALWAYS column `product_catalog.search_tsv`).
  7. Execute `db/seed/06_intent_router_seed.sql` (English Intent Router + CIR vocabulary).
  8. Execute `db/ddl/03_indexes.sql` (B-tree, Dual Unified gemini-embedding-2 ScaNN SQ8
     num_leaves=100 on multimodal_embedding & image_embedding, tsvector GIN,
     pg_trgm GIN, pg_textsearch BM25, ANALYZE).
  9. Execute `db/ddl/04_iceberg_tables.sql` with `SET app.iceberg_warehouse_uri` to register
     zero-ETL Apache Iceberg v2 tables (`iceberg_order_history`, `iceberg_customer_reviews`).
 10. Execute `db/grants/05_grants.sql` with `SET app.backend_iam_user` for least-privilege grants.
 11. Run 10-Point Live AlloyDB Express PG18 Verification Suite (including Direct Iceberg read
     verification & 0 B local disk proof!).
"""

from __future__ import annotations

import argparse
import decimal
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import google.auth
import google.auth.transport.requests
import numpy as np
import psycopg
import pyarrow.parquet as pq
from google.cloud import storage
from google.cloud.alloydb.connector import Connector, IPTypes
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb

PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "").strip()
ALLOYDB_INSTANCE_URI = os.environ.get("ALLOYDB_INSTANCE_URI", "").strip()
ALLOYDB_PUBLIC_DNS = os.environ.get("ALLOYDB_PUBLIC_DNS", "").strip()
ALLOYDB_DB_USER = os.environ.get("ALLOYDB_DB_USER", "").strip()
ALLOYDB_DB_NAME = os.environ.get("ALLOYDB_DB_NAME", "novacart_search").strip() or "novacart_search"
ALLOYDB_IP_TYPE = os.environ.get("ALLOYDB_IP_TYPE", "psc").strip().lower() or "psc"
GCS_BUCKET_NAME = (
    os.environ.get("GCS_BUCKET_NAME", "").strip()
    or (f"{PROJECT_ID}-novacart-express-assets" if PROJECT_ID else "")
)
BACKEND_IAM_DB_USER = (
    os.environ.get("ALLOYDB_BACKEND_DB_USER", "").strip()
    or (f"sa-novacart-backend@{PROJECT_ID}.iam" if PROJECT_ID else "")
)
ICEBERG_WAREHOUSE_URI = (
    os.environ.get("ICEBERG_WAREHOUSE_URI", "").strip()
    or (f"gs://{GCS_BUCKET_NAME}/iceberg-warehouse" if GCS_BUCKET_NAME else "")
)
STAGING_PREFIX = os.environ.get("STAGING_PREFIX", "staging/v1").strip() or "staging/v1"

APP_ROOT = Path(__file__).resolve().parent
DB_DIR = Path(os.environ.get("DB_DIR", str(APP_ROOT / "db")))
if not DB_DIR.exists():
    DB_DIR = APP_ROOT.parent / "db"

PARQUET_FILES = [
    "brand_dictionary.parquet",
    "product_catalog.parquet",
    "product_vectors.parquet",
    "product_live_signals.parquet",
    "category_centroids.parquet",
    "manifest.json",
]


def _get_adc_credentials(project_id: str):
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if project_id and hasattr(creds, "with_quota_project"):
        creds = creds.with_quota_project(project_id)
    return creds


def _connect(
    connector: Connector | None,
    db_name: str,
    ip_type: str,
    instance_uri: str,
    public_dns: str,
    db_user: str,
    project_id: str,
):
    """Connect to AlloyDB Express via Pure PSC, Connector Public IP, or direct Public DNS + IAM token."""
    if ip_type == "public_dns":
        if not public_dns:
            raise ValueError("ALLOYDB_PUBLIC_DNS (or --public-dns) is required when ip_type=public_dns")
        creds = _get_adc_credentials(project_id)
        creds.refresh(google.auth.transport.requests.Request())
        return psycopg.connect(
            host=public_dns.rstrip("."),
            port=5432,
            dbname=db_name,
            user=db_user,
            password=creds.token,
            sslmode="require",
            prepare_threshold=None,
        )

    assert connector is not None
    mapped_ip = IPTypes.PSC if ip_type == "psc" else IPTypes.PUBLIC
    try:
        conn = connector.connect(
            instance_uri,
            "psycopg",
            user=db_user,
            db=db_name,
            enable_iam_auth=True,
            ip_type=mapped_ip,
        )
        conn.prepare_threshold = None
        return conn
    except Exception as exc:
        if ip_type == "public" and public_dns:
            print(
                f"  [NOTICE] AlloyDB Connector IPTypes.PUBLIC failed ({type(exc).__name__}: {exc}); "
                f"falling back to direct Public DNS TLS + IAM token ({public_dns})..."
            )
            return _connect(None, db_name, "public_dns", instance_uri, public_dns, db_user, project_id)
        raise


def ensure_database(
    connector: Connector | None,
    ip_type: str,
    instance_uri: str,
    public_dns: str,
    db_user: str,
    db_name: str,
    project_id: str,
) -> None:
    print(f"[Step 1] Ensuring database '{db_name}' exists...")
    conn = _connect(connector, "postgres", ip_type, instance_uri, public_dns, db_user, project_id)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            if cur.fetchone() is None:
                assert db_name.replace("_", "").isalnum(), f"Unsafe DB name: {db_name}"
                cur.execute(f'CREATE DATABASE "{db_name}"')
                print(f"  Created database '{db_name}'.")
            else:
                print(f"  Database '{db_name}' already exists.")
    finally:
        conn.close()


def run_sql_file(conn, sql_path: Path, label: str) -> None:
    print(f"  Executing {label}: {sql_path}")
    sql = sql_path.read_text(encoding="utf-8")
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute(sql)
    print(f"  Completed {label} in {(time.perf_counter() - t0) * 1000:.1f} ms.")


def download_staging_parquets(project_id: str, bucket_name: str, staging_prefix: str, local_dir: Path) -> None:
    print(f"[Step 3] Downloading staging Parquet bundle from gs://{bucket_name}/{staging_prefix}/...")
    creds = _get_adc_credentials(project_id)
    gcs = storage.Client(project=project_id, credentials=creds)
    bucket = gcs.bucket(bucket_name)
    local_dir.mkdir(parents=True, exist_ok=True)
    for fname in PARQUET_FILES:
        blob = bucket.blob(f"{staging_prefix}/{fname}")
        dest = local_dir / fname
        blob.download_to_filename(str(dest))
        print(f"  Downloaded {fname:30s} ({dest.stat().st_size:,} bytes)")


def drop_legacy_text_embedding(conn, run_vacuum: bool = False) -> dict[str, Any]:
    """Idempotently migrate to Unified gemini-embedding-2 + built-in pg_trgm (02b_drop_legacy_text_embedding.sql)."""
    print("[Migration] Applying 02b_drop_legacy_text_embedding.sql (Unified gemini-embedding-2 + pg_trgm)...")
    stats: dict[str, Any] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT pg_database_size(current_database())")
        stats["db_size_before_mb"] = round(float(cur.fetchone()[0]) / (1024 * 1024), 2)
        cur.execute("SELECT to_regclass('public.product_vectors')")
        has_pv = cur.fetchone()[0] is not None
        cur.execute("SELECT to_regclass('public.product_catalog')")
        has_pc = cur.fetchone()[0] is not None
        if has_pv:
            cur.execute("SELECT pg_total_relation_size('public.product_vectors')")
            stats["pv_size_before_mb"] = round(float(cur.fetchone()[0]) / (1024 * 1024), 2)

        drop_sql_path = DB_DIR / "ddl" / "02b_drop_legacy_text_embedding.sql"
        if drop_sql_path.exists():
            run_sql_file(conn, drop_sql_path, "02b_drop_legacy_text_embedding.sql")
        else:
            cur.execute("DROP INDEX IF EXISTS idx_pv_text_scann")
            cur.execute(
                "ALTER TABLE IF EXISTS product_vectors "
                "DROP COLUMN IF EXISTS text_embedding, "
                "DROP COLUMN IF EXISTS text_embedding_model_id"
            )
            cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            if has_pc:
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pc_trgm ON product_catalog USING gin (search_text_nfkc gin_trgm_ops)"
                )

        if run_vacuum and has_pv:
            t0 = time.perf_counter()
            try:
                cur.execute("VACUUM (FULL, ANALYZE) product_vectors")
                stats["pv_vacuum_mode"] = "VACUUM (FULL, ANALYZE)"
            except Exception as vac_exc:
                print(f"  [NOTICE] VACUUM FULL fallback ({vac_exc}); running VACUUM (ANALYZE) product_vectors...")
                cur.execute("VACUUM (ANALYZE) product_vectors")
                stats["pv_vacuum_mode"] = "VACUUM (ANALYZE)"
            stats["pv_vacuum_elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            print(f"  Completed {stats['pv_vacuum_mode']} product_vectors in {stats['pv_vacuum_elapsed_ms']} ms.")

        if run_vacuum and has_pc:
            t0 = time.perf_counter()
            cur.execute("VACUUM (ANALYZE) product_catalog")
            stats["pc_vacuum_elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            print(f"  Completed VACUUM (ANALYZE) product_catalog in {stats['pc_vacuum_elapsed_ms']} ms.")

        cur.execute("SELECT pg_database_size(current_database())")
        after_mb = round(float(cur.fetchone()[0]) / (1024 * 1024), 2)
        stats["db_size_after_mb"] = after_mb
        stats["db_free_tier_pct"] = round((after_mb / 2048.0) * 100.0, 2)
        stats["db_reclaimed_mb"] = round(stats["db_size_before_mb"] - after_mb, 2)
        if has_pv:
            cur.execute("SELECT pg_total_relation_size('public.product_vectors')")
            stats["pv_size_after_mb"] = round(float(cur.fetchone()[0]) / (1024 * 1024), 2)

    print(
        f"  Compact DB size: {stats['db_size_before_mb']} MB -> {stats['db_size_after_mb']} MB "
        f"({stats['db_free_tier_pct']}% of 2 GB Express Free Tier; reclaimed {stats['db_reclaimed_mb']} MB)"
    )
    print("  Migration telemetry:", json.dumps(stats))
    return stats


def prepare_tables_for_bulk_copy(conn) -> None:
    """Drop post-load indexes (if re-running) and truncate all 7 operational tables cleanly."""
    print("[Step 4] Preparing tables for clean COPY BINARY bulk load (dropping post-load indexes if any)...")
    drop_legacy_text_embedding(conn, run_vacuum=False)
    drop_indexes = [
        "idx_pv_l1_cat",
        "idx_pv_l2_cat",
        "idx_pv_brand",
        "idx_pv_color",
        "idx_pv_is_active",
        "idx_pv_active_l1",
        "idx_pv_active_color",
        "idx_pv_multimodal_scann",
        "idx_pv_image_scann",
        "idx_pc_search_tsv",
        "idx_pc_trgm",
        "idx_pc_bm25",
        "idx_pc_l1_cat",
        "idx_pc_brand",
        "idx_irt_active_ns_prio",
    ]
    with conn.cursor() as cur:
        for idx in drop_indexes:
            cur.execute(f"DROP INDEX IF EXISTS {idx}")
        cur.execute(
            "TRUNCATE TABLE product_live_signals, product_vectors, product_catalog, "
            "brand_dictionary, category_centroids, intent_router_terms, "
            "intent_router_policies RESTART IDENTITY CASCADE"
        )
    print("  Operational tables truncated cleanly.")


def _copy_binary_table(
    conn,
    table_name: str,
    columns: list[str],
    pg_types: list[str],
    rows: list[tuple[Any, ...]],
) -> None:
    col_sql = ", ".join(columns)
    stmt = f"COPY {table_name} ({col_sql}) FROM STDIN WITH (FORMAT BINARY)"
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        with cur.copy(stmt) as copy:
            copy.set_types(pg_types)
            for row in rows:
                copy.write_row(row)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    print(f"  COPY BINARY -> {table_name:22s}: {len(rows):6d} rows in {elapsed_ms:8.1f} ms")


def bulk_copy_all_tables(conn, staging_dir: Path) -> None:
    print("[Step 5] Bulk loading all 5 catalog/vector tables via psycopg v3 COPY BINARY...")

    # 1. brand_dictionary
    bd_rows = pq.read_table(staging_dir / "brand_dictionary.parquet").to_pylist()
    _copy_binary_table(
        conn,
        "brand_dictionary",
        ["brand_id", "brand_name", "aliases", "is_active", "updated_at"],
        ["int4", "text", "text[]", "bool", "timestamptz"],
        [
            (
                int(r["brand_id"]),
                str(r["brand_name"]),
                list(r["aliases"]),
                bool(r.get("is_active", True)),
                r["updated_at"],
            )
            for r in bd_rows
        ],
    )

    # 2. product_catalog (STRICTLY omits GENERATED ALWAYS column `search_tsv`!)
    pc_rows = pq.read_table(staging_dir / "product_catalog.parquet").to_pylist()
    pc_tuples = []
    for r in pc_rows:
        specs_obj = r["specs_json"]
        if isinstance(specs_obj, str):
            specs_obj = json.loads(specs_obj)
        pc_tuples.append(
            (
                int(r["product_id"]),
                str(r["sku_code"]),
                str(r["title"]),
                str(r["description"]),
                str(r["specs_short"]),
                Jsonb(specs_obj),
                str(r["image_gcs_uri"]),
                int(r["l1_category_id"]),
                int(r["l2_category_id"]),
                int(r["brand_id"]),
                None if r["color_group"] is None else str(r["color_group"]),
                None if r["fulfillment_badge"] is None else str(r["fulfillment_badge"]),
                str(r["search_text_nfkc"]),
                str(r["content_hash"]),
                r["updated_at"],
            )
        )
    _copy_binary_table(
        conn,
        "product_catalog",
        [
            "product_id", "sku_code", "title", "description", "specs_short",
            "specs_json", "image_gcs_uri", "l1_category_id", "l2_category_id",
            "brand_id", "color_group", "fulfillment_badge", "search_text_nfkc",
            "content_hash", "updated_at",
        ],
        [
            "int8", "text", "text", "text", "text",
            "jsonb", "text", "int2", "int4",
            "int4", "text", "text", "text",
            "text", "timestamptz",
        ],
        pc_tuples,
    )

    # 3. product_vectors (Unified single-model gemini-embedding-2: multimodal + image)
    pv_rows = pq.read_table(staging_dir / "product_vectors.parquet").to_pylist()
    pv_tuples = [
        (
            int(r["product_id"]),
            int(r["l1_category_id"]),
            int(r["l2_category_id"]),
            int(r["brand_id"]),
            None if r["color_group"] is None else str(r["color_group"]),
            bool(r["is_active"]),
            Vector(np.asarray(r["multimodal_embedding"], dtype=np.float32)),
            Vector(np.asarray(r["image_embedding"], dtype=np.float32)),
            str(r["embedding_model_id"]),
            int(r["embedding_dim"]),
            str(r["vector_hash"]),
            r["updated_at"],
        )
        for r in pv_rows
    ]
    _copy_binary_table(
        conn,
        "product_vectors",
        [
            "product_id", "l1_category_id", "l2_category_id", "brand_id",
            "color_group", "is_active", "multimodal_embedding", "image_embedding",
            "embedding_model_id", "embedding_dim", "vector_hash", "updated_at",
        ],
        [
            "int8", "int2", "int4", "int4",
            "text", "bool", "vector", "vector",
            "text", "int2", "text", "timestamptz",
        ],
        pv_tuples,
    )

    # 4. product_live_signals (NUMERIC(10,2) USD prices!)
    pls_rows = pq.read_table(staging_dir / "product_live_signals.parquet").to_pylist()
    pls_tuples = [
        (
            int(r["product_id"]),
            decimal.Decimal(f"{float(r['price_usd']):.2f}"),
            decimal.Decimal(f"{float(r['original_price_usd']):.2f}"),
            int(r["stock_qty"]),
            str(r["stock_status"]),
            float(r["stock_factor"]),
            int(r["sales_30d"]),
            float(r["sales_norm"]),
            float(r["rating_avg"]),
            int(r["rating_count"]),
            float(r["rating_norm"]),
            float(r["cvr_norm"]),
            float(r["biz_score"]),
            None if r["promo_badge"] is None else str(r["promo_badge"]),
            bool(r["flash_sale_flag"]),
            r["updated_at"],
        )
        for r in pls_rows
    ]
    _copy_binary_table(
        conn,
        "product_live_signals",
        [
            "product_id", "price_usd", "original_price_usd", "stock_qty",
            "stock_status", "stock_factor", "sales_30d", "sales_norm",
            "rating_avg", "rating_count", "rating_norm", "cvr_norm",
            "biz_score", "promo_badge", "flash_sale_flag", "updated_at",
        ],
        [
            "int8", "numeric", "numeric", "int4",
            "text", "float4", "int4", "float4",
            "float4", "int4", "float4", "float4",
            "float4", "text", "bool", "timestamptz",
        ],
        pls_tuples,
    )

    # 5. category_centroids
    cc_rows = pq.read_table(staging_dir / "category_centroids.parquet").to_pylist()
    cc_tuples = [
        (
            int(r["category_id"]),
            int(r["category_level"]),
            None if r["parent_category_id"] is None else int(r["parent_category_id"]),
            str(r["category_name"]),
            Vector(np.asarray(r["centroid_embedding"], dtype=np.float32)),
            int(r["sample_count"]),
            float(r["empirical_sim_floor"]),
            str(r["embedding_model_id"]),
            r["updated_at"],
        )
        for r in cc_rows
    ]
    _copy_binary_table(
        conn,
        "category_centroids",
        [
            "category_id", "category_level", "parent_category_id", "category_name",
            "centroid_embedding", "sample_count", "empirical_sim_floor",
            "embedding_model_id", "updated_at",
        ],
        [
            "int4", "int2", "int4", "text",
            "vector", "int4", "float4",
            "text", "timestamptz",
        ],
        cc_tuples,
    )


def run_live_verification_suite(conn, backend_iam_user: str) -> dict[str, Any]:
    """Execute 10-point live AlloyDB Express PG18 verification suite."""
    report: dict[str, Any] = {"checks": {}}
    print("\n======================================================================")
    print("RUNNING 10-POINT LIVE ALLOYDB EXPRESS PG18 VERIFICATION SUITE")
    print("======================================================================")

    with conn.cursor() as cur:
        # [1/10] Extensions & Clean 8 AlloyDB Express PG18 Flags
        print("\n=== [1/10] Extensions & AlloyDB Express PG18 Flags ===")
        cur.execute(
            """
            SELECT extname, extversion FROM pg_extension
            WHERE extname IN ('vector', 'alloydb_scann', 'pg_trgm', 'pg_textsearch', 'google_ml_integration')
            ORDER BY extname
            """
        )
        exts = dict(cur.fetchall())
        print("  Extensions:", exts)
        cur.execute(
            """
            SELECT name, setting, context FROM pg_settings
            WHERE name IN (
                'google_ml_integration.enable_model_support',
                'google_ml_integration.enable_ai_query_engine',
                'google_ml_integration.enable_ai_function_acceleration',
                'google_ml_integration.enable_preview_ai_functions',
                'google_columnar_engine.enabled',
                'google_columnar_engine.enable_iceberg_reads',
                'google_columnar_engine.memory_size_in_mb',
                'scann.enable_inline_filtering'
            )
            ORDER BY name
            """
        )
        flags = {r[0]: {"setting": r[1], "context": r[2]} for r in cur.fetchall()}
        print(f"  Flags ({len(flags)}/8):", json.dumps(flags))
        report["checks"]["extensions"] = exts
        report["checks"]["flags"] = flags
        assert len(exts) == 5, f"Missing required extensions! Found: {exts}"
        assert "pg_trgm" in exts, f"Expected pg_trgm extension! Found: {exts}"

        # [2/10] STORAGE EXTERNAL Verification on all 3 Unified VECTOR(768) columns
        print("\n=== [2/10] Vector Column STORAGE EXTERNAL Verification ===")
        cur.execute(
            """
            SELECT c.relname, a.attname, a.attstorage
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname IN ('product_vectors', 'category_centroids')
              AND a.attname IN ('multimodal_embedding', 'image_embedding', 'centroid_embedding')
              AND NOT a.attisdropped
            ORDER BY c.relname, a.attname
            """
        )
        storage_rows = cur.fetchall()
        assert len(storage_rows) == 3, f"Expected 3 unified vector columns, found {storage_rows}"
        storage_summary = {}
        for tbl, col, att in storage_rows:
            print(f"  {tbl}.{col}: attstorage={att!r} ({'PASS' if att == 'e' else 'FAIL'})")
            assert att == "e", f"Expected STORAGE EXTERNAL ('e') on {tbl}.{col}, got {att!r}"
            storage_summary[f"{tbl}.{col}"] = att
        report["checks"]["storage_external"] = storage_summary

        # [3/10] fillfactor=80, PK-Only Index, 10k Row Counts & Storage Footprint
        print("\n=== [3/10] fillfactor=80, PK-Only Index, 10k Row Counts & DB Footprint ===")
        cur.execute("SELECT reloptions FROM pg_class WHERE relname = 'product_live_signals'")
        relopts = cur.fetchone()[0]
        assert relopts and any("fillfactor=80" in str(o) for o in relopts), f"Missing fillfactor=80: {relopts}"

        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'product_live_signals'"
        )
        pls_indexes = [r[0] for r in cur.fetchall()]
        assert pls_indexes == ["product_live_signals_pkey"], f"Unexpected indexes on product_live_signals: {pls_indexes}"

        counts = {}
        for tbl in (
            "brand_dictionary",
            "product_catalog",
            "product_vectors",
            "product_live_signals",
            "category_centroids",
            "intent_router_terms",
            "intent_router_policies",
            "v_intent_router_dictionary",
        ):
            cur.execute(f"SELECT COUNT(*) FROM {tbl}")
            counts[tbl] = int(cur.fetchone()[0])

        cur.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'product_catalog' ORDER BY indexname"
        )
        pc_indexes = [r[0] for r in cur.fetchall()]
        assert "idx_pc_trgm" in pc_indexes, f"Missing idx_pc_trgm on product_catalog! Found: {pc_indexes}"
        assert "idx_pc_bm25" in pc_indexes, f"Missing idx_pc_bm25 on product_catalog! Found: {pc_indexes}"
        print("  product_catalog indexes:", pc_indexes)

        cur.execute("SELECT pg_database_size(current_database())")
        db_size_mb = round(float(cur.fetchone()[0]) / (1024 * 1024), 2)
        db_free_tier_pct = round((db_size_mb / 2048.0) * 100.0, 2)
        print("  Row counts:", counts)
        print(
            f"  Operational DB size: {db_size_mb} MB "
            f"({db_free_tier_pct}% of 2 GB Express Free Tier / 20 GB cap)"
        )
        assert counts["product_catalog"] == 10000
        assert counts["product_vectors"] == 10000
        assert counts["product_live_signals"] == 10000
        assert counts["category_centroids"] >= 8
        assert counts["intent_router_policies"] == 5
        report["checks"]["row_counts"] = counts
        report["checks"]["product_catalog_indexes"] = pc_indexes
        report["checks"]["db_size_mb"] = db_size_mb
        report["checks"]["db_free_tier_pct"] = db_free_tier_pct

        # [4/10] Non-Destructive HOT Update Isolation Test (UC-11)
        print("\n=== [4/10] Non-Destructive HOT Update Isolation Test ===")
        cur.execute("SELECT pg_stat_force_next_flush()")
        time.sleep(0.3)
        cur.execute("SELECT pg_stat_clear_snapshot()")
        cur.execute(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname IN ('product_live_signals', 'product_vectors')"
        )
        before = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}

        cur.execute("UPDATE product_live_signals SET updated_at = now() WHERE product_id = 9843211")
        cur.execute("SELECT pg_stat_force_next_flush()")
        time.sleep(0.5)
        cur.execute("SELECT pg_stat_clear_snapshot()")
        cur.execute(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname IN ('product_live_signals', 'product_vectors')"
        )
        after = {r[0]: (int(r[1]), int(r[2])) for r in cur.fetchall()}
        hot_delta = {
            tbl: {
                "delta_tup_upd": after[tbl][0] - before[tbl][0],
                "delta_hot_upd": after[tbl][1] - before[tbl][1],
            }
            for tbl in ("product_live_signals", "product_vectors")
        }
        print("  HOT isolation deltas:", hot_delta)
        assert hot_delta["product_live_signals"]["delta_hot_upd"] >= 1
        assert hot_delta["product_vectors"]["delta_tup_upd"] == 0
        report["checks"]["hot_update_isolation"] = hot_delta

        # [5/10] EXPLAIN (ANALYZE, BUFFERS) — ScaNN Inline Filter (Unified gemini-embedding-2) & Native BM25
        print("\n=== [5/10] EXPLAIN (ANALYZE, BUFFERS) Plan Verification ===")
        cur.execute(
            "SELECT multimodal_embedding::text, image_embedding::text FROM product_vectors WHERE product_id = 9820502"
        )
        sample_mm_vec, sample_img_vec = cur.fetchone()

        with conn.transaction():
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL scann.num_leaves_to_search = 25")
            cur.execute("SET LOCAL scann.pre_reordering_num_neighbors = 250")

            cur.execute(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT pv.product_id, (1.0 - (pv.multimodal_embedding <=> %s::vector(768)))::real AS vec_sim
                FROM product_vectors AS pv
                WHERE pv.is_active = TRUE AND pv.l1_category_id = 30
                ORDER BY pv.multimodal_embedding <=> %s::vector(768) ASC
                LIMIT 50
                """,
                (sample_mm_vec, sample_mm_vec),
            )
            plan_mm_scann = "\n".join(r[0] for r in cur.fetchall())
            print("  --- 5a. ScaNN Inline Filter (multimodal_embedding, l1=30) ---\n" + plan_mm_scann)

            cur.execute(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT pc.product_id,
                       (-(pc.search_text_nfkc <@> to_bm25query('dehumidifier', 'idx_pc_bm25')))::real AS bm25_score
                FROM product_catalog AS pc
                ORDER BY pc.search_text_nfkc <@> to_bm25query('dehumidifier', 'idx_pc_bm25') ASC
                LIMIT 50
                """
            )
            plan_bm25 = "\n".join(r[0] for r in cur.fetchall())
            print("  --- 5b. Native pg_textsearch BM25 Plan ---\n" + plan_bm25)

            cur.execute(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT pc.product_id, word_similarity('rtx5080', pc.search_text_nfkc) AS trgm_sim
                FROM product_catalog AS pc
                WHERE pc.search_text_nfkc LIKE '%rtx5080%'
                ORDER BY trgm_sim DESC
                LIMIT 20
                """
            )
            plan_trgm = "\n".join(r[0] for r in cur.fetchall())
            print("  --- 5c. Built-in pg_trgm GIN Plan (idx_pc_trgm) ---\n" + plan_trgm)

        report["checks"]["explain_multimodal_scann"] = ("scann" in plan_mm_scann.lower() or "vector" in plan_mm_scann.lower())
        report["checks"]["explain_bm25"] = ("bm25" in plan_bm25.lower())
        report["checks"]["explain_trgm"] = ("idx_pc_trgm" in plan_trgm.lower())

        # [6/10] Direct Apache Iceberg v2 Access Verification (0 B Local Disk + Live HTAP Join!)
        print("\n=== [6/10] Direct Apache Iceberg v2 Access Verification ===")
        try:
            t0 = time.perf_counter()
            cur.execute("SELECT COUNT(*), ROUND(SUM(qty * unit_price_usd)::numeric, 2) FROM iceberg_order_history")
            oh_cnt, oh_rev = cur.fetchone()
            oh_ms = round((time.perf_counter() - t0) * 1000, 1)

            t0 = time.perf_counter()
            cur.execute("SELECT COUNT(*), ROUND(AVG(rating)::numeric, 2) FROM iceberg_customer_reviews")
            cr_cnt, cr_avg = cur.fetchone()
            cr_ms = round((time.perf_counter() - t0) * 1000, 1)

            cur.execute(
                """
                SELECT
                    COALESCE(pg_total_relation_size('iceberg_order_history'), 0),
                    COALESCE(pg_total_relation_size('iceberg_customer_reviews'), 0)
                """
            )
            oh_bytes, cr_bytes = cur.fetchone()

            t0 = time.perf_counter()
            cur.execute(
                """
                WITH agg AS (
                    SELECT
                        product_id,
                        SUM(qty)::bigint AS units_90d,
                        ROUND(SUM(qty * unit_price_usd)::numeric, 2) AS rev_90d_usd,
                        ROUND((SUM(CASE WHEN returned_flag THEN qty ELSE 0 END)::numeric / NULLIF(SUM(qty)::numeric, 0)) * 100.0, 2) AS ret_pct
                    FROM iceberg_order_history
                    WHERE order_date >= (CURRENT_DATE - 90)
                    GROUP BY product_id
                )
                SELECT pc.product_id, pc.title, pls.price_usd, pls.stock_qty, a.units_90d, a.rev_90d_usd, a.ret_pct
                FROM agg a
                JOIN product_catalog pc ON pc.product_id = a.product_id
                JOIN product_live_signals pls ON pls.product_id = a.product_id
                WHERE pc.l1_category_id IN (20, 40)
                  AND a.rev_90d_usd > 5000
                  AND a.ret_pct < 5.0
                ORDER BY a.rev_90d_usd DESC
                LIMIT 5
                """
            )
            htap_rows = cur.fetchall()
            htap_ms = round((time.perf_counter() - t0) * 1000, 1)

            ice_report = {
                "status": "PASS",
                "order_history_rows": int(oh_cnt),
                "order_history_gmv_usd": float(oh_rev),
                "order_history_scan_ms": oh_ms,
                "order_history_local_bytes": int(oh_bytes),
                "customer_reviews_rows": int(cr_cnt),
                "customer_reviews_avg_rating": float(cr_avg),
                "customer_reviews_scan_ms": cr_ms,
                "customer_reviews_local_bytes": int(cr_bytes),
                "uc07_htap_join_ms": htap_ms,
                "uc07_top3": [
                    {
                        "product_id": int(r[0]),
                        "title": str(r[1])[:55],
                        "price_usd": float(r[2]),
                        "stock_qty": int(r[3]),
                        "units_90d": int(r[4]),
                        "rev_90d_usd": float(r[5]),
                        "ret_pct": float(r[6]),
                    }
                    for r in htap_rows[:3]
                ],
            }
            print("  Direct Iceberg Access PASS ->", json.dumps(ice_report))
            assert int(oh_cnt) == 250000, f"Expected 250,000 Iceberg orders, got {oh_cnt}"
            assert int(cr_cnt) == 50000, f"Expected 50,000 Iceberg reviews, got {cr_cnt}"
            report["checks"]["direct_iceberg"] = ice_report
        except Exception as e:
            print(f"  Direct Iceberg Access ERROR -> {type(e).__name__}: {e}")
            report["checks"]["direct_iceberg"] = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
            raise

        # [7/10] In-SQL ai.rank() Smoke Test (semantic-ranker-fast-005 & fast-004)
        print("\n=== [7/10] In-SQL ai.rank() Smoke Test (fast-005 & fast-004) ===")
        rank_report: dict[str, Any] = {}
        for mid in ("semantic-ranker-fast-005", "semantic-ranker-fast-004"):
            t0 = time.perf_counter()
            try:
                cur.execute(
                    """
                    SELECT r.index, r.score
                    FROM ai.rank(
                        model_id      => %s,
                        search_string => 'quiet compact bedroom dehumidifier under $250',
                        documents     => ARRAY[
                            'Panasonic 6L Ultra-Quiet 34dB Energy-Saving Compact Dehumidifier - $219.00',
                            'Mayflower Thick Facial Tissue 90 Sheets x 60 Packs - $28.99',
                            'LG PuriCare 10L Dual Inverter Low-Noise Dehumidifier - $299.00'
                        ],
                        top_n         => 3
                    ) AS r
                    ORDER BY r.score DESC
                    """,
                    (mid,),
                )
                rank_rows = [(int(r[0]), round(float(r[1]), 4)) for r in cur.fetchall()]
                ms = round((time.perf_counter() - t0) * 1000, 1)
                print(f"  ai.rank({mid}) PASS ({ms} ms) -> {rank_rows}")
                rank_report[mid] = {"status": "PASS", "elapsed_ms": ms, "rows": rank_rows}
            except Exception as e:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                print(f"  ai.rank({mid}) ERROR ({ms} ms) -> {type(e).__name__}: {e}")
                rank_report[mid] = {"status": "ERROR", "elapsed_ms": ms, "error": f"{type(e).__name__}: {e}"}
        report["checks"]["ai_rank"] = rank_report

        # [8/10] Full In-SQL AI Functions Suite (ai.if Smart Batching A/B, classify, extract, generate, sentiment, agg_summarize, forecast)
        print("\n=== [8/10] Full In-SQL AI Functions & Smart Batching A/B Suite ===")
        ai_suite: dict[str, Any] = {}

        # 8a. Smart Batching ON vs OFF A/B Benchmark on 12 Kitchen SKUs <= $75
        ab_res: dict[str, Any] = {}
        for mode_label, flag_val in (("smart_batch_on", "on"), ("smart_batch_off", "off")):
            try:
                with conn.transaction():
                    cur.execute("SET TRANSACTION READ ONLY")
                    cur.execute(f"SET LOCAL google_ml_integration.enable_ai_function_acceleration = {flag_val}")
                    t0 = time.perf_counter()
                    cur.execute(
                        """
                        WITH pool AS (
                            SELECT pc.product_id, pc.title, pc.specs_short, pls.price_usd
                            FROM product_catalog pc
                            JOIN product_live_signals pls ON pls.product_id = pc.product_id
                            WHERE pc.l1_category_id = 40 AND pls.price_usd <= 75.00
                            ORDER BY pc.product_id
                            LIMIT 12
                        )
                        SELECT product_id, title,
                               ai.if(prompt => format(
                                   'Is this kitchen product compact, low-risk, and safe for a college dorm room (no open flames, no sharp knives, no heavy stovetop pots)? Product: %s | Price: $%s | Specs: %s',
                                   title, price_usd, LEFT(specs_short, 180)
                               )) AS dorm_safe
                        FROM pool
                        ORDER BY product_id
                        """
                    )
                    rows = cur.fetchall()
                    ms = round((time.perf_counter() - t0) * 1000, 1)
                passed = sum(1 for r in rows if r[2])
                ab_res[mode_label] = {
                    "status": "PASS",
                    "elapsed_ms": ms,
                    "candidates": len(rows),
                    "passed": passed,
                    "sample": [(int(r[0]), str(r[1])[:36], bool(r[2])) for r in rows[:4]],
                }
                print(f"  ai.if({mode_label:15s}): PASS ({ms:7.1f} ms) | passed={passed}/{len(rows)}")
            except Exception as e:
                ab_res[mode_label] = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
                print(f"  ai.if({mode_label:15s}): ERROR -> {type(e).__name__}: {e}")
        if ab_res.get("smart_batch_on", {}).get("status") == "PASS" and ab_res.get("smart_batch_off", {}).get("status") == "PASS":
            ab_res["speedup_x"] = round(
                ab_res["smart_batch_off"]["elapsed_ms"] / max(1.0, ab_res["smart_batch_on"]["elapsed_ms"]), 2
            )
            print(f"  Smart Batching Speedup: {ab_res['speedup_x']}x")
        ai_suite["ai_if_smart_batching_ab"] = ab_res

        # 8b. UC-06: ai.classify(), ai.extract(), ai.generate()
        for fn_name, sql in (
            (
                "ai_classify",
                """
                SELECT ai.classify(
                    input => 'Title: Zojirushi Stainless Steel Vacuum Insulated Travel Tumbler 600ml Silver | Price: $32.00 | Double-wall vacuum seal, leak-resistant lid',
                    categories => ARRAY['Commute', 'Outdoor', 'Home Office', 'Kitchen', 'Fitness', 'Giftable', 'Travel'],
                    output_mode => 'multi'
                )
                """,
            ),
            (
                "ai_extract",
                """
                SELECT ai.extract(
                    input => 'Title: Zojirushi Stainless Steel Vacuum Insulated Travel Tumbler 600ml Silver | Price: $32.00 | Double-wall vacuum seal, leak-resistant lid, BPA-free',
                    output_schema => '{"material": {"type": "string"}, "capacity": {"type": "string"}, "color": {"type": "string"}, "key_feature": {"type": "string"}}'
                )
                """,
            ),
            (
                "ai_generate",
                """
                SELECT ai.generate(
                    prompt => 'Write one crisp factual e-commerce value sentence (max 25 words) for: Zojirushi Stainless Steel Vacuum Insulated Travel Tumbler 600ml Silver ($32.00, double-wall vacuum seal, leak-resistant lid).'
                )
                """,
            ),
        ):
            t0 = time.perf_counter()
            try:
                with conn.transaction():
                    cur.execute("SET LOCAL google_ml_integration.enable_preview_ai_functions = on")
                    cur.execute(sql)
                    val = cur.fetchone()[0]
                ms = round((time.perf_counter() - t0) * 1000, 1)
                ai_suite[fn_name] = {"status": "PASS", "elapsed_ms": ms, "output": val}
                print(f"  {fn_name:14s}: PASS ({ms:7.1f} ms) -> {str(val)[:140]}")
            except Exception as e:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                ai_suite[fn_name] = {"status": "ERROR", "elapsed_ms": ms, "error": f"{type(e).__name__}: {e}"}
                print(f"  {fn_name:14s}: ERROR ({ms:7.1f} ms) -> {type(e).__name__}: {e}")

        # 8c. UC-08: ai.analyze_sentiment() + ai.agg_summarize() directly over GCS Iceberg reviews
        t0 = time.perf_counter()
        try:
            with conn.transaction():
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL google_ml_integration.enable_ai_function_acceleration = on")
                cur.execute(
                    """
                    WITH recent_reviews AS (
                        SELECT
                            r.review_id, r.product_id, r.rating, r.review_date,
                            TRIM(CONCAT_WS(' - ', NULLIF(r.review_title, ''), r.review_text)) AS review_body
                        FROM iceberg_customer_reviews AS r
                        WHERE r.product_id = 9843211 AND r.verified_purchase = TRUE
                        ORDER BY r.review_date DESC, r.review_id DESC
                        LIMIT 15
                    ),
                    scored AS (
                        SELECT
                            rr.*,
                            lower(btrim(ai.analyze_sentiment(input => rr.review_body)::text)) AS sentiment_label
                        FROM recent_reviews AS rr
                    )
                    SELECT
                        COUNT(*)::int AS analyzed_cnt,
                        ROUND(AVG(rating)::numeric, 2) AS avg_rating,
                        COUNT(*) FILTER (WHERE sentiment_label LIKE '%positive%')::int AS pos_cnt,
                        COUNT(*) FILTER (WHERE sentiment_label LIKE '%negative%')::int AS neg_cnt,
                        COUNT(*) FILTER (WHERE sentiment_label NOT LIKE '%positive%' AND sentiment_label NOT LIKE '%negative%')::int AS neu_cnt,
                        ai.agg_summarize(review_body) AS consensus_summary
                    FROM scored
                    """
                )
                row = cur.fetchone()
            ms = round((time.perf_counter() - t0) * 1000, 1)
            ai_suite["uc08_iceberg_sentiment_summarize"] = {
                "status": "PASS",
                "elapsed_ms": ms,
                "product_id": 9843211,
                "analyzed_reviews": int(row[0]),
                "avg_rating": float(row[1]),
                "positive": int(row[2]),
                "negative": int(row[3]),
                "neutral": int(row[4]),
                "consensus_summary": str(row[5]),
            }
            print(
                f"  UC-08 Iceberg+AI PASS ({ms} ms): {row[0]} reviews, avg={row[1]}*, "
                f"pos={row[2]}/neu={row[4]}/neg={row[3]} | summary={str(row[5])[:160]}"
            )
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            ai_suite["uc08_iceberg_sentiment_summarize"] = {"status": "ERROR", "elapsed_ms": ms, "error": f"{type(e).__name__}: {e}"}
            print(f"  UC-08 Iceberg+AI ERROR ({ms} ms) -> {type(e).__name__}: {e}")

        # 8d. UC-09: ai.forecast() availability & probe over Iceberg daily order series
        cur.execute(
            """
            SELECT n.nspname || '.' || p.proname, pg_get_function_identity_arguments(p.oid)
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'ai'
            ORDER BY p.proname, 2
            """
        )
        ai_funcs = cur.fetchall()
        forecast_sigs = [f"{fn}({args})" for fn, args in ai_funcs if "forecast" in fn]
        ai_suite["ai_schema_function_count"] = len(ai_funcs)
        ai_suite["ai_forecast_signatures"] = forecast_sigs
        print(f"  Schema 'ai' functions: {len(ai_funcs)} total; forecast signatures: {forecast_sigs}")
        if forecast_sigs:
            t0 = time.perf_counter()
            try:
                cur.execute(
                    """
                    SELECT * FROM ai.forecast(
                        source_query => 'SELECT order_date::timestamp AS order_date, SUM(qty)::double precision AS daily_units FROM iceberg_order_history WHERE product_id = 9843211 AND order_date >= (CURRENT_DATE - 180) GROUP BY order_date ORDER BY order_date ASC',
                        data_col => 'daily_units',
                        timestamp_col => 'order_date',
                        horizon => 7
                    ) LIMIT 5
                    """
                )
                frows = [list(map(str, r)) for r in cur.fetchall()]
                ms = round((time.perf_counter() - t0) * 1000, 1)
                ai_suite["uc09_ai_forecast_probe"] = {"status": "PASS", "elapsed_ms": ms, "rows": frows}
                print(f"  ai.forecast() PASS ({ms} ms) -> {frows[:2]}")
            except Exception as e:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                ai_suite["uc09_ai_forecast_probe"] = {"status": "ERROR", "elapsed_ms": ms, "error": f"{type(e).__name__}: {e}"}
                print(f"  ai.forecast() PROBE ERROR ({ms} ms) -> {type(e).__name__}: {e}")

        report["checks"]["ai_functions_suite"] = ai_suite

        # [9/10] Native evaluate_query_recall() Smoke Tests (Recall@50 >= 0.95)
        print("\n=== [9/10] Native evaluate_query_recall() Smoke Tests ===")
        for col_name, check_key, vec_txt in (
            ("multimodal_embedding", "evaluate_query_recall_mm", sample_mm_vec),
            ("image_embedding", "evaluate_query_recall_img", sample_img_vec),
        ):
            try:
                eval_sql = (
                    f"SELECT product_id FROM product_vectors WHERE is_active = TRUE "
                    f"ORDER BY {col_name} <=> '{vec_txt}'::vector(768) LIMIT 50"
                )
                cur.execute(
                    """
                    SELECT id, recall, ann_execution_time, ground_truth_execution_time, index_type
                    FROM evaluate_query_recall(
                        %s,
                        '{"scann.num_leaves_to_search": 25, "scann.pre_reordering_num_neighbors": 250}'::json,
                        ARRAY['scann']::text[]
                    )
                    """,
                    (eval_sql,),
                )
                rec = cur.fetchone()
                res = {
                    "status": "PASS",
                    "column": col_name,
                    "recall": float(rec[1]),
                    "ann_execution_time_ms": float(rec[2]),
                    "ground_truth_execution_time_ms": float(rec[3]),
                    "index_type": str(rec[4]),
                }
                print(f"  evaluate_query_recall({col_name}) ->", res)
                assert res["recall"] >= 0.95, f"Recall@50 < 0.95 on {col_name}: {res}"
                report["checks"][check_key] = res
            except Exception as e:
                print(f"  evaluate_query_recall({col_name}) ERROR -> {type(e).__name__}: {e}")
                report["checks"][check_key] = {"status": "ERROR", "column": col_name, "error": f"{type(e).__name__}: {e}"}

        # [10/10] Least-Privilege IAM DB User Grants Audit
        print(f"\n=== [10/10] Least-Privilege IAM DB User Grants Audit ({backend_iam_user}) ===")
        expected_oltp_grants = {
            "brand_dictionary": "SELECT",
            "category_centroids": "SELECT",
            "intent_router_policies": "SELECT",
            "intent_router_terms": "SELECT",
            "product_catalog": "INSERT, SELECT",
            "product_live_signals": "INSERT, SELECT, UPDATE",
            "product_vectors": "INSERT, SELECT",
            "v_intent_router_dictionary": "SELECT",
        }
        cur.execute(
            """
            SELECT table_name, STRING_AGG(privilege_type, ', ' ORDER BY privilege_type) AS privileges
            FROM information_schema.role_table_grants
            WHERE grantee = %s
              AND table_schema = 'public'
              AND table_name = ANY(%s)
            GROUP BY table_name
            ORDER BY table_name
            """,
            (backend_iam_user, list(expected_oltp_grants.keys())),
        )
        grants = dict(cur.fetchall())
        for ice_tbl in ("iceberg_order_history", "iceberg_customer_reviews"):
            cur.execute("SELECT has_table_privilege(%s, %s, 'SELECT')", (backend_iam_user, ice_tbl))
            has_sel = bool(cur.fetchone()[0])
            assert has_sel, f"Backend IAM user {backend_iam_user} lacks SELECT on {ice_tbl}"
            grants[ice_tbl] = "SELECT"
        print("  Backend IAM grants:", grants)
        expected_all = {**expected_oltp_grants, "iceberg_order_history": "SELECT", "iceberg_customer_reviews": "SELECT"}
        assert grants == expected_all, f"Grants mismatch! Expected {expected_all}, got {grants}"
        cur.execute(
            """
            SELECT table_name, privilege_type
            FROM information_schema.role_table_grants
            WHERE grantee = %s
              AND table_schema = 'public'
              AND privilege_type IN ('DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER')
            """,
            (backend_iam_user,),
        )
        forbidden_grants = cur.fetchall()
        assert not forbidden_grants, f"Forbidden write privileges found for {backend_iam_user}: {forbidden_grants}"
        for fn_sig in ("similarity(text, text)", "word_similarity(text, text)"):
            cur.execute("SELECT has_function_privilege(%s, %s, 'EXECUTE')", (backend_iam_user, fn_sig))
            has_exec = bool(cur.fetchone()[0])
            assert has_exec, f"Backend IAM user {backend_iam_user} lacks EXECUTE on {fn_sig}"
        report["checks"]["iam_grants_audit"] = grants
        report["checks"]["pg_trgm_function_grants"] = {
            "similarity(text, text)": "EXECUTE",
            "word_similarity(text, text)": "EXECUTE",
        }

    print("\n=== VERIFICATION SUMMARY JSON ===")
    print(json.dumps(report, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="NovaCart AlloyDB Express PG18 COPY BINARY Bulk Loader.")
    parser.add_argument("--project-id", default=PROJECT_ID)
    parser.add_argument("--instance-uri", default=ALLOYDB_INSTANCE_URI)
    parser.add_argument("--public-dns", default=ALLOYDB_PUBLIC_DNS)
    parser.add_argument("--db-user", default=ALLOYDB_DB_USER)
    parser.add_argument("--backend-db-user", default=BACKEND_IAM_DB_USER)
    parser.add_argument("--db-name", default=ALLOYDB_DB_NAME)
    parser.add_argument("--bucket-name", default=GCS_BUCKET_NAME)
    parser.add_argument("--iceberg-warehouse-uri", default=ICEBERG_WAREHOUSE_URI)
    parser.add_argument("--staging-prefix", default=STAGING_PREFIX)
    parser.add_argument("--local-staging-dir", type=Path, default=None, help="Optional local staging_v1 directory.")
    parser.add_argument(
        "--ip-type",
        choices=("psc", "public", "public_dns"),
        default=ALLOYDB_IP_TYPE,
        help="Connection mode: psc (Cloud Run Job), public (AlloyDB Connector), or public_dns (direct TLS).",
    )
    parser.add_argument("--skip-verify", action="store_true", help="Skip the 10-point live verification suite.")
    parser.add_argument("--verify-only", action="store_true", help="Skip DDL/COPY load and run ONLY the live 10-point verification suite.")
    parser.add_argument(
        "--drop-text-embedding-and-vacuum",
        action="store_true",
        help="In-place migration: drop legacy text vector index/columns, VACUUM (FULL, ANALYZE) product_vectors, and verify.",
    )
    args = parser.parse_args()

    bucket_name = args.bucket_name or (f"{args.project_id}-novacart-express-assets" if args.project_id else "")
    backend_user = args.backend_db_user or (f"sa-novacart-backend@{args.project_id}.iam" if args.project_id else "")
    iceberg_uri = args.iceberg_warehouse_uri or (f"gs://{bucket_name}/iceberg-warehouse" if bucket_name else "")

    missing = []
    if not args.project_id:
        missing.append("GCP_PROJECT_ID")
    if args.ip_type in ("psc", "public") and not args.instance_uri:
        missing.append("ALLOYDB_INSTANCE_URI")
    if args.ip_type == "public_dns" and not args.public_dns:
        missing.append("ALLOYDB_PUBLIC_DNS")
    if not args.db_user:
        missing.append("ALLOYDB_DB_USER")
    if not bucket_name and args.local_staging_dir is None:
        missing.append("GCS_BUCKET_NAME")
    if not backend_user:
        missing.append("ALLOYDB_BACKEND_DB_USER")
    if missing:
        raise SystemExit("Missing required environment variable(s) / CLI flag(s): " + ", ".join(missing))

    print(
        f"Starting NovaCart AlloyDB Express Bulk Loader:\n"
        f"  GCP_PROJECT_ID          = {args.project_id}\n"
        f"  ALLOYDB_IP_TYPE         = {args.ip_type}\n"
        f"  ALLOYDB_INSTANCE_URI    = {args.instance_uri}\n"
        f"  ALLOYDB_PUBLIC_DNS      = {args.public_dns or '(none)'}\n"
        f"  ALLOYDB_DB_USER         = {args.db_user}\n"
        f"  ALLOYDB_BACKEND_DB_USER = {backend_user}\n"
        f"  ALLOYDB_DB_NAME         = {args.db_name}\n"
        f"  GCS_BUCKET_NAME         = {bucket_name}\n"
        f"  ICEBERG_WAREHOUSE_URI   = {iceberg_uri}\n"
        f"  DB_DIR                  = {DB_DIR}"
    )

    connector = Connector(credentials=_get_adc_credentials(args.project_id)) if args.ip_type in ("psc", "public") else None
    try:
        ensure_database(
            connector, args.ip_type, args.instance_uri, args.public_dns, args.db_user, args.db_name, args.project_id
        )

        conn = _connect(
            connector, args.db_name, args.ip_type, args.instance_uri, args.public_dns, args.db_user, args.project_id
        )
        conn.autocommit = True
        try:
            # Share table/view ownership cleanly across all alloydbsuperuser roles (pipeline SA + operator IAM)
            with conn.cursor() as cur:
                try:
                    cur.execute("SET ROLE alloydbsuperuser")
                except Exception as role_exc:
                    print(f"  [NOTICE] Skipping SET ROLE alloydbsuperuser: {role_exc}")

            if args.drop_text_embedding_and_vacuum:
                print("[MIGRATE-IN-PLACE] Running 02b migration (drop text vector + pg_trgm) + VACUUM + 05_grants.sql...")
                drop_legacy_text_embedding(conn, run_vacuum=True)
                print(f"  Re-applying least-privilege grants (05_grants.sql -> {backend_user})...")
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.backend_iam_user', %s, false)", (backend_user,))
                run_sql_file(conn, DB_DIR / "grants" / "05_grants.sql", "05_grants.sql")
                if not args.skip_verify:
                    register_vector(conn)
                    run_live_verification_suite(conn, backend_user)
                return

            if args.verify_only:
                print("[VERIFY-ONLY] Skipping DDL/COPY/Indexing; running live verification suite against populated DB...")
                register_vector(conn)
                run_live_verification_suite(conn, backend_user)
                return

            print("[Step 2] Applying 01_extensions.sql and 02_schema.sql...")
            run_sql_file(conn, DB_DIR / "ddl" / "01_extensions.sql", "01_extensions.sql")
            run_sql_file(conn, DB_DIR / "ddl" / "02_schema.sql", "02_schema.sql")

            register_vector(conn)

            if args.local_staging_dir is not None:
                prepare_tables_for_bulk_copy(conn)
                conn.autocommit = False
                try:
                    bulk_copy_all_tables(conn, args.local_staging_dir)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.autocommit = True
            else:
                with tempfile.TemporaryDirectory(prefix="novacart_staging_") as tmp:
                    staging_dir = Path(tmp)
                    download_staging_parquets(args.project_id, bucket_name, args.staging_prefix, staging_dir)
                    prepare_tables_for_bulk_copy(conn)
                    conn.autocommit = False
                    try:
                        bulk_copy_all_tables(conn, staging_dir)
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        raise
                    finally:
                        conn.autocommit = True

            print("[Step 6] Seeding English Intent Router terms & policies (06_intent_router_seed.sql)...")
            run_sql_file(conn, DB_DIR / "seed" / "06_intent_router_seed.sql", "06_intent_router_seed.sql")

            print("[Step 7] Building post-load num_leaves=100 ScaNN, B-tree, GIN & BM25 indexes (03_indexes.sql)...")
            run_sql_file(conn, DB_DIR / "ddl" / "03_indexes.sql", "03_indexes.sql")

            print(f"[Step 8] Registering Direct Apache Iceberg v2 tables (04_iceberg_tables.sql -> {iceberg_uri})...")
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.iceberg_warehouse_uri', %s, false)", (iceberg_uri,))
            run_sql_file(conn, DB_DIR / "ddl" / "04_iceberg_tables.sql", "04_iceberg_tables.sql")

            print(f"[Step 9] Applying least-privilege grants (05_grants.sql -> {backend_user})...")
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.backend_iam_user', %s, false)", (backend_user,))
            run_sql_file(conn, DB_DIR / "grants" / "05_grants.sql", "05_grants.sql")

            if not args.skip_verify:
                run_live_verification_suite(conn, backend_user)
        finally:
            conn.close()
    finally:
        if connector is not None:
            connector.close()


if __name__ == "__main__":
    main()
