-- =============================================================================
-- NovaCart | Phase 2A — Step 3: Post-Load ScaNN SQ8 (10k SKUs), B-Tree &
--                               Dual-Track Lexical Indexes
-- =============================================================================
-- CRITICAL EXECUTION ORDER:
--   Run this script STRICTLY AFTER bulk COPY BINARY ingestion (10,000 SKUs)
--   and db/seed/06_intent_router_seed.sql complete!
--   Why?
--     1. ScaNN K-means partitioning (num_leaves = 100 ~= sqrt(10,000), ~100
--        vectors/leaf) MUST train Voronoi centroids on the populated 10k-SKU
--        vector distribution. Building ScaNN on an empty table degrades recall.
--     2. Building GIN (tsvector, pg_trgm), BM25 (pg_textsearch), and B-tree
--        indexes post-COPY produces compact, unfragmented index pages well
--        within AlloyDB Express's 2 GB Free Tier / 20 GB storage cap.
--
-- HOT-UPDATE INVARIANT (UC-11):
--   `product_live_signals` intentionally has ZERO secondary indexes here.
--   Only its PRIMARY KEY (`product_live_signals_pkey`) exists so flash-sale
--   price/stock updates execute as ~100% PostgreSQL HOT updates with zero
--   vector or lexical index write amplification.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. product_vectors — Co-Located B-Tree Indexes for ScaNN Inline Filtering
-- -----------------------------------------------------------------------------
-- Allow PostgreSQL to build compact TIDBitmaps on `product_vectors` alone so
-- AlloyDB ScaNN activates `Bitmap assisted vector Scan` (Inline Filtering)
-- with zero cross-table join post-filter recall starvation.
CREATE INDEX IF NOT EXISTS idx_pv_l1_cat
    ON product_vectors (l1_category_id);

CREATE INDEX IF NOT EXISTS idx_pv_l2_cat
    ON product_vectors (l2_category_id);

CREATE INDEX IF NOT EXISTS idx_pv_brand
    ON product_vectors (brand_id);

CREATE INDEX IF NOT EXISTS idx_pv_color
    ON product_vectors (color_group);

CREATE INDEX IF NOT EXISTS idx_pv_is_active
    ON product_vectors (is_active);

CREATE INDEX IF NOT EXISTS idx_pv_active_l1
    ON product_vectors (is_active, l1_category_id);

CREATE INDEX IF NOT EXISTS idx_pv_active_color
    ON product_vectors (is_active, color_group);

-- -----------------------------------------------------------------------------
-- 2. product_vectors — ScaNN SQ8 (Multimodal + Visual) Indexes (10,000 SKUs)
-- -----------------------------------------------------------------------------
-- AlloyDB Express 10k-SKU Tuning (Unified gemini-embedding-2, 768-d):
--   num_leaves = 100 (~sqrt(10,000), ~100 vectors/leaf), quantizer = 'SQ8'.
--   Compact ~46 MB combined ScaNN SQ8 (Multimodal + Visual) index footprint
--   fits comfortably inside Express's 4 GB RAM (1 vCPU) buffer pool and 2 GB
--   Free Tier storage budget.
--
--   Pair at query time with transaction-scoped SET LOCAL overrides (Managed
--   Connection Pooling safe — never session-level SET):
--     SET LOCAL scann.num_leaves_to_search = 25;
--     SET LOCAL scann.pre_reordering_num_neighbors = 250;
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_pv_multimodal_scann
    ON product_vectors
    USING scann (multimodal_embedding cosine)
    WITH (num_leaves = 100, quantizer = 'SQ8');

CREATE INDEX IF NOT EXISTS idx_pv_image_scann
    ON product_vectors
    USING scann (image_embedding cosine)
    WITH (num_leaves = 100, quantizer = 'SQ8');

-- -----------------------------------------------------------------------------
-- 3. product_catalog — Dual-Track Lexical Indexes (GA vs. Native BM25)
-- -----------------------------------------------------------------------------
-- [GA Track] Standard PostgreSQL English tsvector GIN
CREATE INDEX IF NOT EXISTS idx_pc_search_tsv
    ON product_catalog
    USING gin (search_tsv);

-- [GA Track] PostgreSQL built-in pg_trgm trigram GIN for exact SKU/model codes
--            (RTX 5080, Dyson V15, WH-1000XM5, NC-HERO-0012) and typo-tolerant
--            English substring & word_similarity recovery (zero custom AlloyDB
--            flag required). Supports LIKE '%...%', ILIKE, %, and <%.
CREATE INDEX IF NOT EXISTS idx_pc_trgm
    ON product_catalog
    USING gin (search_text_nfkc gin_trgm_ops);

-- [BM25 Track] Native pg_textsearch BM25 full-text index (English stemming)
--              Always bind explicitly in parameterized SQL via:
--                search_text_nfkc <@> to_bm25query($2::text, 'idx_pc_bm25')
CREATE INDEX IF NOT EXISTS idx_pc_bm25
    ON product_catalog
    USING bm25 (search_text_nfkc)
    WITH (text_config = 'english', k1 = 1.2, b = 0.75);

-- Structured attribute B-trees for lexical pre-filtering & merchandising analytics
CREATE INDEX IF NOT EXISTS idx_pc_l1_cat
    ON product_catalog (l1_category_id);

CREATE INDEX IF NOT EXISTS idx_pc_brand
    ON product_catalog (brand_id);

-- -----------------------------------------------------------------------------
-- 4. intent_router_terms — Partial B-Tree Index for Fast Startup / Hot-Reload
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_irt_active_ns_prio
    ON intent_router_terms (namespace, priority)
    WHERE is_active = TRUE;

-- -----------------------------------------------------------------------------
-- 5. Refresh Planner Statistics Across All 7 Operational OLTP Tables
-- -----------------------------------------------------------------------------
-- Ensures PostgreSQL immediately picks Bitmap assisted vector Scan, GIN, and
-- BM25 index plans after bulk ingestion.
ANALYZE brand_dictionary;
ANALYZE product_catalog;
ANALYZE product_vectors;
ANALYZE product_live_signals;
ANALYZE category_centroids;
ANALYZE intent_router_terms;
ANALYZE intent_router_policies;
