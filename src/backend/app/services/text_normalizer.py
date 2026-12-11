"""Pure English NFKC text normalization, model-code tokenization & USD budget parsing.

100% English & USD ($):
  - Zero CJK tokenizers, zero hardcoded domain vocabularies, zero hardcoded RRF weights.
  - Stays aligned with `data_pipeline/text_utils.py` (`search_text_nfkc` + PostgreSQL
    `to_tsvector('english', ...)` + `pg_trgm` + `pg_textsearch` BM25 `'english'`).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass

# Purely visual UI color swatches keyed by canonical `color_group` values (no domain synonym logic)
COLOR_HEX_SWATCHES: dict[str, tuple[str, str]] = {
    "black": ("Black", "#1F2937"),
    "white": ("White", "#F9FAFB"),
    "beige": ("Beige", "#E5D3B3"),
    "silver": ("Silver", "#C0C5CE"),
    "gray": ("Gray", "#6B7280"),
    "red": ("Red", "#DC2626"),
    "pink": ("Pink", "#F472B6"),
    "blue": ("Blue", "#2563EB"),
    "green": ("Green", "#16A34A"),
    "yellow": ("Yellow", "#EAB308"),
    "orange": ("Orange", "#EA580C"),
    "brown": ("Brown", "#8B5A2B"),
    "purple": ("Purple", "#7C3AED"),
    "multi": ("Multicolor", "#EC4899"),
}

_SKU_PREFIX_RE = re.compile(r"^(?:sku|item|product[\s_\-]?id|model)[\s:#\-]+", re.I)
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.I)
_MODEL_PAIR_COMPACT_RE = re.compile(r"\b([a-z]{2,10})[\s\-_]+([a-z]?\d{1,5}[a-z0-9]{0,4})\b", re.I)

# Syntactic English USD ($) budget / range / ceiling / floor parsers (pure numeric grammar)
_USD_RANGE_DOLLAR_RE = re.compile(
    r"(?:\$|usd\s*)\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?\s*(?:-|–|—|~|to)\s*(?:\$|usd\s*)?\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?\b",
    re.I,
)
_USD_RANGE_BETWEEN_RE = re.compile(
    r"\b(?:between|from)\s+(?:\$|usd\s*)?([\d,]+(?:\.\d{1,2})?)\s*(k)?\s+(?:and|to|-)\s+(?:\$|usd\s*)?([\d,]+(?:\.\d{1,2})?)\s*(k)?\b",
    re.I,
)
_USD_RANGE_RIGHT_DOLLAR_RE = re.compile(
    r"\b([\d,]+(?:\.\d{1,2})?)\s*(k)?\s*(?:-|–|—|~|to)\s*(?:\$|usd\s*)\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?\b",
    re.I,
)
_USD_MAX_PREFIX_RE = re.compile(
    r"(?:under|below|less\s+than|at\s+most|up\s+to|max(?:imum)?|<=|≤|budget(?:\s+of)?)\s*(?:\$|usd\s*)?\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?(?:\s*(?:usd|dollars?))?\b",
    re.I,
)
_USD_MAX_SUFFIX_RE = re.compile(
    r"(?:\$|usd\s*)\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?\s*(?:or\s+less|or\s+under|and\s+under|max(?:imum)?|ceiling)\b",
    re.I,
)
_USD_MIN_PREFIX_RE = re.compile(
    r"(?:over|above|more\s+than|at\s+least|min(?:imum)?|>=|≥)\s*(?:\$|usd\s*)?\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?(?:\s*(?:usd|dollars?))?\b",
    re.I,
)
_USD_MIN_PLUS_RE = re.compile(
    r"(?:\$|usd\s*)\s*([\d,]+(?:\.\d{1,2})?)\s*(k)?\s*(?:\+|or\s+more|and\s+up)\b",
    re.I,
)


def normalize_nfkc(text: str) -> str:
    """Apply Unicode NFKC normalization, lowercase, and whitespace collapse."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_usd_amount(num_str: str, k_suffix: str | None) -> float:
    val = float(num_str.replace(",", ""))
    if k_suffix and k_suffix.lower() == "k":
        val *= 1000.0
    return round(val, 2)


