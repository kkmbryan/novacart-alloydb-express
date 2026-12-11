-- =============================================================================
-- NovaCart | Phase 2A — AlloyDB Express Telemetry, Storage Cap, Columnar
--                       Engine & HOT-Update Isolation Diagnostics
-- =============================================================================
-- Covers:  UC-07 (0 B local disk proof for Iceberg tables + 400 MB Columnar
--          Engine telemetry), UC-11 (HOT-update ratio & zero vector churn),
--          UC-12 (2 GB Free Tier / 20 GB Express storage budget & active
--          connection hygiene for 15-minute auto-pause).
--
-- Usage:
--   Run individual sections from the FastAPI Architect X-Ray telemetry service
--   or interactively via `psql -f db/queries/express_telemetry.sql`.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. Operational Database Footprint vs. AlloyDB Express Free Tier & 20 GB Cap
-- -----------------------------------------------------------------------------
SELECT
    current_database()                                                             AS database_name,
    pg_database_size(current_database())                                           AS db_size_bytes,
    ROUND(pg_database_size(current_database()) / (1024.0 * 1024.0), 2)             AS db_size_mb,
    pg_size_pretty(pg_database_size(current_database()))                           AS db_size_pretty,
    ROUND(
        (pg_database_size(current_database()) / (2.0 * 1024 * 1024 * 1024)) * 100.0,
        2
    )                                                                              AS pct_of_2gb_free_tier,
    ROUND(
        (pg_database_size(current_database()) / (20.0 * 1024 * 1024 * 1024)) * 100.0,
        2
    )                                                                              AS pct_of_20gb_express_cap,
    CASE
        WHEN pg_database_size(current_database()) < (400::bigint * 1024 * 1024)
            THEN 'OPTIMAL (< 400 MB target)'
        WHEN pg_database_size(current_database()) < (2::bigint * 1024 * 1024 * 1024)
            THEN 'WITHIN_FREE_TIER (< 2 GB)'
        ELSE 'MONITOR_EXPRESS_20GB_CAP'
    END                                                                            AS storage_budget_status;


-- -----------------------------------------------------------------------------
-- 2. Per-Table & Index Storage Breakdown (Proving 0 B Disk for Iceberg Tables!)
-- -----------------------------------------------------------------------------
SELECT
    c.relname                                                                      AS relation_name,
    am.amname                                                                      AS access_method,
    COALESCE(pg_total_relation_size(c.oid), 0)                                     AS total_bytes,
    ROUND(COALESCE(pg_total_relation_size(c.oid), 0) / (1024.0 * 1024.0), 2)       AS total_mb,
    pg_size_pretty(COALESCE(pg_total_relation_size(c.oid), 0))                     AS total_pretty,
    pg_size_pretty(COALESCE(pg_relation_size(c.oid), 0))                           AS heap_pretty,
    pg_size_pretty(COALESCE(pg_indexes_size(c.oid), 0))                            AS indexes_pretty,
    c.reltuples::bigint                                                            AS est_rows
FROM pg_class AS c
JOIN pg_namespace AS n
    ON n.oid = c.relnamespace
LEFT JOIN pg_am AS am
    ON am.oid = c.relam
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p')
  AND c.relname IN (
      'brand_dictionary',
      'product_catalog',
      'product_vectors',
      'product_live_signals',
      'category_centroids',
      'intent_router_terms',
      'intent_router_policies',
      'iceberg_order_history',
      'iceberg_customer_reviews'
  )
ORDER BY COALESCE(pg_total_relation_size(c.oid), 0) DESC, c.relname ASC;


-- -----------------------------------------------------------------------------
-- 3. AlloyDB Express Fixed 400 MB Columnar Engine Status & Memory Headroom
-- -----------------------------------------------------------------------------
-- 3a. Active Columnar Engine flags & memory ceiling
SELECT
    name,
    setting,
    unit,
    context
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
ORDER BY name;

-- 3b. Columnar Engine free memory (MB/bytes) — run when columnar engine enabled
SELECT google_columnar_engine_memory_available() AS columnar_memory_available;

