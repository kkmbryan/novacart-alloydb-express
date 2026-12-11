"""Shared English text normalization, NovaCart taxonomy, image standardization, and GCP helpers.

100% public-only and parameterized via environment variables / CLI arguments
(zero hardcoded GCP project IDs, bucket names, or local user paths).

Used across all NovaCart AlloyDB Express data_pipeline stages:
  - NFKC normalization & lowercasing (handles full-width & mixed punctuation cleanly)
  - English lexical search tokenization with alphanumeric model-code compaction
    (e.g., "RTX 5080" -> "rtx5080", "WF-1000XM5" -> "wf1000xm5")
  - Canonical 8-category L1 & L2 English taxonomy + 13 canonical color_group enums
  - Compact specs_short (<150 tokens) formatter for ai.rank() and multimodal embeddings
  - Clean 512x512 RGB JPEG standardization (aspect-ratio-preserving pad on white canvas)
  - ADC credential helper binding quota_project_id when GCP_PROJECT_ID is configured
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import unicodedata
from typing import Any, Iterable

import google.auth
from PIL import Image, ImageOps

# ---------------------------------------------------------------------------
# GCP Project, Region, Storage & Embedding Defaults (Env-Driven, Zero Hardcoding)
# ---------------------------------------------------------------------------
PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "").strip()
REGION = os.environ.get("GCP_REGION", "us-west1").strip() or "us-west1"
GCS_BUCKET_NAME = (
    os.environ.get("GCS_BUCKET_NAME", "").strip()
    or (f"{PROJECT_ID}-novacart-express-assets" if PROJECT_ID else "")
)
ALLOYDB_DB_NAME = os.environ.get("ALLOYDB_DB_NAME", "novacart_search").strip() or "novacart_search"

# Unified Single-Model Embedding Configuration (gemini-embedding-2, 768-d L2)
EMBEDDING_MODEL_ID = os.environ.get("EMBEDDING_MODEL_ID", "gemini-embedding-2").strip() or "gemini-embedding-2"
EMBEDDING_LOCATION = os.environ.get("EMBEDDING_LOCATION", "global").strip() or "global"
EMBEDDING_DIM = 768

# ---------------------------------------------------------------------------
# Canonical 8-Category English L1 & L2 Taxonomy (10,000 SKUs = 200 Hero + 9,800 ABO)
# ---------------------------------------------------------------------------
L1_CATEGORIES: dict[int, dict[str, Any]] = {
    10: {"name": "Electronics & Appliances", "target": 1100, "hero_target": 40, "abo_target": 1060},
    20: {"name": "Home & Living", "target": 2000, "hero_target": 25, "abo_target": 1975},
    30: {"name": "Footwear & Bags", "target": 1800, "hero_target": 40, "abo_target": 1760},
    40: {"name": "Kitchen & Dining", "target": 1000, "hero_target": 15, "abo_target": 985},
    50: {"name": "Health & Personal Care", "target": 1000, "hero_target": 15, "abo_target": 985},
    60: {"name": "Apparel & Accessories", "target": 1400, "hero_target": 20, "abo_target": 1380},
    70: {"name": "Beauty & Grooming", "target": 800, "hero_target": 25, "abo_target": 775},
    80: {"name": "Sports & Outdoors", "target": 900, "hero_target": 20, "abo_target": 880},
}

L2_CATEGORIES: dict[int, dict[str, Any]] = {
    # 10: Electronics & Appliances
    1001: {"l1": 10, "name": "Cordless Vacuums & Floor Care"},
    1002: {"l1": 10, "name": "GPUs & Gaming Hardware"},
    1003: {"l1": 10, "name": "Dehumidifiers & Air Quality"},
    1004: {"l1": 10, "name": "Headphones, Earbuds & Audio"},
    1005: {"l1": 10, "name": "DC Fans & Air Circulators"},
    1006: {"l1": 10, "name": "PC Peripherals, Power & Accessories"},
    1007: {"l1": 10, "name": "Home Appliances & Smart Electronics"},
    # 20: Home & Living
    2001: {"l1": 20, "name": "Paper Goods & Daily Essentials"},
    2002: {"l1": 20, "name": "Laundry & Home Cleaning"},
    2003: {"l1": 20, "name": "Aromatherapy, Candles & Sleep Care"},
    2004: {"l1": 20, "name": "Storage, Organization & Office"},
    2005: {"l1": 20, "name": "Bedding, Rugs & Lighting"},
    2006: {"l1": 20, "name": "Furniture, Chairs & Seating"},
    2007: {"l1": 20, "name": "Home Decor & Bath Fixtures"},
    # 30: Footwear & Bags
    3001: {"l1": 30, "name": "Running & Athletic Shoes"},
    3002: {"l1": 30, "name": "Commuter & Travel Backpacks"},
    3003: {"l1": 30, "name": "Carry-On & Luggage"},
    3004: {"l1": 30, "name": "Leather Totes & Handbags"},
    3005: {"l1": 30, "name": "Boots, Sandals & Casual Footwear"},
    3006: {"l1": 30, "name": "Wallets & Everyday Pouches"},
    # 40: Kitchen & Dining
    4001: {"l1": 40, "name": "Insulated Tumblers & Drinkware"},
    4002: {"l1": 40, "name": "Coffee, Espresso & Small Kitchen Appliances"},
    4003: {"l1": 40, "name": "Cookware, Cast Iron & Fry Pans"},
    4004: {"l1": 40, "name": "Tableware, Cutlery & Food Storage"},
    4005: {"l1": 40, "name": "Kitchen Tools & Specialty Beverages"},
    # 50: Health & Personal Care
    5001: {"l1": 50, "name": "Knee Braces & Orthopedic Supports"},
    5002: {"l1": 50, "name": "Massage Guns & Recovery Gear"},
    5003: {"l1": 50, "name": "Vitamins, Supplements & Nutrition"},
    5004: {"l1": 50, "name": "Personal Care & Home Wellness"},
    # 60: Apparel & Accessories
    6001: {"l1": 60, "name": "Thermal Wear, Tops & Hoodies"},
    6002: {"l1": 60, "name": "Outerwear, Coats & Jackets"},
    6003: {"l1": 60, "name": "Hats, Scarves, Eyewear & Accessories"},
    6004: {"l1": 60, "name": "Watches & Fine Jewelry"},
    # 70: Beauty & Grooming
    7001: {"l1": 70, "name": "Serums & Anti-Aging Treatments"},
    7002: {"l1": 70, "name": "Moisturizers & Daily Skincare"},
    7003: {"l1": 70, "name": "Makeup, Lip Care & Cosmetic Tools"},
    7004: {"l1": 70, "name": "Sunscreen & Facial Cleansers"},
    7005: {"l1": 70, "name": "Hair Care, Bath & Fragrance"},
    # 80: Sports & Outdoors
    8001: {"l1": 80, "name": "Camping Tents & Shelters"},
    8002: {"l1": 80, "name": "Camp Lanterns, Stoves & Patio Living"},
    8003: {"l1": 80, "name": "Outdoor Shells & Performance Jackets"},
    8004: {"l1": 80, "name": "Hydration, Coolers & Trail Gear"},
    8005: {"l1": 80, "name": "Fitness, Sports & Recreation"},
}

# ---------------------------------------------------------------------------
# Canonical color_group Enum (13 values + None for non-color consumables)
# ---------------------------------------------------------------------------
CANONICAL_COLORS: set[str] = {
    "black",
    "white",
    "beige",
    "silver",
    "gray",
    "red",
    "pink",
    "blue",
    "green",
    "yellow",
    "brown",
    "purple",
    "multi",
}

RAW_COLOR_MAP: dict[str, str] = {
    "black": "black",
    "jet black": "black",
    "obsidian": "black",
    "onyx": "black",
    "charcoal": "black",
    "espresso": "brown",
    "white": "white",
    "off-white": "white",
    "ivory": "beige",
    "cream": "beige",
    "beige": "beige",
    "khaki": "beige",
    "tan": "beige",
    "sand": "beige",
    "oatmeal": "beige",
    "champagne": "beige",
    "taupe": "beige",
    "nude": "beige",
    "silver": "silver",
    "chrome": "silver",
    "stainless": "silver",
    "steel": "silver",
    "platinum": "silver",
    "titanium": "silver",
    "nickel": "silver",
    "gray": "gray",
    "grey": "gray",
    "slate": "gray",
    "graphite": "gray",
    "ash": "gray",
    "pewter": "gray",
    "red": "red",
    "crimson": "red",
    "burgundy": "red",
    "maroon": "red",
    "wine": "red",
    "scarlet": "red",
    "coral": "red",
    "rust": "red",
    "pink": "pink",
    "rose": "pink",
    "magenta": "pink",
    "blush": "pink",
    "peach": "pink",
    "blue": "blue",
    "navy": "blue",
    "cobalt": "blue",
    "indigo": "blue",
    "teal": "blue",
    "cyan": "blue",
    "turquoise": "blue",
    "aqua": "blue",
    "sky": "blue",
    "denim": "blue",
    "green": "green",
    "olive": "green",
    "mint": "green",
    "emerald": "green",
    "sage": "green",
    "forest": "green",
    "lime": "green",
    "moss": "green",
    "yellow": "yellow",
    "gold": "yellow",
    "golden": "yellow",
    "amber": "yellow",
    "mustard": "yellow",
    "orange": "yellow",
    "brass": "yellow",
    "bronze": "brown",
    "copper": "brown",
    "brown": "brown",
    "coffee": "brown",
    "walnut": "brown",
    "chestnut": "brown",
    "camel": "brown",
    "chocolate": "brown",
    "wood": "brown",
    "mahogany": "brown",
    "cognac": "brown",
    "purple": "purple",
    "violet": "purple",
    "lavender": "purple",
    "plum": "purple",
    "lilac": "purple",
    "multi": "multi",
    "multicolor": "multi",
    "multi-colored": "multi",
    "multicolored": "multi",
    "assorted": "multi",
    "rainbow": "multi",
    "clear": "white",
    "transparent": "white",
}

# Conservative English e-commerce synonym enrichment (skipped when suppress_synonyms=True)
ENGLISH_SYNONYMS: dict[str, list[str]] = {
    "running shoes": ["sneakers", "trainers", "athletic shoes"],
    "backpack": ["rucksack", "daypack", "bookbag"],
    "carry-on": ["suitcase", "luggage", "cabin bag"],
    "suitcase": ["luggage", "carry-on"],
    "earbuds": ["headphones", "wireless earphones", "in-ear"],
    "headphones": ["earphones", "headset"],
    "cordless vacuum": ["stick vacuum", "vacuum cleaner"],
    "dehumidifier": ["moisture absorber", "air dryer"],
    "tumbler": ["insulated mug", "travel mug", "thermos"],
    "knee brace": ["knee stabilizer", "knee sleeve", "joint support"],
    "air fryer": ["convection fryer", "countertop fryer"],
    "office chair": ["desk chair", "ergonomic chair", "task chair"],
    "coffee maker": ["coffee brewer", "espresso"],
    "desk lamp": ["table lamp", "reading light"],
}

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_MODEL_PAIR_RE = re.compile(r"\b([a-z]{2,10})[\s\-_]+([a-z]?\d{1,5}[a-z0-9]{0,4})\b", re.I)
_ALNUM_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.I)
_WORD_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def contains_cjk(text: str | None) -> bool:
    """Return True if any CJK or full-width punctuation character appears in text."""
    if not text:
        return False
    return bool(_CJK_RE.search(str(text)))


def strip_non_english_noise(text: str) -> str:
    """Replace CJK punctuation with ASCII equivalents, strip any CJK chars, and normalize whitespace."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    for bad, good in (
        ("\u3010", "["),
        ("\u3011", "]"),
        ("\u300c", '"'),
        ("\u300d", '"'),
        ("\u300e", '"'),
        ("\u300f", '"'),
        ("\u300a", '"'),
        ("\u300b", '"'),
        ("\u3001", ", "),
        ("\u3002", ". "),
        ("\u3000", " "),
    ):
        s = s.replace(bad, good)
    s = _CJK_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def get_adc_credentials(project_id: str = PROJECT_ID):
    """Return ADC credentials (or explicit short-lived GCP_ACCESS_TOKEN if set), binding quota_project_id."""
    explicit_token = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    if explicit_token:
        import google.oauth2.credentials

        creds = google.oauth2.credentials.Credentials(token=explicit_token)
        effective_project = (project_id or "").strip()
        if effective_project and hasattr(creds, "with_quota_project"):
            creds = creds.with_quota_project(effective_project)
        return creds

    creds, _ = google.auth.default()
    effective_project = (project_id or "").strip()
    if effective_project and hasattr(creds, "with_quota_project"):
        creds = creds.with_quota_project(effective_project)
    return creds


