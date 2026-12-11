"""Comprehensive offline API contract tests covering ALL 20 locked NovaCart endpoints."""

from __future__ import annotations

import io
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.services.embedding.base import EmbeddingProvider, EmbeddingResult
from app.services.vision_cropper import CentroidRouteResult, CropResult


class _StubEmbedder(EmbeddingProvider):
    @property
    def profile_id(self) -> str:
        return "unified_ge2"

    @property
    def model_id(self) -> str:
        return "gemini-embedding-2"

    @property
    def dim(self) -> int:
        return 768

    @property
    def endpoint_region(self) -> str:
        return "global"

    def embed_text(self, text: str) -> EmbeddingResult:
        return EmbeddingResult(
            vector=[1.0 / (768**0.5)] * 768,
            dim=768,
            model_id="gemini-embedding-2",
            profile_id="unified_ge2",
            endpoint_region="global",
            wan_rtt_ms=65.0,
            modality="text",
            metadata={"wan_hop": "us-west1 -> global", "mrl_client_l2_normalized": True},
        )

    def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> EmbeddingResult:
        return EmbeddingResult(
            vector=[1.0 / (768**0.5)] * 768,
            dim=768,
            model_id="gemini-embedding-2",
            profile_id="unified_ge2",
            endpoint_region="global",
            wan_rtt_ms=72.0,
            modality="image",
        )

    def embed_cir(
        self, image_bytes: bytes, modifier_text: str, mime_type: str = "image/jpeg"
    ) -> EmbeddingResult:
        return EmbeddingResult(
            vector=[1.0 / (768**0.5)] * 768,
            dim=768,
            model_id="gemini-embedding-2",
            profile_id="unified_ge2",
            endpoint_region="global",
            wan_rtt_ms=80.0,
            modality="cir_interleaved",
        )


def _sample_product_row(pid: int = 9843211, price: float = 349.0, color: str = "red") -> dict[str, Any]:
    return {
        "product_id": pid,
        "sku_code": f"NC-HERO-{pid}",
        "title": "Breville Quiet Espresso Machine 15-Bar",
        "description": "Compact low-noise espresso machine with stainless steel thermoblock.",
        "specs_short": "Breville Quiet Espresso Machine | 15-bar | Low noise 52dB",
        "specs_json": {"pressure": "15-bar", "material": "stainless steel"},
        "image_gcs_uri": f"gs://example-novacart-bucket/catalog-images/{pid}.jpg",
        "l1_category_id": 40,
        "l1_category_name": "Kitchen & Dining",
        "l2_category_id": 4002,
        "l2_category_name": "Coffee, Espresso & Small Kitchen Appliances",
        "brand_id": 12,
        "brand_name": "Breville",
        "color_group": color,
        "fulfillment_badge": "Express 24h",
        "price_usd": price,
        "original_price_usd": price + 50.0,
        "promo_badge": "Best Seller",
        "stock_qty": 32,
        "stock_status": "IN_STOCK",
        "stock_factor": 1.0,
        "sales_30d": 145,
        "sales_norm": 0.85,
        "rating_avg": 4.8,
        "rating_count": 210,
        "rating_norm": 0.92,
        "cvr_norm": 0.78,
        "biz_score": 0.86,
        "flash_sale_flag": False,
        "vec_sim": 0.84,
        "vec_rank": 1,
        "lex_score": 4.2,
        "lex_rank": 1,
        "lex_hit": True,
        "rrf_score": 0.0163,
        "embedding_model_id": "gemini-embedding-2",
        "embedding_dim": 768,
        "is_active": True,
    }


