-- =============================================================================
-- NovaCart | Phase 2A — Idempotent Helper Migration: Unified English Schema
-- =============================================================================
-- Purpose:
--   Safely migrates an existing NovaCart AlloyDB Express database to:
--     1. Unified `gemini-embedding-2` (768-d) ScaNN SQ8 (Multimodal + Visual)
--        by dropping legacy `idx_pv_text_scann`, `text_embedding`, and
--        `text_embedding_model_id`.
--     2. PostgreSQL built-in `pg_trgm` (`idx_pc_trgm`, `gin_trgm_ops`) with
--        zero custom AlloyDB flags required by replacing legacy `pg_bigm` /
--        `idx_pc_bigm`.
--
-- Idempotency:
--   100% safe to run repeatedly on fresh or previously migrated databases.
-- =============================================================================

-- 1. Drop legacy split text embedding index & columns
DROP INDEX IF EXISTS idx_pv_text_scann;

ALTER TABLE product_vectors
    DROP COLUMN IF EXISTS text_embedding,
    DROP COLUMN IF EXISTS text_embedding_model_id;

-- 2. Replace legacy pg_bigm with PostgreSQL built-in pg_trgm
DROP INDEX IF EXISTS idx_pc_bigm;
DROP EXTENSION IF EXISTS pg_bigm;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_pc_trgm
    ON product_catalog
    USING gin (search_text_nfkc gin_trgm_ops);
