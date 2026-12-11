-- =============================================================================
-- NovaCart | Phase 2A — Step 6: Idempotent English Intent Router & CIR Seed
-- =============================================================================
-- Locale / Currency: 100% English + USD ($)
--
-- Execution Order:
--   1. Run AFTER 02_schema.sql and COPY BINARY bulk load (`brand_dictionary`).
--   2. Run BEFORE 03_indexes.sql (so partial index `idx_irt_active_ns_prio`
--      and `ANALYZE` cover the seeded vocabulary) and 05_grants.sql.
--
-- Architecture Invariant:
--   Zero hardcoded domain vocabularies, CIR color synonyms, model prefixes,
--   or RRF gating policies live in backend Python source code. Everything is
--   seeded into AlloyDB (`intent_router_terms` + `intent_router_policies`) and
--   loaded via `v_intent_router_dictionary` into an in-memory Aho-Corasick trie.
--
-- Idempotency:
--   100% safe to re-run repeatedly via ON CONFLICT (...) DO UPDATE.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. intent_router_policies — 5 Intent Classes, RRF Weights & Selective Gating
-- -----------------------------------------------------------------------------
INSERT INTO intent_router_policies (
    intent_code,
    w_kw,
    w_vec,
    rrf_k,
    gate_rerank,
    rerank_top_n,
    description,
    params_json
)
VALUES
    (
        'EXACT_SKU_MODEL',
        0.85,
        0.15,
        60,
        FALSE,
        0,
        'Exact SKU code or alphanumeric model identifier (Selective Gating bypasses ai.rank())',
        '{"max_tokens": 5, "boost_exact_sku": 10.0}'::jsonb
    ),
    (
        'BRAND_CATEGORY',
        0.65,
        0.35,
        60,
        FALSE,
        0,
        'Brand dictionary match paired with category noun (Selective Gating bypasses ai.rank())',
        '{"max_tokens": 4, "max_attr_hits": 1}'::jsonb
    ),
    (
        'ATTRIBUTE_SPECIFIC',
        0.45,
        0.55,
        60,
        FALSE,
        25,
        'Multi-attribute or technical specification filter query (balanced lexical + vector)',
        '{"min_attr_hits_solo": 2, "min_attr_hits_with_tokens": 1, "min_tokens": 2}'::jsonb
    ),
    (
        'NATURAL_LANGUAGE',
        0.20,
        0.80,
        60,
        TRUE,
        30,
        'Conversational, persona, pain-point, or USD budget natural-language query (ai.rank() enabled)',
        '{"min_en_words": 5, "max_attr_hits_for_en_nl": 2, "rewrite_vec_sim_threshold": 0.45}'::jsonb
    ),
    (
        'BROAD_EXPLORATORY',
        0.35,
        0.65,
        60,
        FALSE,
        25,
        'Broad exploratory category browsing or discovery query',
        '{}'::jsonb
    )
ON CONFLICT (intent_code) DO UPDATE SET
    w_kw         = EXCLUDED.w_kw,
    w_vec        = EXCLUDED.w_vec,
    rrf_k        = EXCLUDED.rrf_k,
    gate_rerank  = EXCLUDED.gate_rerank,
    rerank_top_n = EXCLUDED.rerank_top_n,
    description  = EXCLUDED.description,
    params_json  = EXCLUDED.params_json,
    updated_at   = now();

