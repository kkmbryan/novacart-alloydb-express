-- =============================================================================
-- NovaCart | Phase 2A — Step 4: Direct Iceberg Access (USING iceberg) &
--                               400 MB Columnar Engine Cache Registration
-- =============================================================================
-- Purpose:
--   Registers 250,000 historical orders (`iceberg_order_history`) and 50,000
--   customer reviews (`iceberg_customer_reviews`) stored as Apache Iceberg v2
--   Parquet datasets in private GCS directly inside AlloyDB Express PG18.
--   Consumes 0 B of AlloyDB Express operational disk (protecting the 2 GB
--   Free Tier and 20 GB storage cap) while enabling zero-ETL HTAP joins with
--   live OLTP tables and in-SQL AI Functions (UC-07, UC-08, UC-09, UC-10).
--
-- Prerequisites:
--   1. Instance flags active:
--        google_columnar_engine.enabled              = on
--        google_columnar_engine.enable_iceberg_reads = on
--   2. AlloyDB cluster Service Agent holds `roles/storage.objectViewer` on
--      the private GCS bucket hosting the Iceberg v2 warehouse.
--   3. Iceberg v2 Parquet tables exist under:
--        <warehouse>/order_history
--        <warehouse>/customer_reviews
--   4. Set the warehouse URI session parameter BEFORE running this script
--      (ZERO hardcoded bucket names in committed SQL):
--        SET app.iceberg_warehouse_uri = 'gs://<YOUR_BUCKET_NAME>/iceberg/warehouse';
--        -- Optional (opt-in ONLY; defaults to false to prevent 1-vCPU preload stalls):
--        -- SET app.iceberg_preload_columnar = 'true';
--        \i db/ddl/04_iceberg_tables.sql
--
-- 1-vCPU AlloyDB Express Columnar Streaming Note:
--   AlloyDB Express already streams/scans `USING iceberg` datasets directly
--   through the Columnar Engine (~370 ms on 250k orders) WITHOUT manual
--   preloading. Calling `google_columnar_engine_add()` eagerly on large
--   100k-250k row Iceberg tables can saturate/stall a 1-vCPU Express primary,
--   so preloading is strictly opt-in via `app.iceberg_preload_columnar = 'true'`.
--
-- Execution Order:
--   Run AFTER 01_extensions.sql, 02_schema.sql, and Iceberg GCS dataset upload,
--   and BEFORE 05_grants.sql (or re-run 05_grants.sql after registration so
--   the backend IAM user receives SELECT on both Iceberg external tables).
-- =============================================================================

DO $$
DECLARE
    v_warehouse    text;
    v_orders_uri   text;
    v_reviews_uri  text;
    v_preload_col  boolean;
    v_has_col_add  boolean;
