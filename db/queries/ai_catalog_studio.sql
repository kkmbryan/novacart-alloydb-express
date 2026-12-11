-- =============================================================================
-- NovaCart | Phase 2A — AI Catalog Studio: In-SQL Merchandising Enrichment &
--                       Live SKU Onboarding (UC-06)
-- =============================================================================
-- Covers:  UC-06 — Dynamic In-SQL Enrichment via `ai.classify()`,
--          `ai.extract()`, and `ai.generate()` executing directly inside
--          PostgreSQL 18 without external Python LLM glue code, plus atomic
--          multi-table SKU onboarding template.
--
-- Managed Connection Pooling Safety (Transaction Mode — SET LOCAL ONLY!):
--   BEGIN;
--   SET LOCAL google_ml_integration.enable_preview_ai_functions = on;
--   SET LOCAL google_ml_integration.enable_ai_function_acceleration = on;
--   -- Execute Query 1 or Query 2 below --
--   COMMIT;
-- =============================================================================


-- -----------------------------------------------------------------------------
-- QUERY 1A: Enrich an Existing Catalog SKU in One SQL Statement (UC-06)
-- -----------------------------------------------------------------------------
-- Parameters:
--   $1::bigint — Target product_id from `product_catalog`
-- -----------------------------------------------------------------------------
WITH target_sku AS (
    SELECT
        pc.product_id,
        pc.sku_code,
        pc.title,
        COALESCE(bd.brand_name, 'Generic') AS brand_name,
        pc.specs_short,
        pc.description,
        pls.price_usd,
        CONCAT_WS(
            E'\n',
            'Title: ' || pc.title,
            'Brand: ' || COALESCE(bd.brand_name, 'Generic'),
            'Price: $' || pls.price_usd::text,
            'Specs: ' || pc.specs_short,
            'Description: ' || pc.description
        ) AS enrichment_input
    FROM product_catalog AS pc
    LEFT JOIN brand_dictionary AS bd
        ON bd.brand_id = pc.brand_id
    JOIN product_live_signals AS pls
        ON pls.product_id = pc.product_id
    WHERE pc.product_id = $1::bigint
)
SELECT
    t.product_id,
    t.sku_code,
    t.title,
    t.brand_name,
    t.price_usd,
    -- 1. Multi-label merchandising occasion classification in SQL
    ai.classify(
        input       => t.enrichment_input,
        categories  => ARRAY[
            'Commute',
            'Outdoor',
            'Home Office',
            'Kitchen',
            'Fitness',
            'Giftable',
            'Travel',
            'Dorm Safe',
            'Eco-Friendly'
        ],
        output_mode => 'multi'
    ) AS occasion_tags,
    -- 2. Structured attribute JSON extraction in SQL
    ai.extract(
        input         => t.enrichment_input,
        output_schema => '{"material": {"type": "string"}, "capacity_or_size": {"type": "string"}, "key_feature": {"type": "string"}, "care_instructions": {"type": "string"}, "bpa_free_or_eco": {"type": "string"}}'
    ) AS extracted_specs_json,
    -- 3. Grounded 1-sentence buyer value pitch in SQL
    ai.generate(
        prompt => format(
            'Write one crisp, factual e-commerce value sentence (max 28 words) explaining why shoppers love this product, grounded strictly in the provided facts without inventing specs: %s',
            t.enrichment_input
        )
    ) AS buyer_pitch
FROM target_sku AS t;


-- -----------------------------------------------------------------------------
-- QUERY 1B: Enrich a Pasted Raw Vendor Blurb On-the-Fly (AI Catalog Studio)
-- -----------------------------------------------------------------------------
-- Parameters:
--   $1::text          — Raw vendor product title & description blurb
--   $2::numeric(10,2) — Proposed USD retail price
-- -----------------------------------------------------------------------------
WITH vendor_input AS (
    SELECT
        $1::text AS raw_blurb,
        $2::numeric(10,2) AS price_usd,
        format('Price: $%s | Vendor Copy: %s', $2::numeric(10,2), $1::text) AS full_text
)
SELECT
    v.price_usd,
    ai.classify(
        input       => v.full_text,
        categories  => ARRAY[
            'Electronics & Audio',
            'Home & Kitchen',
            'Office & Furniture',
            'Travel & Luggage',
            'Outdoor & Sports',
            'Apparel & Accessories',
            'Beauty & Personal Care'
        ],
        output_mode => 'single'
    ) AS predicted_category,
    ai.classify(
        input       => v.full_text,
        categories  => ARRAY[
            'Commute',
            'Outdoor',
            'Home Office',
            'Kitchen',
            'Fitness',
            'Giftable',
            'Travel',
            'Dorm Safe'
        ],
        output_mode => 'multi'
    ) AS occasion_tags,
    ai.extract(
        input         => v.full_text,
        output_schema => '{"brand": {"type": "string"}, "color": {"type": "string"}, "material": {"type": "string"}, "dimensions_or_capacity": {"type": "string"}, "key_features": {"type": "array", "items": {"type": "string"}}}'
    ) AS extracted_specs_json,
    ai.generate(
        prompt => format(
            'Rewrite this vendor copy into a clean, concise 1-sentence NovaCart storefront tagline (max 25 words, strictly factual): %s',
            v.full_text
        )
    ) AS storefront_pitch
