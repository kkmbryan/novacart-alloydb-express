"""Static SQL parameterization, ScaNN planner safety, and zero-hardcoding security audits."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.ai_functions import (
    CATALOG_STUDIO_BLURB_SQL,
    CATALOG_STUDIO_EXISTING_SQL,
    CATALOG_STUDIO_INSERT_SQL,
    SMART_COMPARE_SQL,
)
from app.services.diagnostics import format_vector_strict
from app.services.iceberg_analytics import (
    PRODUCT_ICEBERG_MONTHLY_SQL,
    RADAR_LEADERBOARD_SQL,
    RADAR_RISK_SQL,
    REVIEW_AI_PULSE_SQL,
    SQL_MOVING_AVG_FORECAST_SQL,
)
from app.services.ranking import AI_RANK_SQL
from app.services.search_engine import (
    build_ai_if_batch_sql,
    build_capped_count_sql,
    build_combo_search_sql,
    build_high_sales_probe_sql,
    build_hybrid_search_sql,
    build_visual_cir_sql,
    vector_to_pg_literal,
)

BACKEND_SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "backend"


class TestSQLSafetyAndPlannerInvariants:
    def test_hybrid_search_ga_and_bm25_planner_safety_and_injection_resistance(self) -> None:
        vec_lit = vector_to_pg_literal([0.01] * 768)
        sqli = "espresso'; DROP TABLE product_catalog; --"
        bad_color = "red' OR '1'='1"

        for mode in ("ga", "bm25"):
            built = build_hybrid_search_sql(
                lexical_mode=mode,
                vec_literal=vec_lit,
                query_tsv=sqli,
                query_trgm=sqli,
                w_kw=0.35,
                w_vec=0.65,
                vector_column="multimodal_embedding",
                l1_category_id=40,
                colors=[bad_color],
                min_price_usd=25.0,
                max_price_usd=400.0,
                in_stock_only=True,
            )
            sql_upper = built.sql.upper()
            # Zero ScaNN planner traps
            assert "AS MATERIALIZED" not in sql_upper
            assert "ILIKE" not in sql_upper
            assert "PLAINTO_TSQUERY('SIMPLE'" not in sql_upper
            # Zero SQL injection interpolation — malicious strings live strictly in params!
            assert "DROP TABLE" not in sql_upper
            assert bad_color not in built.sql
            assert sqli in built.params
            assert bad_color.lower() in built.params
            # Exact placeholder count matches params count
            assert built.sql.count("%s") == len(built.params)
            if mode == "bm25":
                assert "to_bm25query(%s::text, 'idx_pc_bm25')" in built.sql
            else:
                assert "websearch_to_tsquery('english', %s::text)" in built.sql
                assert "pc.search_text_nfkc LIKE %s::text" in built.sql
                assert "word_similarity(%s::text, pc.search_text_nfkc)" in built.sql

    def test_visual_cir_and_combo_sql_parameterization(self) -> None:
        vec_lit = vector_to_pg_literal([0.02] * 768)
        sqli_prompt = "quiet'; DELETE FROM product_vectors; --"

        vis = build_visual_cir_sql(
            vector_column="multimodal_embedding",
            vec_literal=vec_lit,
            l1_category_id=30,
            color_group="red'; --",
            min_price_usd=50.0,
            max_price_usd=150.0,
            in_stock_only=True,
        )
        assert vis.sql.count("%s") == len(vis.params)
        assert "DELETE FROM" not in vis.sql.upper()
        assert "red'; --" not in vis.sql

        combo = build_combo_search_sql(
            vec_literal=vec_lit,
            query_text=sqli_prompt,
            query_tsv=sqli_prompt,
            query_trgm=sqli_prompt,
            ai_filter_prompt=sqli_prompt,
            w_kw=0.20,
            w_vec=0.80,
            max_price_usd=400.0,
            min_price_usd=100.0,
            top_k=5,
            ranker_model="semantic-ranker-fast-005",
            lexical_mode="bm25",
            l1_category_id=40,
        )
        assert "DELETE FROM" not in combo.sql.upper()
        assert "AS MATERIALIZED" not in combo.sql.upper()
        assert "pv.multimodal_embedding" in combo.sql
        assert "iceberg_order_history" in combo.sql
        assert "iceberg_customer_reviews" in combo.sql
        assert "ai.if(" in combo.sql
        assert "ai.rank(" in combo.sql
        assert "ai.agg_summarize(" in combo.sql
        # Check exact unescaped %s placeholder count (ignoring %%s inside format() strings)
        unescaped_placeholders = len(re.findall(r"(?<!%)%s", combo.sql))
        assert unescaped_placeholders == len(combo.params)

    def test_capped_count_and_invalid_vector_column_rejected(self) -> None:
        cnt = build_capped_count_sql(
            lexical_mode="bm25",
            query_tsv="headphones",
            query_trgm="headphones",
            max_price_usd=200.0,
        )
        assert cnt.sql.count("%s") == len(cnt.params)
        assert "LIMIT 1001" in cnt.sql
        assert "ORDER BY pc.search_text_nfkc <@> to_bm25query(%s::text, 'idx_pc_bm25') ASC" in cnt.sql

        # Verify GA pg_trgm LIKE wildcard escaping (% and _ and \)
        cnt_ga = build_capped_count_sql(
            lexical_mode="ga",
            query_tsv="100% cotton_shirt",
            query_trgm=r"100% cotton_shirt\xl",
        )
        assert cnt_ga.sql.count("%s") == len(cnt_ga.params)
        assert "pc.search_text_nfkc LIKE %s::text" in cnt_ga.sql
        assert cnt_ga.params[1] == r"%100\% cotton\_shirt\\xl%"

        with pytest.raises(ValueError, match="Unsupported vector_column"):
            build_hybrid_search_sql(
                lexical_mode="bm25",
                vec_literal="[0]",
                query_tsv="a",
                query_trgm="a",
                w_kw=0.5,
                w_vec=0.5,
                vector_column="multimodal_embedding; DROP TABLE product_vectors; --",
            )

        with pytest.raises(ValueError, match="Unsupported vector_column"):
            build_high_sales_probe_sql("evil_col")

    def test_format_vector_strict_blocks_non_finite_and_wrong_dim(self) -> None:
        good = format_vector_strict([0.1] * 768)
        assert good.startswith("[0.1000000,") and good.endswith("]")

        with pytest.raises(ValueError, match="Expected 768-d"):
            format_vector_strict([0.1] * 10)

        bad_nan = [0.1] * 767 + [float("nan")]
        with pytest.raises(ValueError, match="Non-finite"):
            format_vector_strict(bad_nan)

    def test_all_static_sql_templates_use_clean_english_schema_columns(self) -> None:
        templates = [
            AI_RANK_SQL,
            build_ai_if_batch_sql(),
            CATALOG_STUDIO_EXISTING_SQL,
            CATALOG_STUDIO_BLURB_SQL,
            CATALOG_STUDIO_INSERT_SQL,
            SMART_COMPARE_SQL,
            PRODUCT_ICEBERG_MONTHLY_SQL,
            SQL_MOVING_AVG_FORECAST_SQL,
            REVIEW_AI_PULSE_SQL,
            RADAR_RISK_SQL,
            RADAR_LEADERBOARD_SQL,
        ]
        legacy_cols = (
            "".join(["title_", "zh"]),
            "".join(["price_", "twd"]),
            "".join(["description_", "zh"]),
            "fulfillment_tags",
        )
        for sql in templates:
            lower = sql.lower()
            for col in legacy_cols:
                assert col not in lower


class TestPublicOnlyZeroHardcodingAudit:
    def test_unified_embedding_provider_contract(self, test_settings) -> None:
        from app.services.embedding import GeminiUnifiedEmbeddingProvider, build_embedding_provider

        provider = build_embedding_provider(test_settings)
        assert isinstance(provider, GeminiUnifiedEmbeddingProvider)
        assert provider.profile_id == "unified_ge2"
        assert provider.model_id == "gemini-embedding-2"
        assert provider.endpoint_region == "global"
        assert provider.dim == 768
        desc = provider.describe()
        assert desc["profile_id"] == "unified_ge2"
        assert desc["model_id"] == "gemini-embedding-2"
        assert desc["endpoint_region"] == "global"
        assert desc["dim"] == 768

    def test_backend_source_contains_zero_private_or_legacy_hardcoding(self) -> None:
        # Public-safe generic compliance patterns (character classes prevent self-matching)
        forbidden_patterns = [
            r"[a-z0-9-]+-[a-z0-9]{10}-[a-z]{2}\.a\.run\.app",
            r"\b[a-z][a-z0-9-]*-(?:databases|apigee-x)-demo[0-9a-z-]*\b",
            r"(?<![A-Za-z0-9_.-])[0-9]{12}(?![A-Za-z0-9_.-])",
            r"@(?:[a-z0-9.-]+\.)?a[l]tostrat\.com",
            r"(?<![A-Za-z0-9_./:-])(?:g[o]|c[l]|xi[d])/[A-Za-z0-9._-]{2,}",
            r"(?<![A-Za-z0-9_./:-])\b[b]/[0-9]{6,}",
            r"[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]",
            r"z[h][-_]T[W]|N[T]\$|price[_]tw[d]|title[_]z[h]|description[_]z[h]|jieb[a]",
        ]
        combined_re = re.compile("|".join(forbidden_patterns), re.IGNORECASE)

        violations: list[str] = []
        for path in BACKEND_SRC_DIR.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or ".venv" in path.parts:
                continue
            if path.suffix not in (".py", ".txt", ".yaml", ".yml", "") and path.name != "Dockerfile":
                continue
            text = path.read_text(encoding="utf-8")
            m = combined_re.search(text)
            if m:
                violations.append(f"{path.relative_to(BACKEND_SRC_DIR)} matched {m.group(0)!r}")

        assert violations == [], f"Found forbidden hardcoded/legacy references: {violations}"
