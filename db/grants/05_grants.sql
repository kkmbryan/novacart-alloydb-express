-- =============================================================================
-- NovaCart | Phase 2A — Step 5: Dynamic Project-Portable Least-Privilege Grants
-- =============================================================================
-- Execution Order:
--   Run AFTER 02_schema.sql, 03_indexes.sql, and 04_iceberg_tables.sql as
--   alloydbsuperuser (e.g., sa-novacart-pipeline@<YOUR_GCP_PROJECT_ID>.iam or
--   admin IAM user) connected to `novacart_search`.
--
-- Role Resolution (100% Portable — ZERO Hardcoded Project IDs or Emails):
--   1. Explicit session GUC:
--        SET app.backend_iam_user = 'sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam';
--   2. Safe automatic fallback discovery from `pg_roles` matching uniquely
--      `sa-novacart-backend@%` (raises an actionable error if 0 or >1 match).
--
-- Least-Privilege Matrix for `sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam`:
--   - SELECT ONLY on:
--       * brand_dictionary, category_centroids
--       * intent_router_terms, intent_router_policies, v_intent_router_dictionary
--       * iceberg_order_history, iceberg_customer_reviews (Zero-ETL GCS lakehouse)
--   - SELECT + INSERT ONLY on:
--       * product_catalog, product_vectors
--         (INSERT granted EXCLUSIVELY to support the live UC-06 AI Catalog
--         Studio SKU onboarding demo; ZERO UPDATE, ZERO DELETE, ZERO TRUNCATE!)
--   - SELECT + INSERT + UPDATE ONLY on:
--       * product_live_signals
--         (UPDATE supports UC-11 live flash-sale/stockout HOT-update bursts;
--         INSERT supports live UC-06 AI Catalog Studio SKU onboarding;
--         ZERO DELETE, ZERO TRUNCATE!)
--   - CONNECT, TEMPORARY on current database (TEMPORARY required for AlloyDB
--     native evaluate_query_recall() TEMP TABLE comparison on Primary).
--   - USAGE/EXECUTE on `ai` and `google_ml` schemas/functions, lexical helpers
--     (`similarity`, `word_similarity`, `to_bm25query`), `evaluate_query_recall`,
--     and read-only columnar telemetry views (defensively guarded for
--     alloydbadmin-owned extension objects).
--   - ZERO DDL privileges (`REVOKE CREATE ON SCHEMA public FROM PUBLIC`).
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Resolve Target Backend IAM Role & Lock Down Schema `public`
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    v_role text;
BEGIN
    v_role := NULLIF(btrim(current_setting('app.backend_iam_user', true)), '');
    IF v_role IS NULL THEN
        BEGIN
            SELECT rolname INTO STRICT v_role
            FROM pg_roles
            WHERE rolname LIKE 'sa-novacart-backend@%';
        EXCEPTION
            WHEN no_data_found THEN
                RAISE EXCEPTION
                    'Could not auto-discover backend IAM DB user matching "%" in pg_roles. Register it via scripts/provision_express.sh, or set explicitly: SET app.backend_iam_user = ''sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam'';',
                    'sa-novacart-backend@%';
            WHEN too_many_rows THEN
                RAISE EXCEPTION
                    'Multiple IAM DB users match "%" in pg_roles. Specify the target role explicitly before running 05_grants.sql: SET app.backend_iam_user = ''sa-novacart-backend@<YOUR_GCP_PROJECT_ID>.iam'';',
                    'sa-novacart-backend@%';
        END;
        PERFORM set_config('app.backend_iam_user', v_role, false);
        RAISE NOTICE 'Auto-discovered backend IAM DB user "%".', v_role;
    ELSE
        RAISE NOTICE 'Using configured app.backend_iam_user = "%".', v_role;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) THEN
        RAISE EXCEPTION
            'IAM DB user "%" does not exist in pg_roles. Provision it first via scripts/provision_express.sh.',
            v_role;
    END IF;

    BEGIN
        REVOKE CREATE ON SCHEMA public FROM PUBLIC;
        RAISE NOTICE 'Revoked CREATE on schema public from PUBLIC.';
    EXCEPTION
        WHEN insufficient_privilege THEN
            RAISE NOTICE 'Skipping REVOKE CREATE ON SCHEMA public FROM PUBLIC (insufficient_privilege; PostgreSQL 15+ revokes public CREATE by default).';
    END;

    BEGIN
        EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', v_role);
        RAISE NOTICE 'Granted USAGE on schema public to "%".', v_role;
    EXCEPTION
        WHEN insufficient_privilege THEN
            RAISE NOTICE 'Skipping explicit GRANT USAGE ON SCHEMA public (insufficient_privilege); verifying effective privilege...';
    END;

    IF NOT has_schema_privilege(v_role, 'public', 'USAGE') THEN
        RAISE EXCEPTION 'IAM DB user "%" lacks required USAGE privilege on schema public.', v_role;
    END IF;
END
$$;

