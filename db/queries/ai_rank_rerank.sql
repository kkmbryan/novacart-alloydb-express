-- =============================================================================
-- NovaCart | Phase 2A — In-SQL Semantic Reranking via ai.rank() (UC-03, UC-05)
-- =============================================================================
-- Model:   Parameterized reranker model_id (default fallback:
--          'semantic-ranker-fast-004', pre-registered in PG18
--          google_ml.model_info_view; also supports testing
--          'semantic-ranker-fast-005' or 'semantic-ranker-default-004')
-- Covers:  UC-03 (Selective Gating bypass telemetry), UC-05 (In-SQL ai.rank()
--          reranking + < 200 ms HTTP 429 Circuit Breaker fallback to RRF)
--
-- Selective Gating & Cost Governance:
--   - Governed by `intent_router_policies.gate_rerank`: invoked for
--     NATURAL_LANGUAGE queries (e.g., "ergonomic lumbar support office chair
--     for tall people under $350") and skipped for EXACT_SKU_MODEL /
--     BRAND_CATEGORY hits to cut Ranking API spend & tail latency.
--   - Operates strictly on bounded Top-25..30 RRF candidates using compact
--     (< 150-token) English snippets (`title | brand_name | specs_short`).
--
-- Managed Connection Pooling & < 200 ms Circuit Breaker Guardrail:
--   Always wrap in a short read-only transaction with SET LOCAL timeout
--   paired with the backend HTTP 429 Circuit Breaker:
--     BEGIN READ ONLY;
--     SET LOCAL statement_timeout = '200ms';
--     -- Execute query below; on timeout / 429, rollback & serve RRF directly --
--     COMMIT;
--
-- Verified AlloyDB PG18 ai.rank() Signature (google_ml_integration 1.6.5):
--   ai.rank(
--       model_id      => varchar,  -- e.g., 'semantic-ranker-fast-004' or 'semantic-ranker-fast-005'
--       search_string => text,     -- raw English shopper query
--       documents     => text[],   -- candidate snippets ordered 1..N
--       top_n         => int       -- cutoff (NULL returns all N scored)
--   ) RETURNS TABLE (index int, score real)  -- `index` is 1-based!
--
-- Parameters:
--   $1::text      — Raw English shopper query
--   $2::bigint[]  — Ordered Top-25..30 product_ids from RRF (1-based ORDINALITY)
--   $3::int       — top_n cutoff (e.g., 30; pass NULL to score all candidates)
--   $4::text      — Reranker model_id (e.g., 'semantic-ranker-fast-004' or
--                   'semantic-ranker-fast-005'; pass NULL to default to
--                   'semantic-ranker-fast-004')
-- =============================================================================

WITH
-- Step 1: Hydrate compact < 150-token candidate documents via PK lookup,
--         preserving exact 1-based RRF order (`ref_idx`) for ai.rank().
candidates AS (
    SELECT
        u.ref_idx::int AS ref_idx,
        pc.product_id,
        TRIM(
            CONCAT_WS(
                ' | ',
                pc.title,
                COALESCE(bd.brand_name, 'Generic'),
                LEFT(NULLIF(pc.specs_short, ''), 240)
            )
        ) AS doc_text
    FROM UNNEST($2::bigint[]) WITH ORDINALITY AS u(product_id, ref_idx)
    JOIN product_catalog AS pc
        ON pc.product_id = u.product_id
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
),

-- Step 2: Invoke database-native cross-encoder reranking via AlloyDB ai.rank()
reranked AS (
    SELECT
        r.index::int  AS ref_idx,
        r.score::real AS ai_rank_score
    FROM ai.rank(
        model_id      => COALESCE(NULLIF(btrim($4::text), ''), 'semantic-ranker-fast-004')::varchar,
        search_string => $1::text,
        documents     => (SELECT ARRAY_AGG(c.doc_text ORDER BY c.ref_idx) FROM candidates AS c),
        top_n         => $3::int
    ) AS r
)

-- Step 3: Map 1-based ai.rank() index back to product_id & compute rank lift
SELECT
    c.product_id,
    c.ref_idx AS rrf_pos,
    r.ai_rank_score,
    ROW_NUMBER() OVER (ORDER BY r.ai_rank_score DESC, c.ref_idx ASC)::int AS rerank_pos,
    (c.ref_idx - ROW_NUMBER() OVER (ORDER BY r.ai_rank_score DESC, c.ref_idx ASC))::int AS rank_delta
FROM candidates AS c
JOIN reranked AS r
    ON r.ref_idx = c.ref_idx
ORDER BY r.ai_rank_score DESC, c.ref_idx ASC;