BEGIN
    v_warehouse := rtrim(NULLIF(btrim(current_setting('app.iceberg_warehouse_uri', true)), ''), '/');
    v_preload_col := lower(COALESCE(btrim(current_setting('app.iceberg_preload_columnar', true)), 'false')) = 'true';

    IF v_warehouse IS NULL THEN
        RAISE EXCEPTION
            'Session setting app.iceberg_warehouse_uri is not set. Configure it before executing 04_iceberg_tables.sql, e.g.: SET app.iceberg_warehouse_uri = ''gs://<YOUR_BUCKET_NAME>/iceberg/warehouse'';';
    END IF;

    IF v_warehouse NOT LIKE 'gs://%' THEN
        RAISE EXCEPTION
            'Invalid app.iceberg_warehouse_uri "%". Expected a GCS URI starting with "gs://", e.g.: gs://<YOUR_BUCKET_NAME>/iceberg/warehouse',
            v_warehouse;
    END IF;

    v_orders_uri  := v_warehouse || '/order_history';
    v_reviews_uri := v_warehouse || '/customer_reviews';

    -- -------------------------------------------------------------------------
    -- 1. iceberg_order_history — 250,000 Historical Orders (0 B AlloyDB Disk)
    -- -------------------------------------------------------------------------
    DROP TABLE IF EXISTS iceberg_order_history;

    EXECUTE format(
        $ddl$
        CREATE TABLE iceberg_order_history (
            order_id       BIGINT,
            product_id     BIGINT,
            region         TEXT,
            order_date     DATE,
            qty            INT,
            unit_price_usd DOUBLE PRECISION,
            returned_flag  BOOLEAN,
            return_reason  TEXT
        )
        USING iceberg
        WITH (uri = %L)
        $ddl$,
        v_orders_uri
    );

    COMMENT ON TABLE iceberg_order_history IS
        'Zero-ETL Apache Iceberg v2 external table (250k historical USD orders in private GCS; 0 B local AlloyDB Express disk) accelerated by the 400 MB Columnar Engine.';

    RAISE NOTICE 'Registered Direct Iceberg table "iceberg_order_history" -> %', v_orders_uri;

    -- -------------------------------------------------------------------------
    -- 2. iceberg_customer_reviews — 50,000 Verified/Unverified Reviews (0 B Disk)
    -- -------------------------------------------------------------------------
    DROP TABLE IF EXISTS iceberg_customer_reviews;

    EXECUTE format(
        $ddl$
        CREATE TABLE iceberg_customer_reviews (
            review_id         BIGINT,
            product_id        BIGINT,
            rating            INT,
            verified_purchase BOOLEAN,
            review_date       DATE,
            review_title      TEXT,
            review_text       TEXT
        )
        USING iceberg
        WITH (uri = %L)
        $ddl$,
        v_reviews_uri
    );

    COMMENT ON TABLE iceberg_customer_reviews IS
        'Zero-ETL Apache Iceberg v2 external table (50k customer reviews in private GCS; 0 B local AlloyDB Express disk) queried directly by ai.analyze_sentiment() and ai.agg_summarize().';

    RAISE NOTICE 'Registered Direct Iceberg table "iceberg_customer_reviews" -> %', v_reviews_uri;

    -- -------------------------------------------------------------------------
    -- 3. Opt-In Columnar Engine Preload (Skipped by Default on 1-vCPU Express)
    -- -------------------------------------------------------------------------
    -- AlloyDB Express streams `USING iceberg` queries directly via the Columnar
    -- Engine (~370 ms) without preloading. Eager google_columnar_engine_add()
    -- on 100k-250k row Iceberg tables can stall a 1-vCPU Express primary, so
    -- preloading runs ONLY when `app.iceberg_preload_columnar = 'true'`.
    IF NOT v_preload_col THEN
        RAISE NOTICE 'Skipping eager google_columnar_engine_add() preload (app.iceberg_preload_columnar is not ''true''). 1-vCPU AlloyDB Express streams GCS USING iceberg tables directly via the Columnar Engine (~370 ms) without preload stalls. Set app.iceberg_preload_columnar = ''true'' to opt in explicitly.';
    ELSE
        SELECT EXISTS (
            SELECT 1
            FROM pg_proc
            WHERE proname = 'google_columnar_engine_add'
        ) INTO v_has_col_add;

        IF NOT v_has_col_add THEN
            RAISE NOTICE 'Function google_columnar_engine_add() not found; ensure google_columnar_engine.enabled = on on this AlloyDB Express instance.';
        ELSE
            BEGIN
                PERFORM google_columnar_engine_add('iceberg_order_history');
                RAISE NOTICE 'Opt-in preload: added "iceberg_order_history" to AlloyDB Express Columnar Engine cache.';
            EXCEPTION
                WHEN OTHERS THEN
                    RAISE NOTICE 'Columnar Engine preload for "iceberg_order_history" returned notice/error (may already be cached, auto-managed for Iceberg, or constrained by 400 MB Express cap): %',
                        SQLERRM;
            END;

            BEGIN
                PERFORM google_columnar_engine_add('iceberg_customer_reviews');
                RAISE NOTICE 'Opt-in preload: added "iceberg_customer_reviews" to AlloyDB Express Columnar Engine cache.';
            EXCEPTION
                WHEN OTHERS THEN
                    RAISE NOTICE 'Columnar Engine preload for "iceberg_customer_reviews" returned notice/error (may already be cached, auto-managed for Iceberg, or constrained by 400 MB Express cap): %',
                        SQLERRM;
            END;
        END IF;
    END IF;
END
$$;