-- 3c. Relations currently cached in the Columnar Engine
SELECT
    database_name,
    schema_name,
    relation_name,
    status,
    total_block_count,
    invalid_block_count,
    invalid_percentage
FROM g_columnar_relations
ORDER BY schema_name, relation_name;


-- -----------------------------------------------------------------------------
-- 4. HOT-Update Isolation Audit (UC-11 — product_live_signals vs. vectors)
-- -----------------------------------------------------------------------------
SELECT
    s.relname                                                                      AS table_name,
    c.reloptions                                                                   AS storage_options,
    (SELECT COUNT(*) FROM pg_indexes i WHERE i.schemaname = 'public' AND i.tablename = s.relname) AS index_count,
    s.n_live_tup,
    s.n_dead_tup,
    s.n_tup_ins,
    s.n_tup_upd,
    s.n_tup_hot_upd,
    CASE
        WHEN s.n_tup_upd > 0
        THEN ROUND((s.n_tup_hot_upd::numeric / s.n_tup_upd::numeric) * 100.0, 2)
        ELSE NULL
    END                                                                            AS hot_update_ratio_pct,
    s.last_autovacuum,
    s.last_autoanalyze
FROM pg_stat_user_tables AS s
JOIN pg_class AS c
    ON c.oid = s.relid
WHERE s.relname IN ('product_live_signals', 'product_vectors', 'product_catalog')
ORDER BY s.relname;


-- -----------------------------------------------------------------------------
-- 5. Vector STORAGE EXTERNAL Guardrail & Active Connection Auto-Pause Hygiene
-- -----------------------------------------------------------------------------
-- 5a. Confirm ALL VECTOR(768) columns use STORAGE EXTERNAL (attstorage = 'e')
SELECT
    c.relname AS table_name,
    a.attname AS column_name,
    a.attstorage,
    CASE a.attstorage
        WHEN 'e' THEN 'PASS (STORAGE EXTERNAL)'
        WHEN 'x' THEN 'CHECK (EXTENDED)'
        WHEN 'm' THEN 'FAIL (MAIN)'
        WHEN 'p' THEN 'FAIL (PLAIN — inline page waste)'
        ELSE a.attstorage::text
    END AS storage_status
FROM pg_attribute AS a
JOIN pg_class AS c
    ON c.oid = a.attrelid
JOIN pg_namespace AS n
    ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN ('product_vectors', 'category_centroids')
  AND a.attname IN ('multimodal_embedding', 'image_embedding', 'centroid_embedding')
ORDER BY c.relname, a.attname;

-- 5b. Installed core extensions & ScaNN SQ8 (Multimodal + Visual) + pg_trgm/BM25 index audit
SELECT extname, extversion
FROM pg_extension
WHERE extname IN (
    'alloydb_scann',
    'google_ml_integration',
    'pg_textsearch',
    'pg_trgm',
    'vector'
)
ORDER BY extname;

SELECT
    tablename,
    indexname,
    pg_size_pretty(pg_relation_size(format('%I.%I', schemaname, indexname)::regclass)) AS index_size
FROM pg_indexes
WHERE schemaname = 'public'
  AND indexname IN (
      'idx_pv_multimodal_scann',
      'idx_pv_image_scann',
      'idx_pc_search_tsv',
      'idx_pc_trgm',
      'idx_pc_bm25'
  )
ORDER BY tablename, indexname;

-- 5c. Active connection snapshot vs. AlloyDB Express fixed max_connections (200)
--     Note: Reaching 0 client connections for 15 minutes triggers $0/hr auto-pause.
SELECT
    COUNT(*) FILTER (WHERE backend_type = 'client backend')                        AS client_connections,
    COUNT(*) FILTER (WHERE backend_type = 'client backend' AND state = 'active')   AS active_client_queries,
    COUNT(*) FILTER (WHERE backend_type = 'client backend' AND state = 'idle')     AS idle_client_connections,
    current_setting('max_connections')::int                                        AS max_connections
FROM pg_stat_activity;
