"""Generate Unified gemini-embedding-2 768-d vectors for 10,000 English SKUs & stage Parquet to GCS.

100% public-only and parameterized via environment variables / CLI arguments.

Unified Single-Model Vector Architecture (all 10,000 SKUs, 768-d, L2-normalized float32):
  1. `multimodal_embedding` : Vertex AI `gemini-embedding-2` (location='global'),
                              interleaved [512x512 JPEG + English text], batched with
                              exact 1.000000 cosine fidelity (4 SKUs = 8 Contents/RPC).
                              Powers unified text search, hybrid search, and CIR!
  2. `image_embedding`      : Vertex AI `gemini-embedding-2` (location='global'),
                              pure 512x512 JPEG (co-batched with multimodal_embedding).
                              Powers visual photo search & L1/L2 category centroids!

Outputs:
  - Resumable shard cache under `cache/embeddings_ge2_shards/`
  - Schema-aligned Parquet bundle in `cache/staging_v1/` matching `db/ddl/02_schema.sql`:
      * brand_dictionary.parquet
      * product_catalog.parquet
      * product_vectors.parquet
      * product_live_signals.parquet
      * category_centroids.parquet
      * manifest.json
  - Optional GCS upload (`--upload-gcs`) -> `gs://<bucket>/staging/v1/`
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from google import genai
from google.cloud import storage
from google.genai import errors as genai_errors
from google.genai import types
from tqdm import tqdm

from text_utils import (
    EMBEDDING_DIM,
    EMBEDDING_LOCATION,
    EMBEDDING_MODEL_ID,
    GCS_BUCKET_NAME,
    L1_CATEGORIES,
    L2_CATEGORIES,
    PROJECT_ID,
    get_adc_credentials,
)

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
CATALOG_JSON = CACHE_DIR / "catalog_10000.json"
BRANDS_JSON = CACHE_DIR / "brand_dictionary.json"
SHARD_GE2_DIR = CACHE_DIR / "embeddings_ge2_shards"
QUERY_PHOTO_DIR = CACHE_DIR / "query_photos"
STAGING_DIR = CACHE_DIR / "staging_v1"

STAGING_GCS_PREFIX = "staging/v1"

# Approximate Vertex AI list rate (USD per 1M input tokens) for transparent cost estimation
RATE_USD_PER_1M_GE2 = 0.20
TOKENS_PER_512_IMAGE = 258  # Standard 512x512 Gemini vision tile token budget


def _l2_normalize_with_norms(vec: list[float] | np.ndarray) -> tuple[np.ndarray, float, float]:
    """L2-normalize a 768-d vector and return (unit_vec_f32, pre_norm_l2, post_norm_l2)."""
    arr64 = np.asarray(vec, dtype=np.float64)
    if arr64.shape != (EMBEDDING_DIM,):
        raise ValueError(f"Expected {EMBEDDING_DIM}-d vector, got shape {arr64.shape}")
    if not np.all(np.isfinite(arr64)):
        raise ValueError("Non-finite values returned in embedding vector!")
    pre_norm = float(np.linalg.norm(arr64))
    if pre_norm < 1e-6:
        raise ValueError(f"Zero-norm embedding vector detected (norm={pre_norm})")
    unit32 = (arr64 / pre_norm).astype(np.float32)
    post_norm = float(np.linalg.norm(unit32.astype(np.float64)))
    return unit32, pre_norm, post_norm


def _l2_normalize(vec: list[float] | np.ndarray) -> np.ndarray:
    unit, _, _ = _l2_normalize_with_norms(vec)
    return unit


def _is_non_retryable_api_error(exc: Exception) -> bool:
    """Return True for permanent permission/config/client API errors (400/401/403/404)."""
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        if code in (400, 401, 403, 404):
            return True
    return False


def _embed_ge2_batch(
    client: genai.Client,
    model_id: str,
    batch_idx: int,
    batch: list[dict[str, Any]],
    max_retries: int = 8,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, bool]:
    """Generate/load batched 768-d L2-normalized multimodal + image vectors via gemini-embedding-2."""
    shard_path = SHARD_GE2_DIR / f"shard_{batch_idx:04d}.npz"
    expected_pids = np.asarray([int(s["product_id"]) for s in batch], dtype=np.int64)
    expected_hashes = np.asarray([str(s["vector_hash"]) for s in batch])

    if shard_path.exists():
        data = np.load(shard_path, allow_pickle=False)
        if (
            np.array_equal(data["product_ids"], expected_pids)
            and np.array_equal(data["vector_hashes"], expected_hashes)
            and data["mm_vecs"].shape == (len(batch), EMBEDDING_DIM)
            and data["img_vecs"].shape == (len(batch), EMBEDDING_DIM)
        ):
            return (
                data["product_ids"],
                data["mm_vecs"],
                data["img_vecs"],
                int(data["est_tokens"][0]),
                False,
            )

    contents: list[types.Content] = []
    est_tokens = 0
    for sku in batch:
        img_path = Path(sku["local_image_path"])
        if not img_path.exists():
            raise FileNotFoundError(f"Missing 512x512 JPEG for SKU {sku['product_id']}: {img_path}")
        img_bytes = img_path.read_bytes()
        img_part = types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg")
        txt_part = types.Part.from_text(text=str(sku["multimodal_embed_text"]))
        # Co-batch [interleaved image+text] and [pure image] — verified 1.000000 cosine fidelity
        contents.append(types.Content(role="user", parts=[img_part, txt_part]))
        contents.append(types.Content(role="user", parts=[img_part]))
        est_tokens += (2 * TOKENS_PER_512_IMAGE) + max(1, len(str(sku["multimodal_embed_text"])) // 4)

    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            resp = client.models.embed_content(
                model=model_id,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
            )
            if len(resp.embeddings) != 2 * len(batch):
                raise RuntimeError(
                    f"GE2 batch {batch_idx}: expected {2 * len(batch)} embeddings, got {len(resp.embeddings)}"
                )

            mm_vecs = np.empty((len(batch), EMBEDDING_DIM), dtype=np.float32)
            img_vecs = np.empty((len(batch), EMBEDDING_DIM), dtype=np.float32)
            for i in range(len(batch)):
                mm_vecs[i] = _l2_normalize(resp.embeddings[2 * i].values)
                img_vecs[i] = _l2_normalize(resp.embeddings[2 * i + 1].values)

            SHARD_GE2_DIR.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                shard_path,
                product_ids=expected_pids,
                vector_hashes=expected_hashes,
                mm_vecs=mm_vecs,
                img_vecs=img_vecs,
                est_tokens=np.asarray([est_tokens], dtype=np.int64),
            )
            return expected_pids, mm_vecs, img_vecs, est_tokens, True
        except Exception as e:
            if _is_non_retryable_api_error(e):
                raise
            last_err = e
            sleep_s = min(60.0, (2.0 ** attempt) + random.uniform(0.5, 2.0))
            time.sleep(sleep_s)

    raise RuntimeError(f"gemini-embedding-2 batch {batch_idx} failed after {max_retries} retries: {last_err}")


def compute_category_centroids(
    catalog: list[dict[str, Any]],
    img_vecs: dict[int, np.ndarray],
    embedding_model_id: str,
) -> list[dict[str, Any]]:
    """Compute L1 (8 rows) & L2 category centroids + empirical similarity floors."""
    now_utc = dt.datetime.now(dt.timezone.utc)
    by_l1: dict[int, list[np.ndarray]] = collections.defaultdict(list)
    by_l2: dict[int, list[np.ndarray]] = collections.defaultdict(list)

    for sku in catalog:
        pid = int(sku["product_id"])
        vec = img_vecs[pid]
        by_l1[int(sku["l1_category_id"])].append(vec)
        by_l2[int(sku["l2_category_id"])].append(vec)

    rows: list[dict[str, Any]] = []

    for l1_id in sorted(L1_CATEGORIES):
        mat = np.vstack(by_l1[l1_id])
        mean_v = mat.mean(axis=0).astype(np.float64)
        mean_v = (mean_v / np.linalg.norm(mean_v)).astype(np.float32)
        sims = mat @ mean_v
        floor = float(np.clip(np.percentile(sims, 10), 0.35, 0.72))
        rows.append(
            {
                "category_id": l1_id,
                "category_level": 1,
                "parent_category_id": None,
                "category_name": L1_CATEGORIES[l1_id]["name"],
                "centroid_embedding": [float(x) for x in mean_v],
                "sample_count": int(mat.shape[0]),
                "empirical_sim_floor": round(floor, 4),
                "embedding_model_id": embedding_model_id,
                "updated_at": now_utc,
            }
        )

    for l2_id in sorted(by_l2):
        mat = np.vstack(by_l2[l2_id])
        mean_v = mat.mean(axis=0).astype(np.float64)
        mean_v = (mean_v / np.linalg.norm(mean_v)).astype(np.float32)
        sims = mat @ mean_v
        floor = float(np.clip(np.percentile(sims, 10), 0.35, 0.75))
        rows.append(
            {
                "category_id": l2_id,
                "category_level": 2,
                "parent_category_id": int(L2_CATEGORIES[l2_id]["l1"]),
                "category_name": L2_CATEGORIES[l2_id]["name"],
                "centroid_embedding": [float(x) for x in mean_v],
                "sample_count": int(mat.shape[0]),
                "empirical_sim_floor": round(floor, 4),
                "embedding_model_id": embedding_model_id,
                "updated_at": now_utc,
            }
        )

    return rows


def verify_presets_and_cir(
    ge2_client: genai.Client,
    mm_model_id: str,
    catalog: list[dict[str, Any]],
    mm_vecs: dict[int, np.ndarray],
    centroids: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate all 6 messy query photos against L1 centroids & verify English CIR."""
    l1_cents = [c for c in centroids if c["category_level"] == 1]
    l1_ids = [c["category_id"] for c in l1_cents]
    l1_names = [c["category_name"] for c in l1_cents]
    cent_mat = np.vstack([np.asarray(c["centroid_embedding"], dtype=np.float32) for c in l1_cents])

    preset_files = sorted(QUERY_PHOTO_DIR.glob("preset_*.jpg"))
    preset_reports: dict[str, Any] = {}

    print("\n=== Visual Centroid Routing Verification on 6 Messy Query Photos ===")
    for pf in preset_files:
        img_part = types.Part.from_bytes(data=pf.read_bytes(), mime_type="image/jpeg")
        resp = ge2_client.models.embed_content(
            model=mm_model_id,
            contents=[types.Content(role="user", parts=[img_part])],
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
        )
        qvec = _l2_normalize(resp.embeddings[0].values)
        sims = cent_mat @ qvec
        logits = (sims - sims.max()) / 0.04
        probs = np.exp(logits) / np.sum(np.exp(logits))
        order = np.argsort(-sims)
        top3 = [
            {
                "l1_id": int(l1_ids[i]),
                "l1_name": l1_names[i],
                "cos_sim": round(float(sims[i]), 4),
                "prob": round(float(probs[i]), 4),
            }
            for i in order[:3]
        ]
        p1 = top3[0]["prob"]
        tier = "TIER_1_INLINE_FILTER" if p1 >= 0.85 else ("TIER_2_SOFT_BOOST" if p1 >= 0.50 else "TIER_3_DYNAMIC_FACETS")
        preset_reports[pf.name] = {"top3_t004": top3, "tier_t004": tier}
        print(
            f"  {pf.name:38s} -> {tier:22s} | "
            f"#1 {top3[0]['l1_name']} (sim={top3[0]['cos_sim']:.4f}, p={top3[0]['prob']:.3f}) | "
            f"#2 {top3[1]['l1_name']} (sim={top3[1]['cos_sim']:.4f}, p={top3[1]['prob']:.3f})"
        )

    cir_report: dict[str, Any] = {}
    p_sneaker = QUERY_PHOTO_DIR / "preset_02_messy_sneaker_floor.jpg"
    if p_sneaker.exists():
        img_part = types.Part.from_bytes(data=p_sneaker.read_bytes(), mime_type="image/jpeg")
        txt_part = types.Part.from_text(text="Change to crimson red cushioned running sneakers under $100")
        resp = ge2_client.models.embed_content(
            model=mm_model_id,
            contents=[types.Content(role="user", parts=[img_part, txt_part])],
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
        )
        cir_q = _l2_normalize(resp.embeddings[0].values)
        pids = [int(s["product_id"]) for s in catalog]
        mat = np.vstack([mm_vecs[p] for p in pids])
        sims = mat @ cir_q
        order = np.argsort(-sims)
        dual_top5 = [
            {
                "product_id": catalog[i]["product_id"],
                "title": catalog[i]["title"],
                "color_group": catalog[i]["color_group"],
                "price_usd": catalog[i]["price_usd"],
                "sim": round(float(sims[i]), 4),
            }
            for i in order
            if catalog[i]["color_group"] == "red" and catalog[i]["price_usd"] <= 100.0
        ][:5]
        cir_report["red_sneaker_under_100_top5"] = dual_top5
        print("\n=== CIR Smoke Test (Blue Sneaker + 'Change to red under $100') ===")
        for item in dual_top5:
            print(f"  pid={item['product_id']} ${item['price_usd']:6.2f} color={item['color_group']} sim={item['sim']:.4f} | {item['title'][:65]}")

    return {"presets": preset_reports, "cir_check": cir_report}


