"""Cloud Vision API foreground product cropping, <2 ms L2_max->L1 Centroid Routing & Cutoff.

Implements 3-Layer Visual Noise Protection (UC-02):
  1. Cloud Vision API `OBJECT_LOCALIZATION`: filters background clutter and crops
     foreground subject by `salience = score * sqrt(area)` into a 512x512 RGB JPEG.
  2. Training-free `< 2 ms` AlloyDB `category_centroids` dot-product routing:
     `L2_max -> L1` (`category_level = 2`, softmax temperature `T = 0.015`) into 3 tiers:
       - p_top1 >= 0.85        -> TIER_1_INLINE_FILTER (hard single-table ScaNN filter)
       - 0.50 <= p_top1 < 0.85 -> TIER_2_SOFT_BOOST_1.20X (unfiltered + 1.20x boost + chips)
       - p_top1 < 0.50         -> TIER_3_DYNAMIC_FACETS (unfiltered + dynamic category facets)
  3. Relative Gap Cutoff + Per-L1 Empirical Similarity Floor (`tau_l1_min`).
"""

from __future__ import annotations

import base64
import io
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any

import google.auth
import httpx
from google.auth.transport.requests import Request as GoogleAuthRequest
from PIL import Image, ImageOps

from app.config import Settings
from app.db.alloydb import AlloyDBPool

logger = logging.getLogger(__name__)

# Generic Cloud Vision scene/room background classes ignored during foreground cropping
IGNORED_BACKGROUND_CLASSES: frozenset[str] = frozenset(
    {
        "couch",
        "chair",
        "table",
        "throw pillow",
        "houseplant",
        "cabinetry",
        "furniture",
        "sofa",
        "coffee table",
        "rug",
        "carpet",
        "wall",
        "floor",
        "shelf",
        "cabinet",
        "plant",
        "potted plant",
        "curtain",
        "window",
        "door",
        "person",
    }
)


@dataclass
class ForegroundSelection:
    selected_object: dict[str, Any] | None
    ignored_labels: list[str]
    all_objects: list[dict[str, Any]]


@dataclass
class CropResult:
    cropped_jpeg_bytes: bytes
    cropped_image_b64: str
    crop_applied: bool
    detected_objects: list[dict[str, Any]]
    ignored_background_objects: list[str]
    selected_label: str | None
    selected_score: float | None
    normalized_bbox: list[dict[str, float]]
    vision_latency_ms: float


@dataclass
class CentroidRouteResult:
    tier: str
    p_top1: float
    softmax_temperature: float
    centroid_query_ms: float
    inline_filter_l1_id: int | None
    top3_categories: list[dict[str, Any]] = field(default_factory=list)
    category_chips: list[dict[str, Any]] = field(default_factory=list)
    tau_l1_min: float = 0.55


def _bbox_area(normalized_vertices: list[dict[str, Any]]) -> float:
    if not normalized_vertices:
        return 0.0
    xs = [float(v.get("x", 0.0)) for v in normalized_vertices]
    ys = [float(v.get("y", 0.0)) for v in normalized_vertices]
    return max(0.0, (max(xs) - min(xs)) * (max(ys) - min(ys)))


def select_foreground_object(
    localized_annotations: list[dict[str, Any]],
) -> ForegroundSelection:
    """Filter out background room clutter and pick primary product by score * sqrt(area)."""
    ignored: list[str] = []
    candidates: list[tuple[float, dict[str, Any]]] = []
    normalized_all: list[dict[str, Any]] = []

    for obj in localized_annotations:
        name = str(obj.get("name", "")).strip()
        score = float(obj.get("score", 0.0))
        verts = obj.get("boundingPoly", {}).get("normalizedVertices", []) or []
        area = _bbox_area(verts)
        is_ignored = name.lower() in IGNORED_BACKGROUND_CLASSES
        clean_verts = [
            {"x": round(float(v.get("x", 0.0)), 4), "y": round(float(v.get("y", 0.0)), 4)}
            for v in verts
        ]
        entry = {
            "name": name,
            "score": round(score, 4),
            "area": round(area, 4),
            "ignored_background": is_ignored,
            "normalized_vertices": clean_verts,
        }
        normalized_all.append(entry)
        if is_ignored:
            if name not in ignored:
                ignored.append(name)
            continue
        if area >= 0.005:
            salience = score * math.sqrt(area)
            candidates.append((salience, entry))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    selected = candidates[0][1] if candidates else None
    return ForegroundSelection(
        selected_object=selected,
        ignored_labels=ignored,
        all_objects=normalized_all,
    )