class _SmartMockCursor:
    """Routes parameterized SQL statements to realistic NovaCart PG18 mock result sets."""

    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state
        self._rows: list[dict[str, Any]] = []

    def execute(self, sql: str, params: Any = None) -> None:
        s = " ".join(sql.split()).lower()
        self._rows = []

        if s.startswith(("savepoint", "release savepoint", "rollback to savepoint")):
            return
        if s.startswith("set local google_ml_integration.enable_ai_function_acceleration"):
            flag = s.split("=")[-1].strip()
            self._state.setdefault("smart_batch_accel_sequence", []).append(flag)
            return
        if "as warmup_ok" in s:
            self._state["warmup_calls"] = self._state.get("warmup_calls", 0) + 1
            self._rows = [{"warmup_ok": "ok"}]
            return
        if "pg_stat_force_next_flush" in s or "pg_stat_clear_snapshot" in s:
            return
        if "from v_intent_router_dictionary" in s:
            self._rows = list(self._state["terms"])
            return
        if "from intent_router_policies" in s:
            self._rows = list(self._state["policies"])
            return
        if "select 1 as ok" in s:
            self._rows = [{"ok": 1, "db": "novacart_search", "pg_version": "PostgreSQL 18.0 AlloyDB Express"}]
            return
        if "count(*)::int as total_skus from product_catalog" in s and "in_stock_skus" not in s:
            self._rows = [{"total_skus": 10000}]
            return
        if "in_stock_skus" in s:
            self._rows = [{"total_skus": 10000, "in_stock_skus": 9450, "min_usd": 4.99, "max_usd": 1999.00}]
            return
        if "group by pc.l1_category_id" in s:
            self._rows = [{"l1_category_id": 40, "category_name": "Kitchen & Dining", "sku_count": 1000, "empirical_sim_floor": 0.56}]
            return
        if "group by pc.l2_category_id" in s:
            self._rows = [{"l2_category_id": 4002, "l1_category_id": 40, "category_name": "Coffee & Espresso", "sku_count": 210}]
            return
        if "from brand_dictionary as bd join product_catalog" in s:
            self._rows = [{"brand_id": 12, "brand_name": "Breville", "aliases": ["Breville USA"], "sku_count": 42}]
            return
        if "group by color_group" in s:
            self._rows = [{"color_group": "black", "sku_count": 1800}, {"color_group": "red", "sku_count": 420}]
            return
        if "group by fulfillment_badge" in s:
            self._rows = [{"fulfillment_badge": "Express 24h", "sku_count": 5200}]
            return

        # EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
        if s.startswith("explain"):
            if "iceberg_order_history" in s:
                plan = [{
                    "Planning Time": 0.85,
                    "Execution Time": 42.1,
                    "Plan": {
                        "Node Type": "Custom Scan",
                        "Custom Plan Provider": "columnar scan",
                        "Relation Name": "iceberg_order_history",
                        "Shared Hit Blocks": 120,
                        "Shared Read Blocks": 4,
                    },
                }]
            else:
                plan = [{
                    "Planning Time": 1.12,
                    "Execution Time": 14.5,
                    "Plan": {
                        "Node Type": "Limit",
                        "Shared Hit Blocks": 480,
                        "Shared Read Blocks": 20,
                        "Plans": [
                            {
                                "Node Type": "Custom Scan",
                                "Custom Plan Provider": "ScaNN",
                                "Index Name": "idx_pv_multimodal_scann",
                                "Relation Name": "product_vectors",
                                "Scan Method": "Bitmap assisted vector Scan",
                                "Rows Removed by Filter": 0,
                            },
                            {
                                "Node Type": "Index Scan",
                                "Index Name": "idx_pc_bm25",
                                "Relation Name": "product_catalog",
                            },
                        ],
                    },
                }]
            self._rows = [{"QUERY PLAN": plan}]
            return

        # Recall audit
        if "evaluate_query_recall(" in s:
            self._rows = [{
                "id": 1,
                "recall": 0.96,
                "ann_execution_time": 4.2,
                "ground_truth_execution_time": 46.8,
                "index_type": "scann",
            }]
            return
        if "::text as vec_txt from product_vectors" in s:
            self._rows = [{"vec_txt": "[" + ",".join(["0.036"] * 768) + "]"}]
            return

        # Express telemetry queries
        if "pct_of_2gb_free_tier" in s:
            self._rows = [{
                "database_name": "novacart_search",
                "db_size_bytes": 293601280,
                "db_size_mb": 280.0,
                "db_size_pretty": "280 MB",
                "pct_of_2gb_free_tier": 13.67,
                "pct_of_20gb_express_cap": 1.37,
                "storage_budget_status": "OPTIMAL (< 400 MB target)",
            }]
            return
        if "as access_method" in s and "pg_total_relation_size" in s:
            self._rows = [
                {"relation_name": "product_vectors", "access_method": "heap", "total_bytes": 173015040, "total_mb": 165.0, "total_pretty": "165 MB", "heap_pretty": "95 MB", "indexes_pretty": "70 MB", "est_rows": 10000},
                {"relation_name": "iceberg_order_history", "access_method": "iceberg", "total_bytes": 0, "total_mb": 0.0, "total_pretty": "0 bytes", "heap_pretty": "0 bytes", "indexes_pretty": "0 bytes", "est_rows": 250000},
            ]
            return
        if "from pg_settings" in s:
            self._rows = [
                {"name": "google_columnar_engine.enabled", "setting": "on"},
                {"name": "google_columnar_engine.enable_iceberg_reads", "setting": "on"},
                {"name": "google_columnar_engine.memory_size_in_mb", "setting": "400"},
                {"name": "google_ml_integration.enable_ai_function_acceleration", "setting": "on"},
                {"name": "scann.enable_inline_filtering", "setting": "on"},
            ]
            return
        if "from pg_extension" in s:
            self._rows = [
                {"extname": "alloydb_scann", "extversion": "0.2.0"},
                {"extname": "google_ml_integration", "extversion": "1.5.0"},
                {"extname": "pg_textsearch", "extversion": "1.0.0"},
                {"extname": "pg_trgm", "extversion": "1.6"},
                {"extname": "vector", "extversion": "0.8.0"},
            ]
            return
        if "google_columnar_engine_memory_available()" in s:
            self._rows = [{"avail": 312}]
            return
        if "from g_columnar_relations" in s:
            self._rows = [{
                "database_name": "novacart_search",
                "schema_name": "public",
                "relation_name": "iceberg_order_history",
                "status": "USABLE",
                "total_block_count": 48,
                "invalid_block_count": 0,
                "invalid_percentage": 0.0,
            }]
            return
        if "from pg_stat_user_tables" in s and "storage_options" in s:
            self._rows = [{
                "table_name": "product_live_signals",
                "storage_options": ["fillfactor=80"],
                "index_count": 1,
                "n_live_tup": 10000,
                "n_dead_tup": 12,
                "n_tup_ins": 10000,
                "n_tup_upd": 50,
                "n_tup_hot_upd": 50,
                "hot_update_ratio_pct": 100.0,
            }]
            return
        if "from pg_stat_user_tables" in s:
            upd = self._state["hot_upd_counter"]
            self._rows = [
                {"relname": "product_live_signals", "n_tup_upd": upd, "n_tup_hot_upd": upd},
                {"relname": "product_vectors", "n_tup_upd": 0, "n_tup_hot_upd": 0},
            ]
            return
        if "from pg_attribute" in s and "storage_status" in s:
            self._rows = [
                {"table_name": "product_vectors", "column_name": "multimodal_embedding", "attstorage": "e", "storage_status": "PASS (STORAGE EXTERNAL)"},
                {"table_name": "product_vectors", "column_name": "image_embedding", "attstorage": "e", "storage_status": "PASS (STORAGE EXTERNAL)"},
                {"table_name": "category_centroids", "column_name": "centroid_embedding", "attstorage": "e", "storage_status": "PASS (STORAGE EXTERNAL)"},
            ]
            return
        if "from pg_attribute" in s:
            self._rows = [
                {"relname": "product_vectors", "attname": "multimodal_embedding", "attstorage": "e"},
                {"relname": "product_vectors", "attname": "image_embedding", "attstorage": "e"},
                {"relname": "category_centroids", "attname": "centroid_embedding", "attstorage": "e"},
            ]
            return
        if "from pg_stat_activity" in s:
            self._rows = [{"client_connections": 2, "active_client_queries": 1, "idle_client_connections": 1, "max_connections": 200}]
            return

        # Flash-sale HOT update
        if s.startswith("update product_live_signals"):
            self._state["hot_upd_counter"] += 1
            self._rows = [{
                "product_id": params[-1],
                "price_usd": 599.00,
                "original_price_usd": 849.00,
                "promo_badge": "Flash Sale",
                "stock_qty": 25,
                "stock_status": "IN_STOCK",
                "stock_factor": 1.0,
                "flash_sale_flag": True,
                "updated_at": datetime.now(timezone.utc),
            }]
            return

        # Ultimate Best Combo SQL
        if "review_consensus" in s and "ai_if_passed" in s:
            if self._state.get("force_combo_error"):
                raise RuntimeError("Preview AI function temporarily throttled")
            self._rows = [{
                **_sample_product_row(9843211, price=349.0),
                "bm25_score": 5.1,
                "ai_if_passed": True,
                "ai_rank_score": 0.94,
                "iceberg_units_30d": 128,
                "iceberg_revenue_30d_usd": 44672.00,
                "iceberg_return_rate_12m_pct": 2.45,
                "verified_review_sample_count": 15,
                "verified_review_avg_rating": 4.82,
                "ai_review_consensus": "Shoppers praise the whisper-quiet 52dB pump and durable steel chassis; minor critique is small water tank.",
            }]
            return

        # Smart-Batched ai.if() batch query
        if "as ai_if_passed from candidate_rows" in s:
            pids = list(params[0])
            self._rows = [
                {
                    "product_id": pid,
                    "sku_code": f"NC-DORM-{pid}",
                    "title": f"Compact Kettle #{pid}",
                    "price_usd": 39.99,
                    "input_pos": idx + 1,
                    "ai_if_passed": (idx % 2 == 0),
                }
                for idx, pid in enumerate(pids)
            ]
            return

        # AI Catalog Studio
        if "from target_sku as t" in s and "ai.classify" in s:
            self._rows = [{
                "product_id": params[0],
                "sku_code": "NC-HERO-9843211",
                "title": "HydroPeak 20oz Insulated Travel Mug",
                "brand_name": "HydroPeak",
                "price_usd": 29.95,
                "occasion_tags": ["Commute", "Outdoor", "Giftable"],
                "extracted_specs_json": {"material": "stainless steel", "capacity_or_size": "20oz"},
                "buyer_pitch": "Double-wall vacuum insulation keeps beverages hot or iced all day with a leakproof commuter lid.",
            }]
            return
        if "from vendor_input as v" in s:
            self._rows = [{
                "price_usd": params[1],
                "predicted_category": "Kitchen & Dining",
                "occasion_tags": ["Commute", "Kitchen", "Giftable"],
                "extracted_specs_json": {"brand": "HydroPeak", "material": "stainless steel", "dimensions_or_capacity": "20oz"},
                "buyer_pitch": "Leakproof 20oz stainless steel travel mug built for all-day temperature retention.",
            }]
            return
        if "max(product_id)" in s:
            self._rows = [{"next_id": 9900001}]
            return
        if "select brand_id from brand_dictionary" in s:
            self._rows = [{"brand_id": 12}]
            return
        if "with ins_catalog as" in s:
            self._rows = [{
                "product_id": 9900001,
                "sku_code": params[1],
                "title": params[2],
                "price_usd": 29.95,
                "stock_qty": 25,
                "stock_status": "IN_STOCK",
            }]
            return

        # Smart Compare
        if "as ai_comparison_verdict" in s:
            self._rows = [{
                "compared_count": 2,
                "sku_metrics_json": [
                    {
                        "product_id": 9843211, "sku_code": "DYSON-V15", "title": "Dyson V15 Detect",
                        "brand_name": "Dyson", "price_usd": 749.0, "original_price_usd": 849.0,
                        "stock_qty": 45, "stock_status": "IN_STOCK", "rating_avg": 4.9,
                        "units_sold_12m": 1200, "return_rate_12m_pct": 1.8,
                    },
                    {
                        "product_id": 9843212, "sku_code": "DYSON-V12", "title": "Dyson V12 Slim",
                        "brand_name": "Dyson", "price_usd": 599.0, "original_price_usd": 699.0,
                        "stock_qty": 38, "stock_status": "IN_STOCK", "rating_avg": 4.8,
                        "units_sold_12m": 1450, "return_rate_12m_pct": 2.1,
                    },
                ],
                "ai_comparison_verdict": "Best Overall Pick: Dyson V15 Detect (1.8% return rate). Best Value Pick: Dyson V12 Slim ($150 lower).",
            }]
            return

        # Iceberg Product Analytics & Review Pulse & Radar
        if "pg_total_relation_size('iceberg_" in s:
            self._rows = [{"sz": 0}]
            return
        if "as total_orders_12m" in s:
            self._state["iceberg_analytics_db_calls"] = self._state.get("iceberg_analytics_db_calls", 0) + 1
            self._rows = [{
                "total_orders_12m": 420,
                "units_sold_12m": 510,
                "gross_revenue_12m_usd": 177990.0,
                "returned_units_12m": 12,
                "return_rate_12m_pct": 2.35,
                "units_sold_30d": 58,
                "gross_revenue_30d_usd": 20242.0,
            }]
            return
        if "as return_reason" in s and "returned_orders" in s:
            self._rows = [{"return_reason": "Changed Mind", "returned_orders": 8, "returned_units": 9}]
            return
        if "with monthly_orders as" in s:
            self._rows = [{"order_month": "2026-11-01", "order_count": 45, "units_sold": 58, "gross_revenue_usd": 20242.0, "returned_units": 1, "return_rate_pct": 1.72}]
            return
        if "group by oh.region" in s:
            self._rows = [{"region": "US-West", "order_count": 180, "units_sold": 220, "gross_revenue_usd": 76780.0, "return_rate_pct": 2.1}]
            return
        if "from ai.forecast(" in s:
            raise RuntimeError("ai.forecast model timesfm_v2 not registered on Express Preview")
        if "with calendar_180d as" in s:
            self._rows = [
                {"forecast_date": "2026-12-12", "predicted_units": 2.4, "lower_bound_90": 0.5, "upper_bound_90": 4.3, "cumulative_demand": 2.4, "current_stock_qty": 32, "current_price_usd": 349.0, "projected_stockout_flag": False, "cumulative_restock_value_usd": 0.0},
                {"forecast_date": "2026-12-13", "predicted_units": 35.0, "lower_bound_90": 20.0, "upper_bound_90": 50.0, "cumulative_demand": 37.4, "current_stock_qty": 32, "current_price_usd": 349.0, "projected_stockout_flag": True, "cumulative_restock_value_usd": 1884.6},
            ]
            return
        if "as buyer_consensus_summary" in s:
            self._state["review_pulse_db_calls"] = self._state.get("review_pulse_db_calls", 0) + 1
            summary_lim = int(params[1]) if params and len(params) >= 2 else 12
            sentiment_lim = int(params[2]) if params and len(params) >= 3 else 8
            self._state["review_pulse_last_limits"] = (summary_lim, sentiment_lim)
            pos = max(0, sentiment_lim - 2)
            neu = 1 if sentiment_lim >= 2 else 0
            neg = max(0, sentiment_lim - pos - neu)
            pos_pct = round((pos / sentiment_lim) * 100.0, 1) if sentiment_lim else 0.0
            neg_pct = round((neg / sentiment_lim) * 100.0, 1) if sentiment_lim else 0.0
            neu_pct = round(max(0.0, 100.0 - pos_pct - neg_pct), 1)
            self._rows = [{
                "product_id": params[0],
                "sku_code": "NC-HERO-9843211",
                "title": "Breville Quiet Espresso Machine 15-Bar",
                "brand_name": "Breville",
                "price_usd": 349.0,
                "stock_status": "IN_STOCK",
                "analyzed_review_count": sentiment_lim,
                "summary_review_count": summary_lim,
                "avg_verified_rating": 4.75,
                "positive_count": pos,
                "neutral_count": neu,
                "negative_count": neg,
                "positive_pct": pos_pct,
                "neutral_pct": neu_pct,
                "negative_pct": neg_pct,
                "buyer_consensus_summary": "Verified buyers highlight whisper-quiet brewing and rich crema; a few wish for a larger reservoir.",
            }]
            return
        if "from iceberg_customer_reviews" in s and "review_title" in s and "limit 6" in s:
            self._rows = [{
                "review_id": 5001,
                "rating": 5,
                "review_date": "2026-12-01",
                "review_title": "Quiet and built like a tank",
                "review_text": "Makes café-grade espresso every morning without waking anyone up.",
                "verified_purchase": True,
            }]
            return
        if "as stockout_risk_usd" in s:
            self._state["iceberg_radar_db_calls"] = self._state.get("iceberg_radar_db_calls", 0) + 1
            self._rows = [{
                "product_id": 9843211, "sku_code": "DYSON-V15", "title": "Dyson V15 Detect",
                "brand_name": "Dyson", "l1_category_id": 10, "l1_category_name": "Electronics & Appliances",
                "price_usd": 599.0, "original_price_usd": 849.0, "stock_qty": 12,
                "stock_status": "LOW_STOCK", "promo_badge": "Flash Sale", "flash_sale_flag": True,
                "units_sold_30d": 42, "gross_revenue_30d_usd": 25158.0, "units_sold_12m": 450,
                "gross_revenue_12m_usd": 269550.0, "return_rate_12m_pct": 1.9,
                "days_of_supply_est": 8.6, "stockout_risk_usd": 17970.0,
            }]
            return
        if "from iceberg_window as iw" in s:
            self._rows = [{
                "product_id": 9843211, "sku_code": "DYSON-V15", "title": "Dyson V15 Detect",
                "brand_name": "Dyson", "l1_category_id": 10, "l1_category_name": "Electronics & Appliances",
                "image_gcs_uri": "gs://example-novacart-bucket/catalog-images/9843211.jpg",
                "price_usd": 599.0, "stock_qty": 12, "stock_status": "LOW_STOCK",
                "order_count": 110, "units_sold": 125, "gross_revenue_usd": 74875.0,
                "returned_units": 3, "return_rate_pct": 2.4, "primary_return_reason": "Packaging Damaged",
            }]
            return

        # Capped count
        if "as capped_count" in s:
            self._rows = [{"capped_count": 42, "is_capped": False}]
            return

        # Single product lookup
        if "where pc.product_id = %s::bigint" in s:
            if int(params[0]) == 404404:
                self._rows = []
            else:
                self._rows = [_sample_product_row(int(params[0]))]
            return

        # Hybrid / Visual / PK hydration
        if "from unnest(%s::bigint[])" in s and "as page_pos" in s:
            self._rows = [_sample_product_row(int(pid), price=149.0) for pid in params[0]]
            return
        if "from fused as f" in s or "from vis_ranked as r" in s:
            self._rows = [
                _sample_product_row(9843211, price=99.0, color="red"),
                _sample_product_row(9843212, price=115.0, color="red"),
            ]
            return
        if "from iceberg_order_history as oh where oh.product_id = any" in s:
            self._rows = [{"product_id": 9843211, "iceberg_units_30d": 95, "iceberg_revenue_30d_usd": 33155.0, "iceberg_return_rate_12m_pct": 2.1}]
            return
        if "ai.agg_summarize(review_body)" in s:
            self._rows = [{"product_id": 9843211, "verified_review_sample_count": 10, "verified_review_avg_rating": 4.8, "ai_review_consensus": "Durable and quiet."}]
            return

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _StubAlloyDBPool:
    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state
        self.last_wake_ms: float | None = 1420.5
        self.wake_count: int = 1

    def start(self) -> None:
        return None

    def close(self) -> None:
        return None

    def get_express_telemetry(self) -> dict[str, Any]:
        return {
            "ip_type": "PSC",
            "database": "novacart_search",
            "prepare_threshold": None,
            "pool_min_size": 0,
            "pool_max_size": 16,
            "auto_pause_safe": True,
            "last_wake_ms": self.last_wake_ms,
            "wake_count": self.wake_count,
        }

    def health_check(self) -> dict[str, Any]:
        return {
            "status": "OK",
            "latency_ms": 4.2,
            "details": {"database": "novacart_search", "product_count": 10000, "last_wake_ms": self.last_wake_ms},
        }

    @contextmanager
    def read_transaction(self, **kwargs):
        self._state.setdefault("read_tx_timeouts", []).append(kwargs.get("statement_timeout_ms"))
        yield _SmartMockCursor(self._state)

    @contextmanager
    def write_transaction(self, **kwargs):
        yield _SmartMockCursor(self._state)