FROM vendor_input AS v;


-- -----------------------------------------------------------------------------
-- QUERY 2: Atomic Live SKU Onboarding Insert Template (UC-06 Catalog Studio)
-- -----------------------------------------------------------------------------
-- Uses ONLY the backend IAM user's granted INSERT privilege across the 3
-- vertically isolated tables (`product_catalog`, `product_vectors`,
-- `product_live_signals`). Note: `search_tsv` is auto-generated by PostgreSQL.
--
-- Parameters:
--   $1::bigint        — New unique product_id
--   $2::text          — New unique sku_code (e.g., 'NC-STUDIO-0001')
--   $3::text          — English title
--   $4::text          — English description
--   $5::text          — Compact specs_short (< 150 tokens)
--   $6::jsonb         — Extracted specs_json (from ai.extract())
--   $7::text          — Image GCS URI / key
--   $8::smallint      — l1_category_id
--   $9::int           — l2_category_id
--   $10::int          — brand_id
--   $11::text         — Canonical color_group (nullable)
--   $12::text         — fulfillment_badge (e.g., 'Express 24h')
--   $13::text         — Lowercased NFKC search_text_nfkc
--   $14::text         — SHA-256 content_hash
--   $15::vector(768)  — multimodal_embedding (gemini-embedding-2, 768-d)
--   $16::vector(768)  — image_embedding (gemini-embedding-2, 768-d)
--   $17::text         — SHA-256 vector_hash
--   $18::numeric(10,2)— Live price_usd
--   $19::int          — Initial stock_qty
-- -----------------------------------------------------------------------------
WITH ins_catalog AS (
    INSERT INTO product_catalog (
        product_id,
        sku_code,
        title,
        description,
        specs_short,
        specs_json,
        image_gcs_uri,
        l1_category_id,
        l2_category_id,
        brand_id,
        color_group,
        fulfillment_badge,
        search_text_nfkc,
        content_hash
    )
    VALUES (
        $1::bigint,
        $2::text,
        $3::text,
        $4::text,
        $5::text,
        $6::jsonb,
        $7::text,
        $8::smallint,
        $9::int,
        $10::int,
        $11::text,
        $12::text,
        $13::text,
        $14::text
    )
    RETURNING product_id, sku_code, title
),
ins_vectors AS (
    INSERT INTO product_vectors (
        product_id,
        l1_category_id,
        l2_category_id,
        brand_id,
        color_group,
        is_active,
        multimodal_embedding,
        image_embedding,
        vector_hash
    )
    SELECT
        ic.product_id,
        $8::smallint,
        $9::int,
        $10::int,
        $11::text,
        TRUE,
        $15::vector(768),
        $16::vector(768),
        $17::text
    FROM ins_catalog AS ic
    RETURNING product_id
),
ins_signals AS (
    INSERT INTO product_live_signals (
        product_id,
        price_usd,
        original_price_usd,
        stock_qty,
        stock_status,
        stock_factor,
        promo_badge,
        flash_sale_flag
    )
    SELECT
        iv.product_id,
        $18::numeric(10,2),
        $18::numeric(10,2),
        $19::int,
        CASE
            WHEN $19::int = 0  THEN 'OUT_OF_STOCK'
            WHEN $19::int <= 10 THEN 'LOW_STOCK'
            ELSE 'IN_STOCK'
        END,
        CASE
            WHEN $19::int = 0  THEN 0.20::real
            WHEN $19::int <= 10 THEN 0.85::real
            ELSE 1.00::real
        END,
        'New Arrival',
        FALSE
    FROM ins_vectors AS iv
    RETURNING product_id, price_usd, stock_qty, stock_status
)
SELECT
    ic.product_id,
    ic.sku_code,
    ic.title,
    isig.price_usd,
    isig.stock_qty,
    isig.stock_status
FROM ins_catalog AS ic
JOIN ins_signals AS isig
    ON isig.product_id = ic.product_id;