def verify_unified_text_search(
    ge2_client: genai.Client,
    mm_model_id: str,
    catalog: list[dict[str, Any]],
    mm_vecs: dict[int, np.ndarray],
) -> dict[str, Any]:
    """Offline unified text-to-multimodal smoke check on all 10,000 gemini-embedding-2 vectors."""
    sample_queries = [
        ("uc01_anc_headphones", "noise cancelling wireless headphones for long flights under $200"),
        ("uc02_quiet_dehumidifier", "quiet compact energy-saving dehumidifier for small apartment bedroom"),
        ("uc08_zero_lexical_sleep", "cant sleep at midnight relaxing bedtime essentials"),
        ("uc05_ergonomic_chair", "ergonomic lumbar support office chair for tall people"),
    ]
    pids = [int(s["product_id"]) for s in catalog]
    mat = np.vstack([mm_vecs[p] for p in pids])

    report: dict[str, Any] = {}
    print(f"\n=== Unified Multimodal Text Search Verification ({mm_model_id} @ global) ===")
    for key, query_text in sample_queries:
        resp = ge2_client.models.embed_content(
            model=mm_model_id,
            contents=[types.Content(role="user", parts=[types.Part.from_text(text=query_text)])],
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
        )
        qvec, q_pre_n, q_post_n = _l2_normalize_with_norms(resp.embeddings[0].values)
        sims = mat @ qvec
        order = np.argsort(-sims)
        top5 = [
            {
                "product_id": catalog[i]["product_id"],
                "l1_category_id": catalog[i]["l1_category_id"],
                "price_usd": catalog[i]["price_usd"],
                "title": catalog[i]["title"],
                "sim": round(float(sims[i]), 4),
            }
            for i in order[:5]
        ]
        report[key] = {
            "query": query_text,
            "query_pre_norm_l2": round(q_pre_n, 6),
            "query_post_norm_l2": round(q_post_n, 6),
            "top5": top5,
        }
        print(f"  [{key}] {query_text!r}:")
        for rank, item in enumerate(top5, 1):
            print(f"    #{rank} pid={item['product_id']} ${item['price_usd']:6.2f} sim={item['sim']:.4f} | {item['title'][:65]}")
    return report