class _StubVisionCropper:
    def detect_and_crop(self, raw_image_bytes: bytes) -> CropResult:
        return CropResult(
            cropped_jpeg_bytes=raw_image_bytes,
            cropped_image_b64="AAAA",
            crop_applied=True,
            detected_objects=[{"name": "Sneaker", "score": 0.94}],
            ignored_background_objects=["Floor"],
            selected_label="Sneaker",
            selected_score=0.94,
            normalized_bbox=[{"x": 0.1, "y": 0.1}, {"x": 0.9, "y": 0.9}],
            vision_latency_ms=48.0,
        )

    def route_category_centroids(self, image_embedding: list[float], softmax_temperature: float | None = None) -> CentroidRouteResult:
        return CentroidRouteResult(
            tier="TIER_1_INLINE_FILTER",
            p_top1=0.93,
            softmax_temperature=0.015,
            centroid_query_ms=1.4,
            inline_filter_l1_id=30,
            top3_categories=[{
                "category_id": 30,
                "category_name": "Footwear & Bags",
                "best_l2_id": 3001,
                "best_l2_name": "Running & Athletic Shoes",
                "cos_sim": 0.86,
                "confidence_prob": 0.93,
                "empirical_sim_floor": 0.55,
                "sample_count": 1800,
            }],
            category_chips=[{"category_id": 30, "label": "Footwear & Bags", "recommended": True}],
            tau_l1_min=0.55,
        )


