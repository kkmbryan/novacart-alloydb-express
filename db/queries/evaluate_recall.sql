-- =============================================================================
-- NovaCart | Phase 2A — Native ScaNN Recall@50 Audit (evaluate_query_recall)
-- =============================================================================
-- Covers:  UC-12 — Live ScaNN Recall@50 >= 95% verification & latency/recall
--          Pareto benchmarking on the 10,000-SKU AlloyDB Express corpus.
--
-- Prerequisites:
--   1. `vector` and `alloydb_scann` extensions active (01_extensions.sql).
--   2. `enable_indexscan = on` (if OFF, PostgreSQL bypasses ScaNN and reports
--      artificial 1.0 recall).
--   3. Runtime backend IAM user holds `GRANT TEMPORARY ON DATABASE` and
--      `GRANT EXECUTE ON FUNCTION evaluate_query_recall(...)` (05_grants.sql).
--
-- PRODUCTION DBA GUARDRAIL:
--   `evaluate_query_recall()` executes `CREATE TEMP TABLE` internally to compare
--   ScaNN ANN results against exact brute-force KNN:
--     - On this 10,000-SKU AlloyDB Express showcase: runs safely on the Primary
--       in milliseconds.
--     - On multi-million-SKU Standard Edition production: ALWAYS execute on a
--       cloned test cluster Primary (never live production Primary or read-only
--       Read Pools).
--
-- 10,000-SKU ScaNN Presets (`num_leaves = 100`, `quantizer = 'SQ8'`):
--   - Tuned Balanced Preset (Target Recall@50 >= 0.95):
--       '{"scann.num_leaves_to_search": 25, "scann.pre_reordering_num_neighbors": 250}'::json
--   - High-Recall Preset (Target Recall@50 >= 0.98):
--       '{"scann.num_leaves_to_search": 40, "scann.pre_reordering_num_neighbors": 400}'::json
--   - Low-Probe Pareto Comparison Preset:
--       '{"scann.num_leaves_to_search": 4, "scann.pre_reordering_num_neighbors": 60}'::json
--
-- Parameters:
--   $1::text — Vector SQL query string constructed strictly from validated
--              numeric vector components (NEVER unsanitized user text!), e.g.:
--                SELECT product_id
--                FROM product_vectors
--                WHERE is_active = TRUE
--                ORDER BY multimodal_embedding <=> '[0.0123,...]'::vector(768)
--                LIMIT 50
--   $2::json — ScaNN query-time JSON configuration preset (see above)
-- =============================================================================

SELECT
    id,
    query,
    configurations,
    recall,
    ann_execution_time,
    ground_truth_execution_time,
    CASE
        WHEN ann_execution_time > 0
        THEN ROUND((ground_truth_execution_time / ann_execution_time)::numeric, 2)
        ELSE NULL
    END AS speedup_ratio,
    index_type,
    CASE
        WHEN recall >= 0.95 THEN 'PASS (Recall@50 >= 95%)'
        ELSE 'TUNE_NUM_LEAVES_TO_SEARCH'
    END AS audit_status
FROM evaluate_query_recall(
    $1::text,
    $2::json,
    ARRAY['scann']::text[]
);
