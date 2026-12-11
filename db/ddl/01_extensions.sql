-- =============================================================================
-- NovaCart | Phase 2A — Step 1: AlloyDB Express (PostgreSQL 18) Extensions
-- =============================================================================
-- Execution Order:
--   1. Run as alloydbsuperuser (e.g., sa-novacart-pipeline@<YOUR_GCP_PROJECT_ID>.iam
--      or an admin IAM user) connected to the target database (`novacart_search`).
--   2. Run BEFORE 02_schema.sql.
--
-- Prerequisites (configured by scripts/provision_express.sh on POSTGRES_18):
--   - alloydb.iam_authentication                          = on
--   - google_ml_integration.enable_model_support          = on
--   - google_ml_integration.enable_ai_query_engine        = on
--   - google_ml_integration.enable_ai_function_acceleration = on
--   - google_ml_integration.enable_preview_ai_functions   = on
--   - google_columnar_engine.enabled                      = on
--   - google_columnar_engine.enable_iceberg_reads         = on
--   - scann.enable_inline_filtering                       = on
--   - AlloyDB Service Agent holds roles/aiplatform.user,
--     roles/discoveryengine.viewer, and roles/storage.objectViewer on the
--     private Iceberg GCS bucket.
-- =============================================================================

-- 1. pgvector (`vector`) — Enables VECTOR(768) storage, cosine/inner-product
--    operators (<=>, <#>), and native evaluate_query_recall() on AlloyDB PG18.
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. AlloyDB ScaNN (`alloydb_scann`) — GA vector index access method supporting
--    SQ8 scalar quantization and single-table Inline Filtering
--    ("Bitmap assisted vector Scan").
CREATE EXTENSION IF NOT EXISTS alloydb_scann CASCADE;

-- 3. pg_trgm — PostgreSQL built-in trigram GIN substring & fuzzy similarity
--    extension (zero custom AlloyDB flag required!) for exact SKU codes,
--    alphanumeric model numbers (RTX 5080, Dyson V15, WH-1000XM5), and
--    typo-tolerant English lexical recovery.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 4. pg_textsearch — Native BM25 full-text search extension providing the `bm25`
--    index access method, `<@>` operator, and `to_bm25query(text, index_name)`
--    for side-by-side GA (tsvector + pg_trgm) vs. BM25 benchmarking.
CREATE EXTENSION IF NOT EXISTS pg_textsearch;

-- 5. google_ml_integration — AlloyDB AI integration enabling in-SQL functions:
--    ai.if() (Smart Batching), ai.rank() (semantic-ranker-fast-005),
--    ai.classify(), ai.extract(), ai.analyze_sentiment(), ai.agg_summarize(),
--    ai.generate(), and ai.forecast().
CREATE EXTENSION IF NOT EXISTS google_ml_integration;

-- 6. Ownership-Safe Defensive Extension Updates (Managed AlloyDB PG18):
--    On Managed AlloyDB & AlloyDB Express, extensions such as
--    `google_ml_integration` or pre-installed `vector` may be owned by internal
--    `alloydbadmin`, causing unconditional `ALTER EXTENSION ... UPDATE` to raise
--    `insufficient_privilege` even for `alloydbsuperuser`. Only attempt UPDATE
--    when installed_version differs from default_version, and catch
--    `insufficient_privilege` cleanly while logging the active extversion.
DO $$
DECLARE
    v_ext       text;
    v_installed text;
    v_default   text;
    v_active    text;
BEGIN
    FOREACH v_ext IN ARRAY ARRAY['vector', 'google_ml_integration'] LOOP
        SELECT installed_version, default_version
        INTO v_installed, v_default
        FROM pg_available_extensions
        WHERE name = v_ext;

        IF v_installed IS NULL THEN
            RAISE EXCEPTION 'Expected extension "%" is not installed.', v_ext;
        END IF;

        IF v_installed IS DISTINCT FROM v_default THEN
            BEGIN
                EXECUTE format('ALTER EXTENSION %I UPDATE', v_ext);
                SELECT extversion INTO v_active
                FROM pg_extension
                WHERE extname = v_ext;
                RAISE NOTICE 'Updated extension "%" from % to %.', v_ext, v_installed, v_active;
            EXCEPTION
                WHEN insufficient_privilege THEN
                    SELECT extversion INTO v_active
                    FROM pg_extension
                    WHERE extname = v_ext;
                    RAISE NOTICE 'Skipping ALTER EXTENSION % UPDATE (owned by alloydbadmin / insufficient_privilege); active extversion = % (default = %).',
                        v_ext, v_active, v_default;
            END;
        ELSE
            RAISE NOTICE 'Extension "%" already at default version % (no UPDATE needed).', v_ext, v_installed;
        END IF;
    END LOOP;
END
$$;

-- 7. Defensive Database-Level AI Functions GUC Enablement:
--    Conditionally enables AI query engine, Smart Batching acceleration, and
--    preview AI functions (ai.classify / ai.extract) at the database level if
--    the GUC exists and is user/superuser settable on this AlloyDB Express PG18
--    build. Wrapped safely so execution never aborts if governed exclusively by
--    instance-level database_flags.
DO $$
DECLARE
    v_guc text;
    v_ctx text;
BEGIN
    FOREACH v_guc IN ARRAY ARRAY[
        'google_ml_integration.enable_ai_query_engine',
        'google_ml_integration.enable_ai_function_acceleration',
        'google_ml_integration.enable_preview_ai_functions'
    ] LOOP
        SELECT context INTO v_ctx
        FROM pg_settings
        WHERE name = v_guc;

        IF v_ctx IN ('user', 'superuser') THEN
            BEGIN
                EXECUTE format(
                    'ALTER DATABASE %I SET %I = ''on''',
                    current_database(),
                    v_guc
                );
                RAISE NOTICE 'Enabled % = on for database "%".', v_guc, current_database();
            EXCEPTION
                WHEN OTHERS THEN
                    RAISE NOTICE 'Skipping ALTER DATABASE % SET % = on: %', current_database(), v_guc, SQLERRM;
            END;
        ELSIF v_ctx IS NOT NULL THEN
            RAISE NOTICE 'GUC % has context=%; configure via AlloyDB instance databaseFlags if required.', v_guc, v_ctx;
        ELSE
            RAISE NOTICE 'GUC % not present on this AlloyDB Express PG18 build; verify instance flags or log in friction log.', v_guc;
        END IF;
    END LOOP;
END
$$;

-- =============================================================================
-- Verification Query (see db/queries/express_telemetry.sql for full audit)
-- =============================================================================
-- SELECT extname, extversion
-- FROM pg_extension
-- WHERE extname IN (
--     'vector',
--     'alloydb_scann',
--     'pg_trgm',
--     'pg_textsearch',
--     'google_ml_integration'
-- )
-- ORDER BY extname;