def crop_and_standardize_512(
    raw_image_bytes: bytes,
    normalized_vertices: list[dict[str, float]] | None = None,
    pad_ratio: float = 0.05,
    quality: int = 88,
) -> tuple[bytes, bool]:
    """Crop detected subject (with subtle margin) and pad onto a clean 512x512 RGB JPEG."""
    crop_applied = False
    with Image.open(io.BytesIO(raw_image_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im = im.convert("RGB")

        w, h = im.size
        if normalized_vertices:
            xs = [float(v.get("x", 0.0)) for v in normalized_vertices]
            ys = [float(v.get("y", 0.0)) for v in normalized_vertices]
            x0 = max(0, int(round(min(xs) * w)))
            x1 = min(w, int(round(max(xs) * w)))
            y0 = max(0, int(round(min(ys) * h)))
            y1 = min(h, int(round(max(ys) * h)))
            pw = int(round((x1 - x0) * pad_ratio))
            ph = int(round((y1 - y0) * pad_ratio))
            x0, y0 = max(0, x0 - pw), max(0, y0 - ph)
            x1, y1 = min(w, x1 + pw), min(h, y1 + ph)
            if (x1 - x0) >= 32 and (y1 - y0) >= 32 and ((x1 - x0) < w or (y1 - y0) < h):
                im = im.crop((x0, y0, x1, y1))
                crop_applied = True

        cw, ch = im.size
        scale = min(512.0 / max(cw, 1), 512.0 / max(ch, 1))
        nw = max(1, int(round(cw * scale)))
        nh = max(1, int(round(ch * scale)))
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (512, 512), (255, 255, 255))
        canvas.paste(resized, ((512 - nw) // 2, (512 - nh) // 2))

        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), crop_applied


def classify_centroid_tier(
    l1_rows: list[dict[str, Any]],
    softmax_temperature: float = 0.015,
    centroid_query_ms: float = 0.0,
) -> CentroidRouteResult:
    """Classify L2_max -> L1 top-3 centroid probabilities into the 3 UC-02 routing tiers."""
    if not l1_rows:
        return CentroidRouteResult(
            tier="TIER_3_DYNAMIC_FACETS",
            p_top1=0.0,
            softmax_temperature=softmax_temperature,
            centroid_query_ms=centroid_query_ms,
            inline_filter_l1_id=None,
            top3_categories=[],
            category_chips=[],
            tau_l1_min=0.55,
        )

    top1 = l1_rows[0]
    p_top1 = float(top1["confidence_prob"])
    tau_l1_min = float(top1.get("empirical_sim_floor", 0.55))

    if p_top1 >= 0.85:
        tier = "TIER_1_INLINE_FILTER"
        inline_l1 = int(top1["category_id"])
    elif p_top1 >= 0.50:
        tier = "TIER_2_SOFT_BOOST_1.20X"
        inline_l1 = None
    else:
        tier = "TIER_3_DYNAMIC_FACETS"
        inline_l1 = None

    chips: list[dict[str, Any]] = []
    if tier in ("TIER_1_INLINE_FILTER", "TIER_2_SOFT_BOOST_1.20X"):
        chips.append({"category_id": None, "label": "All Categories", "recommended": False})
        for idx, row in enumerate(l1_rows[:3]):
            suffix = " (Recommended)" if tier == "TIER_2_SOFT_BOOST_1.20X" and idx < 2 else ""
            chips.append(
                {
                    "category_id": int(row["category_id"]),
                    "label": f"{row['category_name']}{suffix}",
                    "confidence_prob": round(float(row["confidence_prob"]), 4),
                    "recommended": (idx == 0) or (tier == "TIER_2_SOFT_BOOST_1.20X" and idx < 2),
                }
            )

    return CentroidRouteResult(
        tier=tier,
        p_top1=round(p_top1, 4),
        softmax_temperature=softmax_temperature,
        centroid_query_ms=centroid_query_ms,
        inline_filter_l1_id=inline_l1,
        top3_categories=l1_rows[:3],
        category_chips=chips,
        tau_l1_min=round(tau_l1_min, 4),
    )


def apply_relative_gap_cutoff(
    candidates: list[dict[str, Any]],
    *,
    tau_l1_min: float,
    relative_gap_drop: float = 0.12,
    min_keep: int = 5,
    sim_key: str = "vec_sim",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply Relative Gap Cutoff + Per-L1 Empirical Similarity Floor to trim visual tail noise."""
    if not candidates:
        return [], {
            "top1_sim": 0.0,
            "tau_l1_min": round(tau_l1_min, 4),
            "relative_gap_cutoff": 0.0,
            "effective_cutoff": round(tau_l1_min, 4),
            "pre_cutoff_count": 0,
            "post_cutoff_count": 0,
            "tail_trimmed_count": 0,
            "score_curve": [],
        }

    top1_sim = float(candidates[0].get(sim_key) or 0.0)
    relative_cutoff = max(0.0, top1_sim - relative_gap_drop)

    cliff_cutoff = relative_cutoff
    for idx in range(min_keep, min(len(candidates), 40)):
        prev_s = float(candidates[idx - 1].get(sim_key) or 0.0)
        curr_s = float(candidates[idx].get(sim_key) or 0.0)
        if (prev_s - curr_s) >= 0.045:
            cliff_cutoff = max(cliff_cutoff, (prev_s + curr_s) / 2.0)
            break

    calibrated_floor = min(tau_l1_min, max(0.35, top1_sim - 0.08))
    effective_cutoff = max(calibrated_floor, cliff_cutoff)

    kept: list[dict[str, Any]] = []
    for idx, item in enumerate(candidates):
        s = float(item.get(sim_key) or 0.0)
        if idx < min_keep or s >= effective_cutoff:
            kept.append(item)

    curve = [
        {
            "rank": idx + 1,
            "product_id": int(item["product_id"]),
            "sim": round(float(item.get(sim_key) or 0.0), 4),
            "kept": (idx < min_keep or float(item.get(sim_key) or 0.0) >= effective_cutoff),
        }
        for idx, item in enumerate(candidates[:30])
    ]

    telemetry = {
        "top1_sim": round(top1_sim, 4),
        "tau_l1_min": round(tau_l1_min, 4),
        "relative_gap_cutoff": round(cliff_cutoff, 4),
        "effective_cutoff": round(effective_cutoff, 4),
        "pre_cutoff_count": len(candidates),
        "post_cutoff_count": len(kept),
        "tail_trimmed_count": max(0, len(candidates) - len(kept)),
        "score_curve": curve,
    }
    return kept, telemetry


# Planner-safe SQL aligned strictly with db/ddl/02_schema.sql (`category_centroids`)
L2_MAX_TO_L1_CENTROID_SQL = """
WITH l2_scores AS (
    SELECT
        cc.category_id AS l2_id,
        COALESCE(cc.parent_category_id, (cc.category_id / 100))::int AS l1_id,
        cc.category_name AS l2_name,
        (-(cc.centroid_embedding <#> %s::vector(768)))::real AS cos_sim
    FROM category_centroids AS cc
    WHERE cc.category_level = 2
),
l1_agg AS (
    SELECT DISTINCT ON (s.l1_id)
        s.l1_id AS category_id,
        l1.category_name,
        l1.sample_count,
        l1.empirical_sim_floor,
        s.l2_id AS best_l2_id,
        s.l2_name AS best_l2_name,
        s.cos_sim
    FROM l2_scores AS s
    JOIN category_centroids AS l1
      ON l1.category_id = s.l1_id
     AND l1.category_level = 1
    ORDER BY s.l1_id, s.cos_sim DESC
),
exp_scores AS (
    SELECT
        a.*,
        EXP(LEAST(40.0, (a.cos_sim - MAX(a.cos_sim) OVER ()) / %s::real)) AS exp_val
    FROM l1_agg AS a
)
SELECT
    category_id,
    category_name,
    sample_count,
    empirical_sim_floor,
    best_l2_id,
    best_l2_name,
    cos_sim,
    (exp_val / NULLIF(SUM(exp_val) OVER (), 0.0))::real AS confidence_prob
FROM exp_scores
ORDER BY cos_sim DESC
LIMIT 3
"""

# Fallback when only L1 centroids exist
L1_DIRECT_CENTROID_SQL = """
WITH scores AS (
    SELECT
        cc.category_id,
        cc.category_name,
        cc.sample_count,
        cc.empirical_sim_floor,
        NULL::int AS best_l2_id,
        NULL::text AS best_l2_name,
        (-(cc.centroid_embedding <#> %s::vector(768)))::real AS cos_sim
    FROM category_centroids AS cc
    WHERE cc.category_level = 1
),
exp_scores AS (
    SELECT
        s.*,
        EXP(LEAST(40.0, (s.cos_sim - MAX(s.cos_sim) OVER ()) / %s::real)) AS exp_val
    FROM scores AS s
)
SELECT
    category_id,
    category_name,
    sample_count,
    empirical_sim_floor,
    best_l2_id,
    best_l2_name,
    cos_sim,
    (exp_val / NULLIF(SUM(exp_val) OVER (), 0.0))::real AS confidence_prob
FROM exp_scores
ORDER BY cos_sim DESC
LIMIT 3
"""


class VisionCropperService:
    """Cloud Vision OBJECT_LOCALIZATION cropper + AlloyDB < 2 ms Category Centroid Router."""

    def __init__(self, settings: Settings, db: AlloyDBPool) -> None:
        self._settings = settings
        self._db = db
        self._creds = None

    def _get_auth_token(self) -> str:
        if self._creds is None:
            creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            if self._settings.gcp_project_id and hasattr(creds, "with_quota_project"):
                creds = creds.with_quota_project(self._settings.gcp_project_id)
            self._creds = creds
        if not self._creds.valid or not self._creds.token:
            self._creds.refresh(GoogleAuthRequest())
        return str(self._creds.token)

    def detect_and_crop(self, raw_image_bytes: bytes) -> CropResult:
        """Call Cloud Vision OBJECT_LOCALIZATION and crop foreground product to 512x512 JPEG."""
        t0 = time.perf_counter()
        annotations: list[dict[str, Any]] = []
        try:
            token = self._get_auth_token()
            payload = {
                "requests": [
                    {
                        "image": {"content": base64.b64encode(raw_image_bytes).decode("ascii")},
                        "features": [{"type": "OBJECT_LOCALIZATION", "maxResults": 10}],
                    }
                ]
            }
            headers = {"Authorization": f"Bearer {token}"}
            if self._settings.gcp_project_id:
                headers["x-goog-user-project"] = self._settings.gcp_project_id
            resp = httpx.post(
                "https://vision.googleapis.com/v1/images:annotate",
                json=payload,
                headers=headers,
                timeout=10.0,
            )
            resp.raise_for_status()
            data = resp.json()
            responses = data.get("responses", [])
            if responses:
                if "error" in responses[0]:
                    logger.warning("Cloud Vision response error: %s", responses[0]["error"])
                else:
                    annotations = responses[0].get("localizedObjectAnnotations", []) or []
        except Exception as exc:
            logger.warning(
                "Cloud Vision OBJECT_LOCALIZATION unavailable; using full 512x512 image: %s", exc
            )

        vision_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        selection = select_foreground_object(annotations)
        selected_verts = (
            selection.selected_object["normalized_vertices"] if selection.selected_object else None
        )
        cropped_bytes, crop_applied = crop_and_standardize_512(
            raw_image_bytes, normalized_vertices=selected_verts, pad_ratio=0.05
        )
        cropped_b64 = base64.b64encode(cropped_bytes).decode("ascii")

        return CropResult(
            cropped_jpeg_bytes=cropped_bytes,
            cropped_image_b64=cropped_b64,
            crop_applied=crop_applied,
            detected_objects=selection.all_objects,
            ignored_background_objects=selection.ignored_labels,
            selected_label=selection.selected_object["name"] if selection.selected_object else None,
            selected_score=selection.selected_object["score"] if selection.selected_object else None,
            normalized_bbox=selected_verts or [],
            vision_latency_ms=vision_ms,
        )

    def route_category_centroids(
        self,
        image_embedding: list[float],
        softmax_temperature: float | None = None,
    ) -> CentroidRouteResult:
        """Execute < 2 ms L2_max -> L1 centroid dot-product routing directly in AlloyDB Express."""
        temp = softmax_temperature or self._settings.centroid_softmax_temperature
        vec_literal = "[" + ",".join(f"{x:.7f}" for x in image_embedding) + "]"
        t0 = time.perf_counter()
        with self._db.read_transaction(statement_timeout_ms=3000) as cur:
            cur.execute(L2_MAX_TO_L1_CENTROID_SQL, (vec_literal, float(temp)))
            rows = [dict(r) for r in cur.fetchall()]
            if not rows:
                cur.execute(L1_DIRECT_CENTROID_SQL, (vec_literal, float(temp)))
                rows = [dict(r) for r in cur.fetchall()]
        query_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        for r in rows:
            r["category_id"] = int(r["category_id"])
            r["category_name"] = str(r["category_name"])
            r["best_l2_id"] = int(r["best_l2_id"]) if r.get("best_l2_id") is not None else None
            r["best_l2_name"] = str(r["best_l2_name"]) if r.get("best_l2_name") else None
            r["sample_count"] = int(r["sample_count"])
            r["empirical_sim_floor"] = round(float(r["empirical_sim_floor"]), 4)
            r["cos_sim"] = round(float(r["cos_sim"]), 4)
            r["confidence_prob"] = round(float(r["confidence_prob"]), 4)

        return classify_centroid_tier(
            rows,
            softmax_temperature=temp,
            centroid_query_ms=query_ms,
        )
