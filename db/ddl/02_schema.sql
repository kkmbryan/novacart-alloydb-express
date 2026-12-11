-- =============================================================================
-- NovaCart | Phase 2A — Step 2: Vertical 3-Table Schema, Category Centroids &
--                               Database-Driven Intent Router Control Plane
-- =============================================================================
-- Target Engine: AlloyDB Express (PostgreSQL 18, 1-2 vCPU, 20 GB storage cap,
--                2 GB Free Tier target -> ~280 MB footprint for 10,000 SKUs)
-- Locale / Currency: 100% English + USD ($)
--
-- Execution Order:
--   1. Run AFTER 01_extensions.sql.
--   2. Run BEFORE bulk data ingestion (COPY BINARY 10,000 SKUs) and seed
--      script (db/seed/06_intent_router_seed.sql).
--   3. Run 03_indexes.sql STRICTLY AFTER COPY BINARY + seed so ScaNN K-means
--      centroids (num_leaves = 100) train on the populated 10k-SKU distribution.
--   4. Run 04_iceberg_tables.sql and 05_grants.sql.
--
-- Core Architectural Guarantees:
--   1. Vertical 3-Table Isolation:
--        - product_catalog      : Low/medium-churn English display & lexical text
--        - product_vectors      : Very-low-churn VECTOR(768) embeddings
--                                 (multimodal + visual) + co-located
--                                 low-churn filter columns (~16-24 B/row)
--        - product_live_signals : Very-high-churn USD price/stock/sales/ratings
--                                 with fillfactor = 80 and ZERO secondary indexes
--                                 for 100% PostgreSQL HOT updates (UC-11)
--   2. Explicit STORAGE EXTERNAL (attstorage = 'e') on ALL VECTOR(768) columns:
--        - Preserves high 8 KB heap page density for single-table ScaNN Inline
--          Filtering and avoids TOAST decompression & inline page waste.
--   3. Unified Single-Model Multimodal Embeddings (gemini-embedding-2, 768-d):
--        - multimodal_embedding : Unified [Image + Text] 768-d L2 space for
--                                 text, hybrid, and Composed Image Retrieval (CIR)
--        - image_embedding      : Pure visual 768-d L2 space for visual search
--                                 and <2 ms category centroid routing
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. brand_dictionary — Normalized Brand Registry & Aliases (Intent Router)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS brand_dictionary (
    brand_id   INT         PRIMARY KEY,
    brand_name TEXT        NOT NULL UNIQUE,
    aliases    TEXT[]      NOT NULL DEFAULT '{}',
    is_active  BOOLEAN     NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE brand_dictionary IS
    'Normalized brand registry and English aliases materialized into v_intent_router_dictionary for the <1 ms Aho-Corasick Intent Router.';

-- -----------------------------------------------------------------------------
-- 2. product_catalog — Authoritative English Display & Dual-Track Lexical Table
-- -----------------------------------------------------------------------------
-- COPY BINARY Column Note:
--   `search_tsv` is a PostgreSQL GENERATED ALWAYS ... STORED column computed
--   purely in CPU from `search_text_nfkc` using the `english` stemming config.
--   Omit `search_tsv` from the COPY BINARY column list during bulk ingestion!
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_catalog (
    product_id        BIGINT      PRIMARY KEY,
    sku_code          TEXT        NOT NULL UNIQUE,
    title             TEXT        NOT NULL,
    description       TEXT        NOT NULL DEFAULT '',
    specs_short       TEXT        NOT NULL DEFAULT '',  -- Compact (<150-token) snippet for ai.rank() & ai.if()
    specs_json        JSONB       NOT NULL DEFAULT '{}'::jsonb,
    image_gcs_uri     TEXT        NOT NULL,             -- Relative object key or gs://<bucket>/images/512/{sku}.jpg
    l1_category_id    SMALLINT    NOT NULL,
    l2_category_id    INT         NOT NULL,
    brand_id          INT         NOT NULL,
    color_group       TEXT,                             -- Canonical English color group; NULL for non-color items
    fulfillment_badge TEXT,                             -- e.g., 'Express 24h', 'Free Shipping', 'Prime Dispatch'
    search_text_nfkc  TEXT        NOT NULL,             -- Lowercased NFKC text: sku_code + title + brand + specs + attributes
    search_tsv        TSVECTOR    GENERATED ALWAYS AS (
                                      to_tsvector('english', coalesce(search_text_nfkc, ''))
                                  ) STORED,
    content_hash      TEXT        NOT NULL,             -- SHA-256 delta hash for incremental catalog sync
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE product_catalog IS
    'Low-to-medium churn English product catalog supporting GA lexical search (english tsvector + pg_trgm) and pg_textsearch BM25.';
COMMENT ON COLUMN product_catalog.specs_short IS
    'Compact (<150-token) English title/spec summary fed to ai.rank() (semantic-ranker-fast-005) and Smart-Batched ai.if().';
COMMENT ON COLUMN product_catalog.search_text_nfkc IS
    'Lowercased NFKC-normalized English search corpus indexed by pg_trgm (GA) and pg_textsearch BM25.';
COMMENT ON COLUMN product_catalog.search_tsv IS
    'Generated stored English tsvector; omit from COPY BINARY column list during bulk load.';

-- -----------------------------------------------------------------------------
-- 3. product_vectors — Isolated Vector Relation + Co-Located Inline Filters
-- -----------------------------------------------------------------------------
-- Co-locates compact low-churn filter columns (~16-24 bytes/row) directly on
-- the vector relation so AlloyDB ScaNN Inline Filtering ("Bitmap assisted
-- vector Scan") executes natively on a SINGLE table with zero join starvation.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_vectors (
    product_id              BIGINT      PRIMARY KEY
                                        REFERENCES product_catalog(product_id) ON DELETE CASCADE,
    -- Co-located low-churn B-tree filter columns (indexed in 03_indexes.sql)
    l1_category_id          SMALLINT    NOT NULL,
    l2_category_id          INT         NOT NULL,
    brand_id                INT         NOT NULL,
    color_group             TEXT,
    is_active               BOOLEAN     NOT NULL DEFAULT TRUE,

    -- Unified gemini-embedding-2 768-d L2-normalized vector spaces (Multimodal + Visual)
    multimodal_embedding    VECTOR(768) NOT NULL,  -- Unified [Image+Text] space for text, hybrid & CIR search
    image_embedding         VECTOR(768) NOT NULL,  -- Pure visual space for visual search & category centroids

    -- Model-agnostic provenance metadata
    embedding_model_id      TEXT        NOT NULL DEFAULT 'gemini-embedding-2',
    embedding_dim           SMALLINT    NOT NULL DEFAULT 768
                                        CHECK (embedding_dim IN (768, 1408, 1536)),
    vector_hash             TEXT        NOT NULL,  -- SHA-256 of embedding input to avoid redundant re-embedding
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- MANDATORY STORAGE GUARDRAIL:
-- Explicitly enforce STORAGE EXTERNAL (attstorage = 'e') on ALL vector columns.
-- NEVER use STORAGE PLAIN ('p'): inlining 768-d vectors in 8 KB heap pages
-- degrades inline-filter heap density and inflates shared buffer I/O.
ALTER TABLE product_vectors
    ALTER COLUMN multimodal_embedding SET STORAGE EXTERNAL;
ALTER TABLE product_vectors
    ALTER COLUMN image_embedding SET STORAGE EXTERNAL;

COMMENT ON TABLE product_vectors IS
    'Vertically isolated vector table (ScaNN SQ8 Multimodal + Visual, 2x VECTOR(768) STORAGE EXTERNAL, Unified gemini-embedding-2) with co-located B-tree filter columns for single-table ScaNN Inline Filtering.';
COMMENT ON COLUMN product_vectors.multimodal_embedding IS
    '768-d L2-normalized unified [Image+Text] embedding (gemini-embedding-2; STORAGE EXTERNAL, ScaNN SQ8 cosine) serving text, hybrid, and CIR retrieval.';
COMMENT ON COLUMN product_vectors.image_embedding IS
    '768-d L2-normalized pure visual product embedding (gemini-embedding-2; STORAGE EXTERNAL, ScaNN SQ8 cosine) serving visual search and category centroids.';

-- -----------------------------------------------------------------------------
-- 4. product_live_signals — High-Churn OMS Price (USD), Stock & Commercial Signals
-- -----------------------------------------------------------------------------
-- HOT-UPDATE INVARIANT (UC-11):
--   - WITH (fillfactor = 80) reserves 20% free space per 8 KB page for in-page
--     PostgreSQL Heap-Only Tuple (HOT) updates.
--   - ZERO secondary indexes on volatile columns (only the PK index exists).
--   - Flash-sale price drops and inventory decrements stay ~100% HOT
--     (n_tup_hot_upd++) with ZERO writes to product_vectors and ZERO ScaNN or
--     BM25 index write amplification on 1-vCPU AlloyDB Express.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_live_signals (
    product_id         BIGINT        PRIMARY KEY
                                     REFERENCES product_catalog(product_id) ON DELETE CASCADE,
    price_usd          NUMERIC(10,2) NOT NULL CHECK (price_usd >= 0),
    original_price_usd NUMERIC(10,2) NOT NULL CHECK (original_price_usd >= 0),
    stock_qty          INT           NOT NULL CHECK (stock_qty >= 0),
    stock_status       TEXT          NOT NULL
                                     CHECK (stock_status IN ('IN_STOCK', 'LOW_STOCK', 'PREORDER', 'OUT_OF_STOCK')),
    stock_factor       REAL          NOT NULL
                                     CHECK (stock_factor > 0.0 AND stock_factor <= 1.0),
    sales_30d          INT           NOT NULL DEFAULT 0 CHECK (sales_30d >= 0),
    sales_norm         REAL          NOT NULL DEFAULT 0.0 CHECK (sales_norm >= 0.0 AND sales_norm <= 1.0),
    rating_avg         REAL          NOT NULL DEFAULT 0.0 CHECK (rating_avg >= 0.0 AND rating_avg <= 5.0),
    rating_count       INT           NOT NULL DEFAULT 0 CHECK (rating_count >= 0),
    rating_norm        REAL          NOT NULL DEFAULT 0.0 CHECK (rating_norm >= 0.0 AND rating_norm <= 1.0),
    cvr_norm           REAL          NOT NULL DEFAULT 0.0 CHECK (cvr_norm >= 0.0 AND cvr_norm <= 1.0),
    biz_score          REAL          NOT NULL DEFAULT 0.0 CHECK (biz_score >= 0.0 AND biz_score <= 1.0),
    promo_badge        TEXT,
    flash_sale_flag    BOOLEAN       NOT NULL DEFAULT FALSE,
    updated_at         TIMESTAMPTZ   NOT NULL DEFAULT now()
) WITH (fillfactor = 80);

COMMENT ON TABLE product_live_signals IS
    'High-churn OMS USD price, stock, and merchandising signals (fillfactor=80, PK-only index) guaranteeing PostgreSQL HOT updates and zero vector/BM25 churn.';
COMMENT ON COLUMN product_live_signals.price_usd IS
    'Current live selling price in US Dollars (USD, exact NUMERIC(10,2)).';
COMMENT ON COLUMN product_live_signals.stock_factor IS
    'Soft demotion multiplier (1.00 IN_STOCK, 0.85 LOW_STOCK/PREORDER, 0.20 OUT_OF_STOCK) avoiding destructive vector deletes.';
COMMENT ON COLUMN product_live_signals.biz_score IS
    'Precomputed bounded commercial score: 0.50*sales_norm + 0.30*rating_norm + 0.20*cvr_norm in [0.0, 1.0].';

-- -----------------------------------------------------------------------------
-- 5. category_centroids — <2 ms Training-Free Visual Category Routing (UC-02)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS category_centroids (
    category_id         INT         NOT NULL,
    category_level      SMALLINT    NOT NULL CHECK (category_level IN (1, 2)),
    parent_category_id  INT,                    -- NULL for L1 categories; parent L1 category_id for L2
    category_name       TEXT        NOT NULL,
    centroid_embedding  VECTOR(768) NOT NULL,   -- Mean L2-normalized image embedding per L1/L2 category
    sample_count        INT         NOT NULL DEFAULT 0 CHECK (sample_count >= 0),
    empirical_sim_floor REAL        NOT NULL DEFAULT 0.55
                                    CHECK (empirical_sim_floor >= 0.0 AND empirical_sim_floor <= 1.0),
    embedding_model_id  TEXT        NOT NULL DEFAULT 'gemini-embedding-2',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (category_id, category_level)
);

ALTER TABLE category_centroids
    ALTER COLUMN centroid_embedding SET STORAGE EXTERNAL;

COMMENT ON TABLE category_centroids IS
    'Precomputed L1/L2 average image embeddings and empirical similarity floors for <2 ms 3-tier visual category routing (UC-02).';

-- -----------------------------------------------------------------------------
-- 6. intent_router_terms — Zero-Hardcode Intent Router & CIR Dictionary
-- -----------------------------------------------------------------------------
-- All domain vocabularies live in AlloyDB rather than hardcoded Python lists.
-- Materialized at backend startup / hot-reload via v_intent_router_dictionary
-- into an in-memory Aho-Corasick automaton (< 1 ms deterministic O(n) routing).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS intent_router_terms (
    term_id         INT         GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    namespace       TEXT        NOT NULL
                                CHECK (namespace IN (
                                    'brand_alias_override',
                                    'brand_stopword',
                                    'nl_cue_en',
                                    'attr_cue',
                                    'category_noun',
                                    'device_placeholder',
                                    'tech_spec_exclusion',
                                    'model_code_prefix',
                                    'unit_suffix',
                                    'cir_color',
                                    'cir_attribute'
                                )),
    pattern         TEXT        NOT NULL CHECK (btrim(pattern) <> ''),
    canonical_value TEXT        NOT NULL,
    canonical_label TEXT,       -- Human-readable English display label (e.g., 'Red', 'Beige' for cir_color)
    match_mode      TEXT        NOT NULL DEFAULT 'auto'
                                CHECK (match_mode IN ('auto', 'substring', 'ascii_word')),
    priority        SMALLINT    NOT NULL DEFAULT 100,
    source          TEXT        NOT NULL DEFAULT 'search_ops'
                                CHECK (source IN ('pim_etl', 'query_log_mine', 'search_ops')),
    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (namespace, pattern)
);

COMMENT ON TABLE intent_router_terms IS
    'Database-managed English e-commerce dictionaries for the <1 ms Aho-Corasick Intent Router and Track B CIR color/attribute parser (zero hardcoded backend lists).';
COMMENT ON COLUMN intent_router_terms.priority IS
    'Lower integer wins during overlap/deduplication (e.g., 20 multi-word shade > 40 specific shade > 80 base color; 50 brand override > 100 PIM default).';

-- -----------------------------------------------------------------------------
-- 7. intent_router_policies — Database-Driven RRF Weights & Selective Gating
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS intent_router_policies (
    intent_code  TEXT        PRIMARY KEY,
    w_kw         REAL        NOT NULL CHECK (w_kw >= 0.0 AND w_kw <= 1.0),
    w_vec        REAL        NOT NULL CHECK (w_vec >= 0.0 AND w_vec <= 1.0),
    rrf_k        SMALLINT    NOT NULL DEFAULT 60 CHECK (rrf_k > 0),
    gate_rerank  BOOLEAN     NOT NULL DEFAULT FALSE,
    rerank_top_n SMALLINT    NOT NULL DEFAULT 30 CHECK (rerank_top_n >= 0),
    description  TEXT        NOT NULL DEFAULT '',
    params_json  JSONB       NOT NULL DEFAULT '{}'::jsonb,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE intent_router_policies IS
    'Database-managed 5-class Intent Router weights (w_kw, w_vec, rrf_k), Selective Gating (gate_rerank, rerank_top_n), and classification thresholds.';
COMMENT ON COLUMN intent_router_policies.gate_rerank IS
    'TRUE = invoke in-SQL ai.rank() semantic reranker by default; FALSE = bypass ai.rank() via Selective Gating to save latency and Vertex AI quota.';

-- -----------------------------------------------------------------------------
-- 8. v_intent_router_dictionary — Unified Deterministic Router Dictionary View
-- -----------------------------------------------------------------------------
-- Uses SECURITY INVOKER so caller privileges apply cleanly under IAM auth.
-- Unifies:
--   (a) Active brand_dictionary entries (brand_name + aliases), trimmed of
--       whitespace/quotes, char_length >= 2, excluding active brand_stopword.
--   (b) Active brand_alias_override entries emitted under namespace = 'brand'
--       (priority < 100 deterministically overrides PIM entries).
--   (c) All other active intent_router_terms namespaces.
-- Deterministic DISTINCT ON guarantees a unique (namespace, pattern) pair.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_intent_router_dictionary
WITH (security_invoker = true) AS
WITH brand_raw AS (
    SELECT
        lower(btrim(u.raw_term))              AS raw_pattern,
        lower(btrim(u.raw_term, E' \t\r\n"')) AS clean_pattern,
        btrim(bd.brand_name, E' \t\r\n"')     AS canonical_value
    FROM brand_dictionary AS bd
    CROSS JOIN LATERAL unnest(
        array_prepend(bd.brand_name, COALESCE(bd.aliases, ARRAY[]::text[]))
    ) AS u(raw_term)
    WHERE bd.is_active = TRUE
      AND u.raw_term IS NOT NULL
),
active_brand_stopwords AS (
    SELECT lower(btrim(pattern)) AS stop_pattern
    FROM intent_router_terms
    WHERE namespace = 'brand_stopword'
      AND is_active = TRUE
),
unified AS (
    -- (a) Active MDM brands from brand_dictionary (stopword-filtered)
    SELECT
        'brand'::text              AS namespace,
        br.clean_pattern           AS pattern,
        br.canonical_value         AS canonical_value,
        br.canonical_value         AS canonical_label,
        'auto'::text               AS match_mode,
        100::smallint              AS priority,
        'pim_etl'::text            AS source
    FROM brand_raw AS br
    WHERE char_length(br.clean_pattern) >= 2
      AND NOT EXISTS (
          SELECT 1
          FROM active_brand_stopwords AS sw
          WHERE sw.stop_pattern = br.raw_pattern
             OR sw.stop_pattern = br.clean_pattern
      )

    UNION ALL

    -- (b) Curated brand alias overrides (emitted under namespace = 'brand')
    SELECT
        'brand'::text              AS namespace,
        lower(btrim(t.pattern))    AS pattern,
        t.canonical_value          AS canonical_value,
        COALESCE(t.canonical_label, t.canonical_value) AS canonical_label,
        t.match_mode               AS match_mode,
        t.priority                 AS priority,
        t.source                   AS source
    FROM intent_router_terms AS t
    WHERE t.namespace = 'brand_alias_override'
      AND t.is_active = TRUE
      AND char_length(btrim(t.pattern)) >= 2

    UNION ALL

    -- (c) All other active intent_router_terms vocabularies
    SELECT
        t.namespace                AS namespace,
        lower(btrim(t.pattern))    AS pattern,
        t.canonical_value          AS canonical_value,
        t.canonical_label          AS canonical_label,
        t.match_mode               AS match_mode,
        t.priority                 AS priority,
        t.source                   AS source
    FROM intent_router_terms AS t
    WHERE t.is_active = TRUE
      AND t.namespace NOT IN ('brand_stopword', 'brand_alias_override')
)
SELECT DISTINCT ON (namespace, pattern)
    namespace,
    pattern,
    canonical_value,
    canonical_label,
    match_mode,
    priority,
    source
FROM unified
ORDER BY namespace, pattern, priority ASC, canonical_value ASC;

COMMENT ON VIEW v_intent_router_dictionary IS
    'SECURITY INVOKER read-only dictionary unifying active brand_dictionary (stopword-filtered), brand_alias_override, and active intent_router_terms for <1 ms Intent Router & CIR loading.';