-- -----------------------------------------------------------------------------
-- 2. Database-Level CONNECT & TEMPORARY Grants (Required for Recall Audit)
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    v_role text;
    v_db   CONSTANT text := current_database();
BEGIN
    v_role := NULLIF(btrim(current_setting('app.backend_iam_user', true)), '');
    IF v_role IS NULL THEN
        SELECT rolname INTO STRICT v_role
        FROM pg_roles
        WHERE rolname LIKE 'sa-novacart-backend@%';
    END IF;

    EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', v_db, v_role);
    RAISE NOTICE 'Granted CONNECT, TEMPORARY on database "%" to "%".', v_db, v_role;
END
$$;

-- -----------------------------------------------------------------------------
-- 3. Application Table, View & Direct Iceberg Table Least-Privilege Matrix
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    v_role text;
BEGIN
    v_role := NULLIF(btrim(current_setting('app.backend_iam_user', true)), '');
    IF v_role IS NULL THEN
        SELECT rolname INTO STRICT v_role
        FROM pg_roles
        WHERE rolname LIKE 'sa-novacart-backend@%';
    END IF;

    -- Reset privileges strictly on NovaCart application relations (never touch
    -- alloydbadmin-owned extension views/tables in schema public).
    EXECUTE format(
        'REVOKE ALL PRIVILEGES ON TABLE
            brand_dictionary,
            product_catalog,
            product_vectors,
            product_live_signals,
            category_centroids,
            intent_router_terms,
            intent_router_policies,
            v_intent_router_dictionary
         FROM %I',
        v_role
    );

    -- Read-only reference, centroid, and Intent Router control-plane relations
    EXECUTE format(
        'GRANT SELECT ON TABLE
            brand_dictionary,
            category_centroids,
            intent_router_terms,
            intent_router_policies,
            v_intent_router_dictionary
         TO %I',
        v_role
    );

    -- Catalog & vectors: SELECT for online serving + INSERT ONLY for the live
    -- UC-06 AI Catalog Studio SKU onboarding demo (ZERO UPDATE/DELETE/TRUNCATE).
    EXECUTE format(
        'GRANT SELECT, INSERT ON TABLE
            product_catalog,
            product_vectors
         TO %I',
        v_role
    );

    -- Volatile live signals: SELECT + UPDATE (UC-11 flash-sale HOT updates) +
    -- INSERT (UC-06 live AI Catalog Studio SKU onboarding; ZERO DELETE/TRUNCATE).
    EXECUTE format(
        'GRANT SELECT, INSERT, UPDATE ON TABLE
            product_live_signals
         TO %I',
        v_role
    );

    -- Direct Iceberg Access tables (read-only zero-ETL GCS analytics)
    IF to_regclass('public.iceberg_order_history') IS NOT NULL THEN
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE iceberg_order_history FROM %I', v_role);
        EXECUTE format('GRANT SELECT ON TABLE iceberg_order_history TO %I', v_role);
        RAISE NOTICE 'Granted SELECT on Direct Iceberg table "iceberg_order_history" to "%".', v_role;
    ELSE
        RAISE NOTICE 'Table "iceberg_order_history" not yet registered; re-run 05_grants.sql after 04_iceberg_tables.sql.';
    END IF;

    IF to_regclass('public.iceberg_customer_reviews') IS NOT NULL THEN
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE iceberg_customer_reviews FROM %I', v_role);
        EXECUTE format('GRANT SELECT ON TABLE iceberg_customer_reviews TO %I', v_role);
        RAISE NOTICE 'Granted SELECT on Direct Iceberg table "iceberg_customer_reviews" to "%".', v_role;
    ELSE
        RAISE NOTICE 'Table "iceberg_customer_reviews" not yet registered; re-run 05_grants.sql after 04_iceberg_tables.sql.';
    END IF;

    RAISE NOTICE 'Applied least-privilege OLTP + Iceberg table/view grants to "%".', v_role;
END
$$;

-- -----------------------------------------------------------------------------
-- 4. Ownership-Safe Grants for AlloyDB AI (`ai`, `google_ml`), Recall,
--    Lexical Helpers & Columnar Engine Telemetry Views
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    v_role text;
    v_fn   RECORD;
    v_rel  text;