-- -----------------------------------------------------------------------------
-- 2. intent_router_terms — 11 English E-Commerce & Dual-Track CIR Namespaces
-- -----------------------------------------------------------------------------
INSERT INTO intent_router_terms (
    namespace,
    pattern,
    canonical_value,
    canonical_label,
    match_mode,
    priority,
    source,
    is_active
)
VALUES
    -- =========================================================================
    -- 2a. nl_cue_en — Conversational, persona, pain-point & USD budget triggers
    -- =========================================================================
    ('nl_cue_en', 'for small',       'for small',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for tall',        'for tall',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for dorm',        'for dorm',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'college dorm',    'college dorm',    NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for flights',     'for flights',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'long flights',    'long flights',    NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for travel',      'for travel',      NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for elderly',     'for elderly',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for seniors',     'for seniors',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for parents',     'for parents',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for kids',        'for kids',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for beginners',   'for beginners',   NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for home office', 'for home office', NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'for apartment',   'for apartment',   NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'gift for',        'gift for',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'safe for',        'safe for',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'quiet',           'quiet',           NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'energy saving',   'energy saving',   NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'best',            'best',            NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'recommend',       'recommend',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'recommended',     'recommended',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'insomnia',        'insomnia',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'relaxing',        'relaxing',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'late night',      'late night',      NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'good for',        'good for',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'looking for',     'looking for',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'without',         'without',         NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'help with',       'help with',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'back pain',       'back pain',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'neck pain',       'neck pain',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'pain',            'pain',            NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'strong durability','strong durability',NULL,'ascii_word',100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'trending',        'trending',        NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'top rated',       'top rated',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'budget',          'budget',          NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'affordable',      'affordable',      NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'under',           'under',           NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'below',           'below',           NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('nl_cue_en', 'less than',       'less than',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),

    -- =========================================================================
    -- 2b. attr_cue — English feature / technical spec cues -> ATTRIBUTE_SPECIFIC
    -- =========================================================================
    ('attr_cue', 'waterproof',        'waterproof',        NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'water resistant',   'water resistant',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'lightweight',       'lightweight',       NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ultralight',        'ultralight',        NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'carry-on',          'carry-on',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', '20-inch',           '20-inch',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', '20 inch',           '20 inch',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', '24-inch',           '24-inch',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', '28-inch',           '28-inch',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'noise cancelling',  'noise cancelling',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'noise canceling',   'noise cancelling',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'anc',               'anc',               NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'bone conduction',   'bone conduction',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'wireless',          'wireless',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'cordless',          'cordless',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'bluetooth',         'bluetooth',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'usb-c',             'usb-c',             NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'hepa',              'hepa',              NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'insulated',         'insulated',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'vacuum insulated',  'vacuum insulated',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'stainless steel',   'stainless steel',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'windproof',         'windproof',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'breathable',        'breathable',        NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ergonomic',         'ergonomic',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'lumbar support',    'lumbar support',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'rechargeable',      'rechargeable',      NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'portable',          'portable',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'foldable',          'foldable',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'compact',           'compact',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'low noise',         'low noise',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'auto-shutoff',      'auto-shutoff',      NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'dishwasher safe',   'dishwasher safe',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'bpa free',          'bpa free',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'bpa-free',          'bpa free',          NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'non-stick',         'non-stick',         NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'leather',           'leather',           NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'brushed metal',     'brushed metal',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'gddr7',             'gddr7',             NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ip55',              'ip55',              NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ip67',              'ip67',              NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ip68',              'ip68',              NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('attr_cue', 'ipx7',              'ipx7',              NULL, 'ascii_word', 100, 'pim_etl', TRUE),

    -- =========================================================================
    -- 2c. category_noun — English catalog category nouns (zero-result rescue)
    -- =========================================================================
    ('category_noun', 'espresso machine', 'espresso machine', NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'coffee maker',     'coffee maker',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'kettle',           'kettle',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'rice cooker',      'rice cooker',      NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'waffle maker',     'waffle maker',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'french press',     'french press',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'air fryer',        'air fryer',        NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'blender',          'blender',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'toaster',          'toaster',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'cookware',         'cookware',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'travel mug',       'travel mug',       NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'mug',              'mug',              NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'tumbler',          'tumbler',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'vacuum',           'vacuum',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'dehumidifier',     'dehumidifier',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'air purifier',     'air purifier',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'fan',              'fan',              NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'headphones',       'headphones',       NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'earbuds',          'earbuds',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'speaker',          'speaker',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'soundbar',         'soundbar',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'monitor',          'monitor',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'laptop',           'laptop',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'keyboard',         'keyboard',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'mouse',            'mouse',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'gpu',              'gpu',              NULL, 'ascii_word', 100, 'search_ops', TRUE),
    ('category_noun', 'graphics card',    'graphics card',    NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'desk lamp',        'desk lamp',        NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'lamp',             'lamp',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'lighting',         'lighting',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'office chair',     'office chair',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'chair',            'chair',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'desk',             'desk',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sofa',             'sofa',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'rug',              'rug',              NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'hiking backpack',  'hiking backpack',  NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'backpack',         'backpack',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'luggage',          'luggage',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'suitcase',         'suitcase',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'tote',             'tote',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'handbag',          'handbag',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'wallet',           'wallet',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'running shoes',    'running shoes',    NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sneakers',         'sneakers',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sneaker',          'sneaker',          NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'shoes',            'shoes',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'boots',            'boots',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'jacket',           'jacket',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'coat',             'coat',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'hoodie',           'hoodie',           NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'tent',             'tent',             NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sleeping bag',     'sleeping bag',     NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'yoga mat',         'yoga mat',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'dumbbell',         'dumbbell',         NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'knee brace',       'knee brace',       NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'massage gun',      'massage gun',      NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'serum',            'serum',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'moisturizer',      'moisturizer',      NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'cream',            'cream',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sunscreen',        'sunscreen',        NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'watch',            'watch',            NULL, 'ascii_word', 100, 'pim_etl',    TRUE),
    ('category_noun', 'sunglasses',       'sunglasses',       NULL, 'ascii_word', 100, 'pim_etl',    TRUE),

    -- =========================================================================
    -- 2d. device_placeholder — Colloquial nouns triggering semantic rescue
    -- =========================================================================
    ('device_placeholder', 'device',     'device',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'machine',    'machine',    NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'gadget',     'gadget',     NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'gadgets',    'gadgets',    NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'appliance',  'appliance',  NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'appliances', 'appliances', NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'thing',      'thing',      NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'gear',       'gear',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),
    ('device_placeholder', 'tool',       'tool',       NULL, 'ascii_word', 100, 'query_log_mine', TRUE),

    -- =========================================================================
    -- 2e. tech_spec_exclusion — Spec tokens NOT classified as exact model SKUs
    -- =========================================================================
    ('tech_spec_exclusion', '8gb',    '8gb',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '12gb',   '12gb',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '16gb',   '16gb',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '32gb',   '32gb',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '64gb',   '64gb',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '128gb',  '128gb',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '256gb',  '256gb',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '512gb',  '512gb',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '1tb',    '1tb',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '2tb',    '2tb',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '4k',     '4k',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '8k',     '8k',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '5g',     '5g',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '3d',     '3d',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '4d',     '4d',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', 'ip55',   'ip55',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', 'ip67',   'ip67',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', 'ip68',   'ip68',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', 'ipx7',   'ipx7',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '34db',   '34db',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '20oz',   '20oz',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '32oz',   '32oz',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '15bar',  '15bar',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '20inch', '20inch', NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '120hz',  '120hz',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('tech_spec_exclusion', '144hz',  '144hz',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),

    -- =========================================================================
    -- 2f. model_code_prefix — Model series prefixes triggering EXACT_SKU_MODEL
    -- =========================================================================
    ('model_code_prefix', 'rtx',     'rtx',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'gtx',     'gtx',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'rx',      'rx',      NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'v15',     'v15',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'v12',     'v12',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'wh-1000', 'wh-1000', NULL, 'substring',  100, 'pim_etl', TRUE),
    ('model_code_prefix', 'wf-1000', 'wf-1000', NULL, 'substring',  100, 'pim_etl', TRUE),
    ('model_code_prefix', 'airpods', 'airpods', NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'iphone',  'iphone',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'ipad',    'ipad',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'macbook', 'macbook', NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'ps5',     'ps5',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'oled',    'oled',    NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'dyson',   'dyson',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'galaxy',  'galaxy',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'pixel',   'pixel',   NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'pegasus', 'pegasus', NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'nc-hero', 'nc-hero', NULL, 'substring',  100, 'pim_etl', TRUE),
    ('model_code_prefix', 'series',  'series',  NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'gen',     'gen',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),
    ('model_code_prefix', 'pro',     'pro',     NULL, 'ascii_word', 100, 'pim_etl', TRUE),

    -- =========================================================================
    -- 2g. unit_suffix — Measurement/currency suffixes excluded from SKU parsing
    -- =========================================================================
    ('unit_suffix', 'ml',    'ml',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'l',     'l',     NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'g',     'g',     NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'kg',    'kg',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'lb',    'lb',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'lbs',   'lbs',   NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'oz',    'oz',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'cm',    'cm',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'mm',    'mm',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'inch',  'inch',  NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', '-inch', '-inch', NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'ft',    'ft',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'db',    'db',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'w',     'w',     NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'v',     'v',     NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'mah',   'mah',   NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'gb',    'gb',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'tb',    'tb',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'hz',    'hz',    NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'bar',   'bar',   NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'usd',   'usd',   NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'pack',  'pack',  NULL, 'substring', 100, 'pim_etl', TRUE),
    ('unit_suffix', 'pcs',   'pcs',   NULL, 'substring', 100, 'pim_etl', TRUE),

    -- =========================================================================
    -- 2h. cir_color — Track B Dual-Track CIR English Color Synonyms
    --     Priority tiers:
    --       20 = multi-word compound shades (matte black, wine red, rose gold)
    --       40 = specific single-word shades (crimson, charcoal, ivory, navy)
    --       80 = canonical base color names (red, black, white, beige, blue)
    -- =========================================================================
    -- Red
    ('cir_color', 'wine red',       'red',    'Red',           'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'crimson',        'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'burgundy',       'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'maroon',         'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'scarlet',        'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'cherry',         'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'ruby',           'red',    'Red',           'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'red',            'red',    'Red',           'ascii_word', 80, 'pim_etl',    TRUE),

    -- Black
    ('cir_color', 'matte black',    'black',  'Black',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'jet black',      'black',  'Black',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'charcoal',       'black',  'Black',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'obsidian',       'black',  'Black',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'onyx',           'black',  'Black',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'ebony',          'black',  'Black',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'black',          'black',  'Black',         'ascii_word', 80, 'pim_etl',    TRUE),

    -- White
    ('cir_color', 'pure white',     'white',  'White',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'snow white',     'white',  'White',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'pearl white',    'white',  'White',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'off-white',      'white',  'White',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'ivory',          'white',  'White',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'alabaster',      'white',  'White',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'white',          'white',  'White',         'ascii_word', 80, 'pim_etl',    TRUE),

    -- Beige
    ('cir_color', 'warm beige',     'beige',  'Beige',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'cream',          'beige',  'Beige',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'tan',            'beige',  'Beige',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'sand',           'beige',  'Beige',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'khaki',          'beige',  'Beige',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'oatmeal',        'beige',  'Beige',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'champagne',      'beige',  'Beige',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'taupe',          'beige',  'Beige',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'beige',          'beige',  'Beige',         'ascii_word', 80, 'pim_etl',    TRUE),

    -- Blue
    ('cir_color', 'navy blue',      'blue',   'Blue',          'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'royal blue',     'blue',   'Blue',          'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'sky blue',       'blue',   'Blue',          'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'navy',           'blue',   'Blue',          'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'cobalt',         'blue',   'Blue',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'teal',           'blue',   'Blue',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'indigo',         'blue',   'Blue',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'blue',           'blue',   'Blue',          'ascii_word', 80, 'pim_etl',    TRUE),

    -- Green
    ('cir_color', 'forest green',   'green',  'Green',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'olive green',    'green',  'Green',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'olive',          'green',  'Green',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'emerald',        'green',  'Green',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'sage',           'green',  'Green',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'mint',           'green',  'Green',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'green',          'green',  'Green',         'ascii_word', 80, 'pim_etl',    TRUE),

    -- Silver / Gray / Metallic
    ('cir_color', 'brushed metal',  'silver', 'Silver / Gray', 'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'space gray',     'silver', 'Silver / Gray', 'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'space grey',     'silver', 'Silver / Gray', 'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'dark gray',      'silver', 'Silver / Gray', 'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'metallic',       'silver', 'Silver / Gray', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'chrome',         'silver', 'Silver / Gray', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'titanium',       'silver', 'Silver / Gray', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'graphite',       'silver', 'Silver / Gray', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'slate',          'silver', 'Silver / Gray', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'silver',         'silver', 'Silver / Gray', 'ascii_word', 80, 'pim_etl',    TRUE),
    ('cir_color', 'gray',           'silver', 'Silver / Gray', 'ascii_word', 80, 'pim_etl',    TRUE),
    ('cir_color', 'grey',           'silver', 'Silver / Gray', 'ascii_word', 80, 'pim_etl',    TRUE),

    -- Pink
    ('cir_color', 'rose gold',      'pink',   'Pink',          'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'dusty pink',     'pink',   'Pink',          'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'rose',           'pink',   'Pink',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'blush',          'pink',   'Pink',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'magenta',        'pink',   'Pink',          'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'pink',           'pink',   'Pink',          'ascii_word', 80, 'pim_etl',    TRUE),

    -- Brown
    ('cir_color', 'dark brown',     'brown',  'Brown',         'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'espresso',       'brown',  'Brown',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'walnut',         'brown',  'Brown',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'chestnut',       'brown',  'Brown',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'camel',          'brown',  'Brown',         'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'chocolate',      'brown',  'Brown',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'coffee',         'brown',  'Brown',         'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'brown',          'brown',  'Brown',         'ascii_word', 80, 'pim_etl',    TRUE),

    -- Yellow / Gold
    ('cir_color', 'mustard yellow', 'yellow', 'Yellow / Gold', 'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'gold',           'yellow', 'Yellow / Gold', 'ascii_word', 40, 'pim_etl',    TRUE),
    ('cir_color', 'golden',         'yellow', 'Yellow / Gold', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'amber',          'yellow', 'Yellow / Gold', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'mustard',        'yellow', 'Yellow / Gold', 'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'yellow',         'yellow', 'Yellow / Gold', 'ascii_word', 80, 'pim_etl',    TRUE),

    -- Orange / Coral
    ('cir_color', 'burnt orange',   'orange', 'Orange',        'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'coral',          'orange', 'Orange',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'terracotta',     'orange', 'Orange',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'tangerine',      'orange', 'Orange',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'copper',         'orange', 'Orange',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'orange',         'orange', 'Orange',        'ascii_word', 80, 'pim_etl',    TRUE),

    -- Purple / Lavender
    ('cir_color', 'deep purple',    'purple', 'Purple',        'ascii_word', 20, 'search_ops', TRUE),
    ('cir_color', 'lavender',       'purple', 'Purple',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'violet',         'purple', 'Purple',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'plum',           'purple', 'Purple',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'lilac',          'purple', 'Purple',        'ascii_word', 40, 'search_ops', TRUE),
    ('cir_color', 'purple',         'purple', 'Purple',        'ascii_word', 80, 'pim_etl',    TRUE),

    -- =========================================================================
    -- 2i. cir_attribute — Track B CIR Attribute Modifiers (English)
    -- =========================================================================
    ('cir_attribute', 'waterproof',      'waterproof',      'Waterproof',      'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'water resistant', 'waterproof',      'Waterproof',      'ascii_word', 100, 'search_ops', TRUE),
    ('cir_attribute', 'lightweight',     'lightweight',     'Lightweight',     'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'ultralight',      'lightweight',     'Lightweight',     'ascii_word', 100, 'search_ops', TRUE),
    ('cir_attribute', 'wireless',        'wireless',        'Wireless',        'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'cordless',        'cordless',        'Cordless',        'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'quiet',           'quiet',           'Quiet',           'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'low noise',       'quiet',           'Quiet',           'ascii_word', 100, 'search_ops', TRUE),
    ('cir_attribute', 'portable',        'portable',        'Portable',        'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'compact',         'compact',         'Compact',         'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'foldable',        'foldable',        'Foldable',        'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'leather',         'leather',         'Leather',         'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'ergonomic',       'ergonomic',       'Ergonomic',       'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'insulated',       'insulated',       'Insulated',       'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'windproof',       'windproof',       'Windproof',       'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'breathable',      'breathable',      'Breathable',      'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'cushioned',       'cushioned',       'Cushioned',       'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'stainless steel', 'stainless steel', 'Stainless Steel', 'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'brushed metal',   'brushed metal',   'Brushed Metal',   'ascii_word', 100, 'search_ops', TRUE),
    ('cir_attribute', 'matte',           'matte',           'Matte Finish',    'ascii_word', 100, 'search_ops', TRUE),
    ('cir_attribute', 'carry-on',        'carry-on',        'Carry-On',        'ascii_word', 100, 'pim_etl',    TRUE),
    ('cir_attribute', 'commuter',        'commuter',        'Commuter',        'ascii_word', 100, 'search_ops', TRUE),

    -- =========================================================================
    -- 2j. brand_alias_override — Curated English Brand Shorthand Overrides
    -- =========================================================================
    ('brand_alias_override', 'north face', 'The North Face', 'The North Face', 'ascii_word', 50, 'search_ops', TRUE),
    ('brand_alias_override', 'tnf',        'The North Face', 'The North Face', 'ascii_word', 50, 'search_ops', TRUE),
    ('brand_alias_override', 'b&o',        'Bang & Olufsen', 'Bang & Olufsen', 'substring',  50, 'search_ops', TRUE),
    ('brand_alias_override', 'delonghi',   'De''Longhi',     'De''Longhi',     'ascii_word', 50, 'search_ops', TRUE),
    ('brand_alias_override', 'hydropeak',  'HydroPeak',      'HydroPeak',      'ascii_word', 50, 'search_ops', TRUE),

    -- =========================================================================
    -- 2k. brand_stopword — Generic / Noisy Marketplace Brand Artifacts Excluded
    -- =========================================================================
    ('brand_stopword', '"solimo"',            'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'unknown',             'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'generic',             'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'unbranded',           'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'care',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'find.',               'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'find',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'join',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'licensing',           'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'symbol',              'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'starter',             'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'rivet',               'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'buttoned down',       'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'classic accessories', 'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'the drop',            'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'the fix',             'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'good',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'best',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'now',                 'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'for',                 'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'new',                 'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'life',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'happy',               'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'essentials',          'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'elements',            'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'basic',               'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'plus',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'home',                'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE),
    ('brand_stopword', 'one',                 'STOPWORD', NULL, 'auto', 10, 'search_ops', TRUE)
ON CONFLICT (namespace, pattern) DO UPDATE SET
    canonical_value = EXCLUDED.canonical_value,
    canonical_label = EXCLUDED.canonical_label,
    match_mode      = EXCLUDED.match_mode,
    priority        = EXCLUDED.priority,
    source          = EXCLUDED.source,
    is_active       = EXCLUDED.is_active,
    updated_at      = now();