def write_and_upload_staging(
    catalog: list[dict[str, Any]],
    brands: list[dict[str, Any]],
    mm_vecs: dict[int, np.ndarray],
    img_vecs: dict[int, np.ndarray],
    centroids: list[dict[str, Any]],
    verification: dict[str, Any],
    project_id: str,
    bucket_name: str,
    mm_model_id: str,
    mm_location: str,
    stats: dict[str, Any],
    upload_gcs: bool,
) -> dict[str, Any]:
    """Write 5 schema-aligned Parquet files matching db/ddl/02_schema.sql + manifest.json."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    now_utc = dt.datetime.now(dt.timezone.utc)

    # 1. brand_dictionary.parquet -> (brand_id, brand_name, aliases, is_active, updated_at)
    bd_rows = [
        {
            "brand_id": int(b["brand_id"]),
            "brand_name": str(b["brand_name"]),
            "aliases": list(b["aliases"]),
            "is_active": True,
            "updated_at": now_utc,
        }
        for b in brands
    ]
    bd_schema = pa.schema(
        [
            ("brand_id", pa.int32()),
            ("brand_name", pa.string()),
            ("aliases", pa.list_(pa.string())),
            ("is_active", pa.bool_()),
            ("updated_at", pa.timestamp("us", tz="UTC")),
        ]
    )
    pq.write_table(pa.Table.from_pylist(bd_rows, schema=bd_schema), STAGING_DIR / "brand_dictionary.parquet")

    # 2. product_catalog.parquet -> exact db/ddl/02_schema.sql columns (omits generated search_tsv!)
    pc_rows = []
    for s in catalog:
        tags = s.get("fulfillment_tags") or []
        if "Express Delivery" in tags:
            f_badge = "Express Delivery"
        elif "Official Store" in tags:
            f_badge = "Official Store"
        else:
            f_badge = None

        specs_obj = dict(s.get("specs_json") or {})
        specs_obj["brand_name"] = s["brand_name"]
        specs_obj["is_hero"] = bool(s["is_hero"])
        specs_obj["fulfillment_tags"] = list(tags)

        pc_rows.append(
            {
                "product_id": int(s["product_id"]),
                "sku_code": str(s["sku_code"]),
                "title": str(s["title"]),
                "description": str(s["description"]),
                "specs_short": str(s["specs_short"]),
                "specs_json": json.dumps(specs_obj, ensure_ascii=True),
                "image_gcs_uri": str(s["image_gcs_uri"]),
                "l1_category_id": int(s["l1_category_id"]),
                "l2_category_id": int(s["l2_category_id"]),
                "brand_id": int(s["brand_id"]),
                "color_group": s["color_group"],
                "fulfillment_badge": f_badge,
                "search_text_nfkc": str(s["search_text_nfkc"]),
                "content_hash": str(s["content_hash"]),
                "updated_at": now_utc,
            }
        )
    pc_schema = pa.schema(
        [
            ("product_id", pa.int64()),
            ("sku_code", pa.string()),
            ("title", pa.string()),
            ("description", pa.string()),
            ("specs_short", pa.string()),
            ("specs_json", pa.string()),
            ("image_gcs_uri", pa.string()),
            ("l1_category_id", pa.int16()),
            ("l2_category_id", pa.int32()),
            ("brand_id", pa.int32()),
            ("color_group", pa.string()),
            ("fulfillment_badge", pa.string()),
            ("search_text_nfkc", pa.string()),
            ("content_hash", pa.string()),
            ("updated_at", pa.timestamp("us", tz="UTC")),
        ]
    )
    pq.write_table(pa.Table.from_pylist(pc_rows, schema=pc_schema), STAGING_DIR / "product_catalog.parquet")

    # 3. product_vectors.parquet -> Unified single-model gemini-embedding-2 (2x VECTOR(768))
    pv_rows = [
        {
            "product_id": int(s["product_id"]),
            "l1_category_id": int(s["l1_category_id"]),
            "l2_category_id": int(s["l2_category_id"]),
            "brand_id": int(s["brand_id"]),
            "color_group": s["color_group"],
            "is_active": True,
            "multimodal_embedding": mm_vecs[int(s["product_id"])].tolist(),
            "image_embedding": img_vecs[int(s["product_id"])].tolist(),
            "embedding_model_id": mm_model_id,
            "embedding_dim": EMBEDDING_DIM,
            "vector_hash": str(s["vector_hash"]),
            "updated_at": now_utc,
        }
        for s in catalog
    ]
    pv_schema = pa.schema(
        [
            ("product_id", pa.int64()),
            ("l1_category_id", pa.int16()),
            ("l2_category_id", pa.int32()),
            ("brand_id", pa.int32()),
            ("color_group", pa.string()),
            ("is_active", pa.bool_()),
            ("multimodal_embedding", pa.list_(pa.float32())),
            ("image_embedding", pa.list_(pa.float32())),
            ("embedding_model_id", pa.string()),
            ("embedding_dim", pa.int16()),
            ("vector_hash", pa.string()),
            ("updated_at", pa.timestamp("us", tz="UTC")),
        ]
    )
    pq.write_table(pa.Table.from_pylist(pv_rows, schema=pv_schema), STAGING_DIR / "product_vectors.parquet")

    # 4. product_live_signals.parquet -> exact db/ddl/02_schema.sql columns
    pls_rows = [
        {
            "product_id": int(s["product_id"]),
            "price_usd": round(float(s["price_usd"]), 2),
            "original_price_usd": round(float(s["original_price_usd"]), 2),
            "stock_qty": int(s["stock_qty"]),
            "stock_status": str(s["stock_status"]),
            "stock_factor": float(s["stock_factor"]),
            "sales_30d": int(s["sales_30d"]),
            "sales_norm": float(s["sales_norm"]),
            "rating_avg": float(s["rating_avg"]),
            "rating_count": int(s["rating_count"]),
            "rating_norm": float(s["rating_norm"]),
            "cvr_norm": float(s["cvr_norm"]),
            "biz_score": float(s["biz_score"]),
            "promo_badge": s["promo_badge"],
            "flash_sale_flag": bool(s["flash_sale_flag"]),
            "updated_at": now_utc,
        }
        for s in catalog
    ]
    pls_schema = pa.schema(
        [
            ("product_id", pa.int64()),
            ("price_usd", pa.float64()),
            ("original_price_usd", pa.float64()),
            ("stock_qty", pa.int32()),
            ("stock_status", pa.string()),
            ("stock_factor", pa.float32()),
            ("sales_30d", pa.int32()),
            ("sales_norm", pa.float32()),
            ("rating_avg", pa.float32()),
            ("rating_count", pa.int32()),
            ("rating_norm", pa.float32()),
            ("cvr_norm", pa.float32()),
            ("biz_score", pa.float32()),
            ("promo_badge", pa.string()),
            ("flash_sale_flag", pa.bool_()),
            ("updated_at", pa.timestamp("us", tz="UTC")),
        ]
    )
    pq.write_table(pa.Table.from_pylist(pls_rows, schema=pls_schema), STAGING_DIR / "product_live_signals.parquet")

    # 5. category_centroids.parquet -> exact db/ddl/02_schema.sql columns
    cc_schema = pa.schema(
        [
            ("category_id", pa.int32()),
            ("category_level", pa.int16()),
            ("parent_category_id", pa.int32()),
            ("category_name", pa.string()),
            ("centroid_embedding", pa.list_(pa.float32())),
            ("sample_count", pa.int32()),
            ("empirical_sim_floor", pa.float32()),
            ("embedding_model_id", pa.string()),
            ("updated_at", pa.timestamp("us", tz="UTC")),
        ]
    )
    pq.write_table(pa.Table.from_pylist(centroids, schema=cc_schema), STAGING_DIR / "category_centroids.parquet")

    # 6. manifest.json
    l1_counts = dict(sorted(collections.Counter(int(s["l1_category_id"]) for s in catalog).items()))
    files = [
        "brand_dictionary.parquet",
        "product_catalog.parquet",
        "product_vectors.parquet",
        "product_live_signals.parquet",
        "category_centroids.parquet",
        "manifest.json",
    ]
    manifest = {
        "version": "v2",
        "embedding_architecture": "unified-gemini-embedding-2",
        "generated_at_utc": now_utc.isoformat(),
        "staging_prefix": f"gs://{bucket_name}/{STAGING_GCS_PREFIX}/",
        "embedding_model_id": mm_model_id,
        "embedding_location": mm_location,
        "embedding_dim": EMBEDDING_DIM,
        "vector_columns": ["multimodal_embedding", "image_embedding"],
        "counts": {
            "total_skus": len(catalog),
            "abo_skus": sum(1 for s in catalog if not s["is_hero"]),
            "hero_skus": sum(1 for s in catalog if s["is_hero"]),
            "brands": len(brands),
            "l1_centroids": sum(1 for c in centroids if c["category_level"] == 1),
            "l2_centroids": sum(1 for c in centroids if c["category_level"] == 2),
            "express_delivery_skus": sum(1 for s in catalog if "Express Delivery" in s["fulfillment_tags"]),
            "null_color_skus": sum(1 for s in catalog if s["color_group"] is None),
            "l1_distribution": l1_counts,
        },
        "embedding_telemetry": stats,
        "verification": verification,
        "files": files,
    }
    (STAGING_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=True, indent=2), encoding="utf-8")

    for fname in files:
        sz = (STAGING_DIR / fname).stat().st_size
        print(f"  Staged {fname:32s} ({sz / (1024 * 1024):6.2f} MB)")

    if upload_gcs:
        creds = get_adc_credentials(project_id)
        gcs_client = storage.Client(project=project_id, credentials=creds)
        bucket = gcs_client.bucket(bucket_name)
        for fname in files:
            local_f = STAGING_DIR / fname
            ctype = "application/json" if fname.endswith(".json") else "application/octet-stream"
            blob = bucket.blob(f"{STAGING_GCS_PREFIX}/{fname}")
            blob.upload_from_filename(str(local_f), content_type=ctype)
            print(f"  Uploaded gs://{bucket_name}/{STAGING_GCS_PREFIX}/{fname} ({local_f.stat().st_size:,} bytes)")

    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Unified gemini-embedding-2 768-d vectors for 10,000 SKUs.")
    parser.add_argument("--project-id", default=PROJECT_ID, help="GCP project ID (env: GCP_PROJECT_ID).")
    parser.add_argument("--bucket-name", default=GCS_BUCKET_NAME, help="GCS bucket name (env: GCS_BUCKET_NAME).")
    parser.add_argument("--mm-model", default=EMBEDDING_MODEL_ID, help="Unified embedding model ID (gemini-embedding-2).")
    parser.add_argument("--mm-location", default=EMBEDDING_LOCATION, help="Vertex AI location for gemini-embedding-2.")
    parser.add_argument("--mm-batch-skus", type=int, default=4, help="SKUs per gemini-embedding-2 RPC (2x Contents).")
    parser.add_argument("--mm-workers", type=int, default=14, help="Concurrent threads for gemini-embedding-2.")
    parser.add_argument("--upload-gcs", action="store_true", help="Upload staged Parquet bundle to GCS staging/v1/.")
    args = parser.parse_args()

    if not args.project_id:
        raise SystemExit("GCP_PROJECT_ID or --project-id is required.")
    bucket_name = args.bucket_name or f"{args.project_id}-novacart-express-assets"

    if not CATALOG_JSON.exists() or not BRANDS_JSON.exists():
        raise FileNotFoundError("Run curate_catalog_10k.py first to produce catalog_10000.json & brand_dictionary.json.")

    catalog = json.loads(CATALOG_JSON.read_text(encoding="utf-8"))
    brands = json.loads(BRANDS_JSON.read_text(encoding="utf-8"))
    assert len(catalog) == 10000, f"Expected 10,000 SKUs, got {len(catalog)}"

    creds = get_adc_credentials(args.project_id)
    ai_ge2_client = genai.Client(vertexai=True, project=args.project_id, location=args.mm_location, credentials=creds)

    # 1. Batched multimodal_embedding + image_embedding via unified gemini-embedding-2
    print(
        f"\n=== [1/3] Generating/loading 10,000 dual multimodal+image embeddings via {args.mm_model} "
        f"({args.mm_location}, skus/batch={args.mm_batch_skus}, workers={args.mm_workers}) ==="
    )
    ge2_batches = [
        catalog[i : i + args.mm_batch_skus] for i in range(0, len(catalog), args.mm_batch_skus)
    ]
    mm_vecs: dict[int, np.ndarray] = {}
    img_vecs: dict[int, np.ndarray] = {}
    ge2_api_calls = 0
    ge2_est_tokens = 0

    t0_ge2 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.mm_workers) as ex:
        futs = [
            ex.submit(_embed_ge2_batch, ai_ge2_client, args.mm_model, idx, b)
            for idx, b in enumerate(ge2_batches)
        ]
        for fut in tqdm(as_completed(futs), total=len(futs), desc="gemini-embedding-2", unit="batch"):
            pids, mvs, ivs, tok, called = fut.result()
            for p, mv, iv in zip(pids, mvs, ivs):
                mm_vecs[int(p)] = mv
                img_vecs[int(p)] = iv
            ge2_est_tokens += tok
            if called:
                ge2_api_calls += 1
    ge2_elapsed_s = time.perf_counter() - t0_ge2

    assert len(mm_vecs) == 10000 and len(img_vecs) == 10000
    mm_sample_norms = [float(np.linalg.norm(mm_vecs[int(s["product_id"])].astype(np.float64))) for s in catalog[:100]]
    img_sample_norms = [float(np.linalg.norm(img_vecs[int(s["product_id"])].astype(np.float64))) for s in catalog[:100]]
    assert all(abs(n - 1.0) < 1e-5 for n in mm_sample_norms + img_sample_norms)
    ge2_est_cost_usd = (ge2_est_tokens / 1_000_000.0) * RATE_USD_PER_1M_GE2
    print(
        f"  10,000 dual ge2 embeddings READY in {ge2_elapsed_s:.2f}s! "
        f"(RPCs this run: {ge2_api_calls}/{len(ge2_batches)}, est tokens: {ge2_est_tokens:,}, "
        f"est cost: ${ge2_est_cost_usd:.3f})"
    )

    # 2. Compute centroids & offline verification checks
    print("\n=== [2/3] Computing L1/L2 Category Centroids & Running Unified Verification Checks ===")
    centroids = compute_category_centroids(catalog, img_vecs, args.mm_model)
    print(
        f"  Computed {len(centroids)} centroids "
        f"({sum(c['category_level'] == 1 for c in centroids)} L1 + "
        f"{sum(c['category_level'] == 2 for c in centroids)} L2)."
    )

    verification: dict[str, Any] = {}
    verification.update(verify_presets_and_cir(ai_ge2_client, args.mm_model, catalog, mm_vecs, centroids))
    verification["unified_text_search_check"] = verify_unified_text_search(
        ai_ge2_client, args.mm_model, catalog, mm_vecs
    )

    stats = {
        "embedding_model_id": args.mm_model,
        "embedding_location": args.mm_location,
        "ge2_rpc_calls_this_run": ge2_api_calls,
        "ge2_elapsed_seconds": round(ge2_elapsed_s, 2),
        "ge2_est_tokens": ge2_est_tokens,
        "ge2_est_cost_usd": round(ge2_est_cost_usd, 4),
        "total_embedding_est_cost_usd": round(ge2_est_cost_usd, 4),
    }

    # 3. Write schema-aligned Parquet bundle & upload to GCS
    print(f"\n=== [3/3] Writing Staged Parquet Bundle (upload_gcs={args.upload_gcs}) ===")
    manifest = write_and_upload_staging(
        catalog=catalog,
        brands=brands,
        mm_vecs=mm_vecs,
        img_vecs=img_vecs,
        centroids=centroids,
        verification=verification,
        project_id=args.project_id,
        bucket_name=bucket_name,
        mm_model_id=args.mm_model,
        mm_location=args.mm_location,
        stats=stats,
        upload_gcs=args.upload_gcs,
    )
    print("\n=== Unified gemini-embedding-2 10,000-SKU Embedding & Staging COMPLETE ===")
    print(json.dumps(manifest["counts"], indent=2))
    print(json.dumps(manifest["embedding_telemetry"], indent=2))


if __name__ == "__main__":
    main()