@pytest.fixture
def api_client(test_settings: Settings, sample_router_terms, sample_router_policies):
    app = create_app(test_settings)
    mock_state: dict[str, Any] = {
        "terms": sample_router_terms,
        "policies": sample_router_policies,
        "hot_upd_counter": 10,
        "force_combo_error": False,
    }
    stub_db = _StubAlloyDBPool(mock_state)
    stub_embedder = _StubEmbedder()
    stub_vision = _StubVisionCropper()

    # Wire offline stubs across all services
    app.state.db = stub_db
    app.state.embedder = stub_embedder
    app.state.vision_cropper = stub_vision
    app.state.circuit_breaker._db = stub_db
    app.state.search_engine._db = stub_db
    app.state.search_engine._embedder = stub_embedder
    app.state.search_engine._vision = stub_vision
    app.state.search_engine._load_preset_photo_bytes = lambda _k: _make_tiny_jpeg()
    app.state.ai_functions._db = stub_db
    app.state.ai_functions._embedder = stub_embedder
    app.state.iceberg_analytics._db = stub_db
    app.state.diagnostics._db = stub_db
    app.state.diagnostics._embedder = stub_embedder
    app.state.intent_router.load_from_records(sample_router_terms, sample_router_policies, source="test_seed")
    app.state._mock_state = mock_state

    with TestClient(app) as client:
        yield client