BEGIN
    v_role := NULLIF(btrim(current_setting('app.backend_iam_user', true)), '');
    IF v_role IS NULL THEN
        SELECT rolname INTO STRICT v_role
        FROM pg_roles
        WHERE rolname LIKE 'sa-novacart-backend@%';
    END IF;

    -- 4a. `google_ml` schema (installed by google_ml_integration)
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'google_ml') THEN
        BEGIN
            EXECUTE format('GRANT USAGE ON SCHEMA google_ml TO %I', v_role);
            RAISE NOTICE 'Granted USAGE on schema google_ml to "%".', v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT USAGE ON SCHEMA google_ml (owned by alloydbadmin); effective USAGE = %.',
                    has_schema_privilege(v_role, 'google_ml', 'USAGE');
        END;

        BEGIN
            -- Grant EXECUTE on FUNCTIONS only (excludes admin PROCEDUREs like create_model/drop_model)
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA google_ml TO %I', v_role);
            RAISE NOTICE 'Granted EXECUTE on all functions in schema google_ml to "%".', v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA google_ml (owned by alloydbadmin; default grants apply).';
        END;

        BEGIN
            EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA google_ml TO %I', v_role);
            RAISE NOTICE 'Granted SELECT on metadata tables in schema google_ml to "%".', v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT SELECT ON ALL TABLES IN SCHEMA google_ml (owned by alloydbadmin).';
        END;
    ELSE
        RAISE NOTICE 'Schema google_ml not found; ensure 01_extensions.sql ran first.';
    END IF;

    -- 4b. `ai` schema (hosts ai.if, ai.rank, ai.classify, ai.extract,
    --     ai.analyze_sentiment, ai.agg_summarize, ai.generate, ai.forecast)
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'ai') THEN
        BEGIN
            EXECUTE format('GRANT USAGE ON SCHEMA ai TO %I', v_role);
            RAISE NOTICE 'Granted USAGE on schema ai to "%".', v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT USAGE ON SCHEMA ai (owned by alloydbadmin); effective USAGE = %.',
                    has_schema_privilege(v_role, 'ai', 'USAGE');
        END;

        BEGIN
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA ai TO %I', v_role);
            RAISE NOTICE 'Granted EXECUTE on all functions in schema ai to "%".', v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA ai (owned by alloydbadmin; default grants apply).';
        END;
    ELSE
        RAISE NOTICE 'Schema ai not present in pg_namespace; verify google_ml_integration version on this build.';
    END IF;

    -- 4c. Explicitly grant EXECUTE on recall, lexical, and columnar helper
    --     functions regardless of schema (safely handling alloydbadmin ownership)
    FOR v_fn IN
        SELECT p.oid, p.oid::regprocedure AS sig
        FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        WHERE p.proname IN (
            'evaluate_query_recall',
            'similarity',
            'word_similarity',
            'to_bm25query',
            'google_columnar_engine_memory_available'
        )
        AND n.nspname NOT IN ('pg_catalog', 'information_schema')
    LOOP
        BEGIN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', v_fn.sig, v_role);
            RAISE NOTICE 'Granted EXECUTE on function % to "%".', v_fn.sig, v_role;
        EXCEPTION
            WHEN insufficient_privilege THEN
                RAISE NOTICE 'Skipping GRANT EXECUTE ON FUNCTION % (owned by alloydbadmin); effective EXECUTE = %.',
                    v_fn.sig, has_function_privilege(v_role, v_fn.oid, 'EXECUTE');
        END;
    END LOOP;

    -- 4d. Read-only Columnar Engine diagnostic views for Architect X-Ray Drawer
    FOREACH v_rel IN ARRAY ARRAY['g_columnar_relations', 'g_columnar_units'] LOOP
        IF to_regclass(v_rel) IS NOT NULL THEN
            BEGIN
                EXECUTE format('GRANT SELECT ON %s TO %I', to_regclass(v_rel), v_role);
                RAISE NOTICE 'Granted SELECT on columnar view "%" to "%".', v_rel, v_role;
            EXCEPTION
                WHEN insufficient_privilege THEN
                    RAISE NOTICE 'Skipping GRANT SELECT ON % (owned by alloydbadmin; default visibility applies).', v_rel;
            END;
        END IF;
    END LOOP;
END
$$;

-- -----------------------------------------------------------------------------
-- 5. Lock Safe `search_path` for Runtime Backend IAM Role (with DB Fallback)
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    v_role text;
    v_db   CONSTANT text := current_database();
BEGIN
    v_role := NULLIF(btrim(current_setting('app.backend_iam_user', true)), '');
    IF v_role IS NULL THEN
        SELECT rolname INTO STRICT v_role
        FROM pg_roles
        WHERE rolname LIKE 'sa-novacart-backend@%';
    END IF;

    BEGIN
        EXECUTE format(
            'ALTER ROLE %I SET search_path = public, ai, google_ml, pg_catalog, pg_temp',
            v_role
        );
        RAISE NOTICE 'Set role search_path for "%".', v_role;
    EXCEPTION
        WHEN insufficient_privilege THEN
            RAISE NOTICE 'Skipping ALTER ROLE search_path for "%" (insufficient_privilege); applying database-level fallback on "%".',
                v_role, v_db;
            BEGIN
                EXECUTE format(
                    'ALTER DATABASE %I SET search_path = public, ai, google_ml, pg_catalog, pg_temp',
                    v_db
                );
                RAISE NOTICE 'Set database search_path on "%".', v_db;
            EXCEPTION
                WHEN insufficient_privilege THEN
                    RAISE NOTICE 'Skipping ALTER DATABASE search_path on "%" (insufficient_privilege).', v_db;
            END;
    END;
END
$$;