def normalize_nfkc(text: str) -> str:
    """Apply Unicode NFKC normalization, lowercase, and whitespace collapse."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_color(raw: str | None) -> str | None:
    """Map raw color string to canonical color_group enum or None."""
    if not raw:
        return None
    s = normalize_nfkc(raw)
    if s in CANONICAL_COLORS:
        return s
    for k, v in RAW_COLOR_MAP.items():
        if re.search(rf"\b{re.escape(k)}\b", s):
            return v
    for k, v in RAW_COLOR_MAP.items():
        if k in s:
            return v
    return None


def build_search_text_nfkc(
    sku_code: str,
    product_id: int,
    title: str,
    brand_name: str,
    l1_category_id: int,
    l2_category_id: int,
    color_group: str | None,
    specs_short: str,
    fulfillment_tags: Iterable[str] = (),
    stock_status: str = "IN_STOCK",
    extra_aliases: Iterable[str] = (),
    suppress_synonyms: bool = False,
) -> str:
    """Build lowercased, NFKC-normalized English lexical text for BM25, tsvector & pg_trgm.

    Designed for AlloyDB Express PG18 dual-track lexical search:
      - GA `to_tsvector('english', search_text_nfkc)` (stored generated column)
      - GA `pg_trgm` (`gin_trgm_ops`: `similarity()` / `word_similarity()` / substring LIKE)
      - Preview `pg_textsearch` BM25 (`text_config = 'english'`)
    """
    parts: list[str] = [
        str(product_id),
        sku_code,
        brand_name,
        title,
        specs_short,
        L1_CATEGORIES[l1_category_id]["name"],
        L2_CATEGORIES[l2_category_id]["name"],
    ]
    if color_group:
        parts.append(color_group)
    for tag in fulfillment_tags:
        parts.append(tag)
    if stock_status == "IN_STOCK":
        parts.append("in stock")
    for al in extra_aliases:
        parts.append(al)

    raw_joined = normalize_nfkc(" ".join(p for p in parts if p))

    # Preserve compound alphanumeric model codes in both spaced & compact forms
    # e.g., "rtx 5080" -> "rtx5080"; "dyson v15" -> "dysonv15"; "wf-1000xm5" -> "wf1000xm5"
    compact_codes: list[str] = []
    for m in _MODEL_PAIR_RE.finditer(raw_joined):
        compact_codes.append(f"{m.group(1)}{m.group(2)}")
    for m in _ALNUM_TOKEN_RE.finditer(raw_joined):
        tok = m.group(0)
        if "-" in tok:
            compact_codes.append(tok.replace("-", ""))

    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if t and t not in seen:
            seen.add(t)
            tokens.append(t)

    header = normalize_nfkc(f"{product_id} {sku_code} {brand_name} {title}")

    for tok in _WORD_SPLIT_RE.split(raw_joined):
        if tok:
            _add(tok)

    for code in compact_codes:
        _add(code)

    if not suppress_synonyms:
        for trigger, syns in ENGLISH_SYNONYMS.items():
            if trigger in raw_joined:
                for syn in syns:
                    for tok in _WORD_SPLIT_RE.split(normalize_nfkc(syn)):
                        if tok:
                            _add(tok)

    return f"{header} | {' '.join(tokens)}"


def format_specs_short(
    title: str,
    brand_name: str,
    color_group: str | None,
    highlights: Iterable[str],
    max_chars: int = 240,
) -> str:
    """Format compact <150-token English summary fed to ai.rank(), ai.if() & multimodal embeddings."""
    bits = [title if brand_name.lower() in title.lower() else f"{brand_name} {title}"]
    if color_group:
        bits.append(f"Color: {color_group}")
    hl = " / ".join(h.strip() for h in highlights if h and h.strip())
    if hl:
        bits.append(hl)
    out = " | ".join(bits)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > max_chars:
        out = out[: max_chars - 1].rstrip() + "..."
    return out


def build_multimodal_embed_text(
    title: str,
    brand_name: str,
    color_group: str | None,
    specs_short: str,
) -> str:
    """Canonical structured English text paired with 512x512 JPEG for gemini-embedding-2."""
    color_str = color_group if color_group else "unspecified"
    return (
        f"title: {title} | "
        f"brand: {brand_name} | "
        f"color: {color_str} | "
        f"text: {specs_short}"
    )


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def standardize_to_512_jpeg(raw_bytes: bytes, quality: int = 88) -> bytes:
    """Convert any image to a clean 512x512 RGB JPEG with aspect-ratio-preserving white pad."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            im = im.convert("RGB")

        w, h = im.size
        if w == 512 and h == 512:
            canvas = im
        else:
            scale = min(512.0 / max(w, 1), 512.0 / max(h, 1))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (512, 512), (255, 255, 255))
            offset = ((512 - nw) // 2, (512 - nh) // 2)
            canvas.paste(resized, offset)

        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()