def _make_tiny_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (220, 40, 40)).save(buf, format="JPEG")
    return buf.getvalue()


class TestAllLockedEndpoints:
    def test_health_default_zero_db_and_deep_probe(self, api_client: TestClient) -> None:
        r = api_client.get("/api/v1/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "OK"
        assert body["cache_backend"] == "memory"
        assert body["alloydb"]["status"] == "IDLE_READY"
        assert body["alloydb"]["details"]["auto_pause_safe"] is True
        assert body["ai_functions_model_id"] == "gemini-2.5-flash"
        assert body["ranker_model"] == "semantic-ranker-fast-005"

        r_deep = api_client.get("/api/v1/health?deep=true")
        assert r_deep.status_code == 200
        assert r_deep.json()["alloydb"]["status"] == "OK"
        assert r_deep.json()["alloydb"]["details"]["product_count"] == 10000

    def test_catalog_facets_and_presets(self, api_client: TestClient) -> None:
        r_facets = api_client.get("/api/v1/catalog/facets")
        assert r_facets.status_code == 200
        f = r_facets.json()
        assert f["total_skus"] == 10000
        assert f["price_range_usd"]["max_usd"] == 1999.0
        assert len(f["categories"]) >= 1

        r_photos = api_client.get("/api/v1/presets/query-photos")
        assert r_photos.status_code == 200
        assert len(r_photos.json()["photos"]) == 6

        r_scen = api_client.get("/api/v1/presets/demo-scenarios")
        assert r_scen.status_code == 200
        sc = r_scen.json()
        for grp in ("best_combo", "ai_search", "ai_functions", "direct_iceberg"):
            assert len(sc[grp]) >= 3

    def test_hybrid_search_pagination_and_ai_if_filter(self, api_client: TestClient) -> None:
        # 1. BM25 + Unified Gemini Embedding 2 + Chaos 429 Circuit Breaker
        r = api_client.post(
            "/api/v1/search/text",
            json={
                "query": "noise cancelling wireless headphones for long flights under $200",
                "lexical_mode": "bm25",
                "chaos_mode": "429",
            },
        )
        assert r.status_code == 200
        data = r.json()
        assert len(data["items"]) == 2
        assert data["xray"]["intent"] == "NATURAL_LANGUAGE"
        assert data["xray"]["ai_rank_status"] == "FALLBACK_RRF"
        assert data["xray"]["active_embedding_model"] == "gemini-embedding-2"
        assert data["xray"]["active_vector_column"] == "multimodal_embedding"
        assert data["xray"]["active_filters"]["max_price_usd"] == 200.0
        assert data["xray"]["cache_backend"] == "memory"

        # 2. Cached Top-300 Pagination + Live PK Hydration
        pool_key = data["pagination"]["pool_key"]
        r_page = api_client.get(f"/api/v1/search/page?pool_key={pool_key}&page=1&page_size=2")
        assert r_page.status_code == 200
        assert r_page.json()["xray"]["cache_status"] == "POOL_HIT"
        assert r_page.json()["xray"]["ai_calls"] == 0

        # 3. Optional Smart-Batched ai.if() Semantic Filter
        r_aif = api_client.post(
            "/api/v1/search/text",
            json={
                "query": "compact kitchen gadgets safe for college dorm rooms under $75",
                "ai_filter_prompt": "safe for college dorm room with no open coils",
                "smart_batching": True,
                "bypass_cache": True,
            },
        )
        assert r_aif.status_code == 200
        assert r_aif.json()["xray"]["ai_filter"]["status"] == "APPLIED"
        assert r_aif.json()["xray"]["ai_filter"]["candidates_passed"] == 1

    def test_image_cir_dual_track_and_multipart(self, api_client: TestClient) -> None:
        r = api_client.post(
            "/api/v1/search/image-cir",
            json={
                "preset_photo_key": "preset_02_messy_sneaker_floor.jpg",
                "modifier_text": "red under $120",
                "cir_mode": "dual_track",
            },
        )
        assert r.status_code == 200
        d = r.json()
        assert d["mode"] == "dual_track_cir"
        assert d["track_b_extraction"]["target_color"] == "red"
        assert d["track_b_extraction"]["max_price_usd"] == 120.0
        assert d["color_price_accuracy"]["combined_pass_pct"] == 100.0
        assert d["centroid_routing"]["tier"] == "TIER_1_INLINE_FILTER"

        # Multipart image upload
        r_mp = api_client.post(
            "/api/v1/search/image-cir",
            files={"file": ("shoe.jpg", _make_tiny_jpeg(), "image/jpeg")},
            data={"modifier_text": "matte black under $150", "cir_mode": "dual_track"},
        )
        assert r_mp.status_code == 200
        assert r_mp.json()["track_b_extraction"]["target_color"] == "black"

    def test_ultimate_combo_single_sql_and_graceful_fallback(self, api_client: TestClient) -> None:
        r = api_client.post(
            "/api/v1/search/combo",
            json={
                "query": "quiet espresso machine under $400 with strong durability reviews and trending 30-day sales",
                "smart_batching": True,
                "include_explain": True,
            },
        )
        assert r.status_code == 200
        d = r.json()
        assert d["execution_mode"] == "SINGLE_COMPOSITE_SQL"
        assert d["max_price_usd"] == 400.0
        assert len(d["items"]) == 1
        assert d["items"][0]["iceberg_units_30d"] == 128
        assert "whisper-quiet" in d["items"][0]["ai_review_consensus"]

        # Simulate Preview AI function error -> graceful fallback returns HTTP 200 + telemetry
        api_client.app.state._mock_state["force_combo_error"] = True
        r_fb = api_client.post(
            "/api/v1/search/combo",
            json={"query": "quiet espresso machine under $400"},
        )
        assert r_fb.status_code == 200
        fb = r_fb.json()
        assert fb["execution_mode"] == "DEGRADED_FALLBACK"
        assert len(fb["degraded_stages"]) >= 1
        assert len(fb["items"]) >= 1

    def test_ai_functions_workbench_endpoints(self, api_client: TestClient) -> None:
        mock_state = api_client.app.state._mock_state
        mock_state["read_tx_timeouts"] = []
        mock_state["smart_batch_accel_sequence"] = []
        mock_state["warmup_calls"] = 0

        # Smart Batch Benchmark (warm-up + OFF first + ON second on same session, 90s timeout)
        r_bench = api_client.post(
            "/api/v1/ai/smart-batch-benchmark",
            json={
                "query": "compact kitchen gadgets under $75",
                "criterion": "safe for college dorm",
                "product_ids": [101, 102, 103, 104],
                "candidate_count": 4,
            },
        )
        assert r_bench.status_code == 200
        b = r_bench.json()
        assert b["status"] == "OK"
        assert b["candidate_count"] == 4
        assert b["consistency_pct"] == 100.0
        assert b["warmup_ms"] >= 0.0
        assert b["smart_batch_off_ms"] == b["unbatched_ms"]
        assert b["smart_batch_on_ms"] == b["batched_ms"]
        assert mock_state["warmup_calls"] == 1
        assert mock_state["smart_batch_accel_sequence"] == ["off", "on"]
        assert 90000 in mock_state["read_tx_timeouts"]

        # AI Catalog Studio (Existing SKU + Raw Blurb + Live 3-table Publish, 90s timeout)
        mock_state["read_tx_timeouts"] = []
        r_cs1 = api_client.post("/api/v1/ai/catalog-studio", json={"product_id": 9843211})
        assert r_cs1.status_code == 200
        assert "Commute" in r_cs1.json()["occasion_tags"]
        assert 90000 in mock_state["read_tx_timeouts"]

        r_cs2 = api_client.post(
            "/api/v1/ai/catalog-studio",
            json={
                "raw_blurb": "HydroPeak 20oz Stainless Travel Mug, leakproof lid, BPA free.",
                "title": "HydroPeak 20oz Travel Mug",
                "price_usd": 29.95,
                "publish_live_sku": True,
            },
        )
        assert r_cs2.status_code == 200
        cs2 = r_cs2.json()
        assert cs2["predicted_category"] == "Kitchen & Dining"
        assert cs2["published_sku"]["product_id"] == 9900001
        assert cs2["published_sku"]["tables_written"] == [
            "product_catalog",
            "product_vectors",
            "product_live_signals",
        ]

        # Smart Compare
        r_cmp = api_client.post(
            "/api/v1/ai/compare",
            json={"product_ids": [9843211, 9843212], "shopper_priority": "lowest return rate"},
        )
        assert r_cmp.status_code == 200
        cmp = r_cmp.json()
        assert cmp["compared_count"] == 2
        assert cmp["iceberg_grounded"] is True
        assert "Best Overall Pick" in cmp["ai_comparison_verdict"]

    def test_product_detail_iceberg_analytics_review_pulse_and_radar(self, api_client: TestClient) -> None:
        mock_state = api_client.app.state._mock_state

        # Product Detail (200 + 404)
        assert api_client.get("/api/v1/products/9843211").status_code == 200
        assert api_client.get("/api/v1/products/404404").status_code == 404

        # Product Iceberg Analytics + 30d Forecast Fallback + 60s epoch-aware caching
        r_ia = api_client.get("/api/v1/products/9843211/iceberg-analytics?horizon_days=30")
        assert r_ia.status_code == 200
        ia = r_ia.json()
        assert ia["gross_revenue_12m_usd"] == 177990.0
        assert ia["explain_proof"]["columnar_engine_used"] is True
        assert ia["explain_proof"]["iceberg_local_disk_bytes"] == 0
        assert ia["demand_forecast"]["method"] == "SQL_SEASONAL_MOVING_AVERAGE"
        assert ia["demand_forecast"]["projected_stockout_date"] == "2026-12-13"
        assert ia["demand_forecast"]["friction_note"] is not None
        assert ia["cache_hit"] is False
        assert mock_state["iceberg_analytics_db_calls"] == 1

        # Second call hits 60s cache (0 extra DB queries)
        r_ia2 = api_client.get("/api/v1/products/9843211/iceberg-analytics?horizon_days=30")
        assert r_ia2.status_code == 200
        assert r_ia2.json()["cache_hit"] is True
        assert mock_state["iceberg_analytics_db_calls"] == 1

        # Product Iceberg Review AI Pulse: capped to top 8 sentiment / top 12 summary + 300s cache + 90s SQL timeout
        mock_state["read_tx_timeouts"] = []
        r_rp = api_client.get("/api/v1/products/9843211/review-pulse")
        assert r_rp.status_code == 200
        rp = r_rp.json()
        assert rp["status"] == "OK"
        assert rp["analyzed_review_count"] == 8
        assert rp["summary_review_count"] == 12
        assert mock_state["review_pulse_last_limits"] == (12, 8)
        assert 90000 in mock_state["read_tx_timeouts"]
        assert rp["positive_pct"] + rp["neutral_pct"] + rp["negative_pct"] == pytest.approx(100.0)
        assert rp["iceberg_reviews_local_disk_bytes"] == 0
        assert rp["cache_hit"] is False
        assert mock_state["review_pulse_db_calls"] == 1

        # Repeat open serves from 300s CacheStore in <5ms with 0 DB queries
        r_rp2 = api_client.get("/api/v1/products/9843211/review-pulse")
        assert r_rp2.status_code == 200
        assert r_rp2.json()["cache_hit"] is True
        assert mock_state["review_pulse_db_calls"] == 1

        # Lakehouse Merchandising Radar + 60s epoch-aware caching
        r_rad = api_client.get("/api/v1/iceberg/radar?lookback_days=90&low_stock_threshold=25")
        assert r_rad.status_code == 200
        rad = r_rad.json()
        assert rad["iceberg_orders_local_disk_bytes"] == 0
        assert rad["total_stockout_risk_usd"] == 17970.0
        assert len(rad["revenue_leaderboard"]) == 1
        assert rad["cache_hit"] is False
        assert mock_state["iceberg_radar_db_calls"] == 1

        r_rad2 = api_client.get("/api/v1/iceberg/radar?lookback_days=90&low_stock_threshold=25")
        assert r_rad2.status_code == 200
        assert r_rad2.json()["cache_hit"] is True
        assert mock_state["iceberg_radar_db_calls"] == 1

        # Flash-sale mutation bumps signals_epoch -> invalidates iceberg-analytics & radar caches cleanly
        r_fs_inv = api_client.post(
            "/api/v1/demo/flash-sale",
            json={"product_id": 9843211, "action": "restock_flash_sale", "price_usd": 599.0},
        )
        assert r_fs_inv.status_code == 200
        r_ia3 = api_client.get("/api/v1/products/9843211/iceberg-analytics?horizon_days=30")
        assert r_ia3.json()["cache_hit"] is False
        assert mock_state["iceberg_analytics_db_calls"] == 2
        r_rad3 = api_client.get("/api/v1/iceberg/radar?lookback_days=90&low_stock_threshold=25")
        assert r_rad3.json()["cache_hit"] is False
        assert mock_state["iceberg_radar_db_calls"] == 2

    def test_flash_sale_hot_diagnostics_and_router_reload(self, api_client: TestClient) -> None:
        # Flash-Sale HOT Update
        r_fs = api_client.post(
            "/api/v1/demo/flash-sale",
            json={"product_id": 9843211, "action": "restock_flash_sale", "price_usd": 599.0},
        )
        assert r_fs.status_code == 200
        fs = r_fs.json()
        assert fs["hot_update_verified"] is True
        assert fs["zero_vector_churn_verified"] is True
        assert fs["product_vectors_stats"]["delta_tup_upd"] == 0

        # Chaos toggle
        assert api_client.post("/api/v1/demo/chaos", json={"chaos_mode": "429"}).json()["chaos_mode"] == "429"
        assert api_client.get("/api/v1/demo/chaos").json()["chaos_mode"] == "429"
        assert api_client.post("/api/v1/demo/chaos", json={"chaos_mode": "normal"}).json()["chaos_mode"] == "normal"

        # EXPLAIN ANALYZE (Search ScaNN Inline + Iceberg Columnar)
        r_exp = api_client.post(
            "/api/v1/diagnostics/explain",
            json={"target": "search", "query": "quiet espresso machine under $400", "lexical_mode": "bm25"},
        )
        assert r_exp.status_code == 200
        ex = r_exp.json()
        assert ex["scann_used"] is True
        assert ex["bitmap_assisted_vector_scan"] is True
        assert ex["bm25_index_used"] is True

        r_exp_ice = api_client.post(
            "/api/v1/diagnostics/explain",
            json={"target": "iceberg_analytics", "product_id": 9843211},
        )
        assert r_exp_ice.status_code == 200
        assert r_exp_ice.json()["columnar_engine_used"] is True
        assert r_exp_ice.json()["iceberg_scan_used"] is True

        # Recall@50 Audit
        r_rec = api_client.post("/api/v1/diagnostics/recall", json={"top_k": 50})
        assert r_rec.status_code == 200
        assert r_rec.json()["target_met"] is True
        assert r_rec.json()["recall_pct"] == 96.0

        # AlloyDB Express Telemetry (verifies 3 unified vector columns use STORAGE EXTERNAL)
        r_et = api_client.get("/api/v1/diagnostics/express-telemetry")
        assert r_et.status_code == 200
        et = r_et.json()
        assert et["db_size_mb"] == 280.0
        assert et["all_vectors_external"] is True
        assert et["active_extensions"]["pg_trgm"] == "1.6"
        assert et["vector_index_label"] == "ScaNN SQ8 (Multimodal + Visual)"
        audited_cols = {item["column_name"] for item in et["vector_storage_audit"]}
        assert audited_cols == {"multimodal_embedding", "image_embedding", "centroid_embedding"}
        assert et["columnar_engine_cap_mb"] == 400
        assert et["express_lifecycle"]["last_wake_ms"] == 1420.5

        # Intent Router Hot-Reload
        r_rel = api_client.post("/api/v1/admin/intent-router/reload")
        assert r_rel.status_code == 200
        assert r_rel.json()["status"] == "OK"
        assert r_rel.json()["stats"]["policy_count"] == 5