def parse_usd_budget(text: str) -> tuple[float | None, float | None]:
    """Extract (min_price_usd, max_price_usd) from natural English USD phrases.

    Examples:
        - "under $100"               -> (None, 100.0)
        - "below $50"                -> (None, 50.0)
        - "$50-$150"                 -> (50.0, 150.0)
        - "<= $200"                  -> (None, 200.0)
        - "over $75 and under $200"  -> (75.0, 200.0)
        - "between $40 and $120"     -> (40.0, 120.0)
        - "under $1.5k"              -> (None, 1500.0)
        - "20-inch carry-on"         -> (None, None)
    """
    if not text:
        return None, None
    norm = normalize_nfkc(text)

    for rx in (_USD_RANGE_DOLLAR_RE, _USD_RANGE_BETWEEN_RE, _USD_RANGE_RIGHT_DOLLAR_RE):
        m = rx.search(norm)
        if m:
            p1 = _parse_usd_amount(m.group(1), m.group(2))
            p2 = _parse_usd_amount(m.group(3), m.group(4))
            return (min(p1, p2), max(p1, p2))

    min_usd: float | None = None
    max_usd: float | None = None

    for rx in (_USD_MAX_PREFIX_RE, _USD_MAX_SUFFIX_RE):
        m_max = rx.search(norm)
        if m_max:
            max_usd = _parse_usd_amount(m_max.group(1), m_max.group(2))
            break

    for rx in (_USD_MIN_PREFIX_RE, _USD_MIN_PLUS_RE):
        m_min = rx.search(norm)
        if m_min:
            min_usd = _parse_usd_amount(m_min.group(1), m_min.group(2))
            break

    if min_usd is not None and max_usd is not None and min_usd > max_usd:
        min_usd, max_usd = max_usd, min_usd

    return min_usd, max_usd


def escape_like_pattern(text: str) -> str:
    """Escape PostgreSQL LIKE metacharacters (\\, %, _) for safe pg_trgm substring matching."""
    return (
        text.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


@dataclass(frozen=True)
class NormalizedQuery:
    raw_query: str
    nfkc_query: str
    query_tsv: str        # Clean space-separated English tokens for tsvector('english') & BM25
    query_trgm: str       # Lowercased NFKC string / SKU code for pg_trgm LIKE & word_similarity
    tokens: list[str]
    stripped_sku: str | None


def normalize_search_query(raw_query: str) -> NormalizedQuery:
    """Normalize an English shopper query aligned with product_catalog.search_text_nfkc."""
    nfkc = normalize_nfkc(raw_query)

    # Strip explicit leading "SKU " / "Item # " prefix when followed by an SKU/ID token
    stripped_sku: str | None = None
    effective = nfkc
    m_pref = _SKU_PREFIX_RE.match(nfkc)
    if m_pref:
        rest = nfkc[m_pref.end() :].strip()
        if rest and re.fullmatch(r"[a-z0-9\-]{4,32}", rest):
            stripped_sku = rest
            effective = rest

    tokens: list[str] = []
    seen: set[str] = set()
    for m in _TOKEN_RE.finditer(effective):
        tok = m.group(0)
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)

    query_tsv = " ".join(tokens) if tokens else effective
    query_trgm = effective
    return NormalizedQuery(
        raw_query=raw_query,
        nfkc_query=nfkc,
        query_tsv=query_tsv,
        query_trgm=query_trgm,
        tokens=tokens,
        stripped_sku=stripped_sku,
    )


def build_catalog_search_text_nfkc(
    *,
    product_id: int,
    sku_code: str,
    title: str,
    brand_name: str,
    specs_short: str,
    color_group: str | None = None,
    category_name: str = "",
) -> str:
    """Build index-aligned search_text_nfkc when onboarding a live SKU in AI Catalog Studio."""
    parts = [str(product_id), sku_code, brand_name, title, specs_short, category_name]
    if color_group:
        parts.append(color_group)
    raw = normalize_nfkc(" ".join(p for p in parts if p))
    header = normalize_nfkc(f"{product_id} {sku_code} {brand_name} {title}")

    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if t and t not in seen:
            seen.add(t)
            tokens.append(t)

    for m in _TOKEN_RE.finditer(raw):
        tok = m.group(0)
        _add(tok)
        if "-" in tok:
            _add(tok.replace("-", ""))

    for m in _MODEL_PAIR_COMPACT_RE.finditer(raw):
        _add(f"{m.group(1)}{m.group(2)}")

    return f"{header} | {' '.join(tokens)}"


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def color_meta_for(color_group: str) -> tuple[str, str]:
    """Return (English label, hex swatch) for a canonical color_group."""
    key = color_group.strip().lower()
    if key in COLOR_HEX_SWATCHES:
        return COLOR_HEX_SWATCHES[key]
    return (key.replace("_", " ").title(), "#9CA3AF")
