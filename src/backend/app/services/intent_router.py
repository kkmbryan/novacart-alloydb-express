"""< 1 ms Database-Driven Aho-Corasick Intent Router, English/USD Track B CIR Parser & Edge Rescue.

Strict Zero-Hardcoding Guarantees:
  - ZERO hardcoded domain dictionaries, brand lists, cue lists, category nouns,
    color synonym maps, or RRF weight literals exist in Python source code.
  - All 5 intent policies (`intent_router_policies`) and unified vocabularies
    (`v_intent_router_dictionary`) are loaded from AlloyDB at startup and on live
    hot-reload (`POST /api/v1/admin/intent-router/reload`) into immutable
    pure-Python Aho-Corasick tries (O(L + z) single-pass scan).
  - 100% English & USD ($): parses USD budgets (`under $100`, `below $50`,
    `$50-$150`, `<= $200`), English colors (`cir_color`), and attributes (`cir_attribute`).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import google.auth
from google import genai
from google.genai import types

from app.config import Settings
from app.services.aho_corasick import (
    VALID_MATCH_MODES,
    AhoCorasickAutomaton,
    matches_mode,
)
from app.services.text_normalizer import (
    NormalizedQuery,
    normalize_nfkc,
    normalize_search_query,
    parse_usd_budget,
)

logger = logging.getLogger(__name__)

# Required 5-class intent policy codes governed strictly by AlloyDB `intent_router_policies`
REQUIRED_INTENT_POLICIES: frozenset[str] = frozenset(
    {
        "EXACT_SKU_MODEL",
        "BRAND_CATEGORY",
        "ATTRIBUTE_SPECIFIC",
        "NATURAL_LANGUAGE",
        "BROAD_EXPLORATORY",
    }
)

# Namespaces compiled into the single-pass query Aho-Corasick automaton
_QUERY_AUTOMATON_NAMESPACES: frozenset[str] = frozenset(
    {
        "brand",
        "nl_cue_en",
        "attr_cue",
        "category_noun",
        "device_placeholder",
    }
)

# Namespaces compiled into the single-pass Track B CIR Aho-Corasick automaton
_CIR_AUTOMATON_NAMESPACES: frozenset[str] = frozenset(
    {
        "cir_color",
        "cir_attribute",
    }
)

# Purely syntactic / structural regexes ONLY (zero domain terms or weights)
_PURE_NUMERIC_SKU_RE = re.compile(r"^\d{5,12}$")
_ALNUM_MODEL_TOKEN_RE = re.compile(
    r"^(?:[a-z]{1,8}(?:-[a-z0-9]{1,8})*[-]?\d{1,5}[a-z0-9\-]{0,8}|\d{2,4}[a-z]{1,4})$",
    re.I,
)
_EN_WORD_RE = re.compile(r"[a-z]+")


@dataclass(frozen=True, slots=True)
class RouterTermRecord:
    """Typed dictionary record loaded from AlloyDB `v_intent_router_dictionary`."""

    namespace: str
    pattern: str
    canonical_value: str
    canonical_label: str | None = None
    match_mode: str = "auto"
    priority: int = 100
    source: str = "alloydb"


@dataclass(frozen=True, slots=True)
class RouterPolicyRecord:
    """Typed intent policy record loaded from AlloyDB `intent_router_policies`."""

    intent_code: str
    w_kw: float
    w_vec: float
    rrf_k: int = 60
    gate_rerank: bool = False
    rerank_top_n: int = 30
    description: str = ""
    params_json: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RouterSnapshot:
    """Immutable compiled runtime snapshot swapped atomically on load/hot-reload."""

    query_automaton: AhoCorasickAutomaton[RouterTermRecord]
    cir_automaton: AhoCorasickAutomaton[RouterTermRecord]
    policies: dict[str, RouterPolicyRecord]
    tech_spec_exclusions: frozenset[str]
    model_pair_re: re.Pattern[str] | None
    unit_number_re: re.Pattern[str] | None
    color_labels: dict[str, str]
    stats: dict[str, Any]


@dataclass(frozen=True)
class IntentDecision:
    intent: str
    w_kw: float
    w_vec: float
    rrf_k: int
    trigger_rerank: bool
    rerank_top_n: int
    reason: str
    matched_brand: str | None = None
    matched_attrs: list[str] = field(default_factory=list)
    parsed_min_price_usd: float | None = None
    parsed_max_price_usd: float | None = None
    router_ms: float = 0.0


@dataclass(frozen=True)
class TrackBResult:
    raw_modifier_text: str
    target_color: str | None
    target_color_label: str | None
    min_price_usd: float | None
    max_price_usd: float | None
    attributes: list[str] = field(default_factory=list)
    extractor: str = "none"
    extractor_ms: float = 0.0


def _coerce_term_record(
    item: RouterTermRecord | Mapping[str, Any],
    default_source: str,
) -> RouterTermRecord:
    if isinstance(item, RouterTermRecord):
        return item
    if isinstance(item, Mapping):
        raw_label = item.get("canonical_label")
        label = str(raw_label).strip() if raw_label is not None and str(raw_label).strip() else None
        return RouterTermRecord(
            namespace=str(item["namespace"]).strip(),
            pattern=str(item["pattern"]),
            canonical_value=str(item["canonical_value"]).strip(),
            canonical_label=label,
            match_mode=str(item.get("match_mode") or "auto").strip(),
            priority=int(item.get("priority", 100)),
            source=str(item.get("source") or default_source).strip(),
        )
    raise TypeError(f"Unsupported term record type: {type(item)!r}")


def _coerce_policy_record(
    item: RouterPolicyRecord | Mapping[str, Any],
) -> RouterPolicyRecord:
    if isinstance(item, RouterPolicyRecord):
        return item
    if isinstance(item, Mapping):
        raw_params = item.get("params_json")
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, str):
            params = json.loads(raw_params) if raw_params.strip() else {}
        elif isinstance(raw_params, Mapping):
            params = dict(raw_params)
        else:
            raise TypeError(f"Unsupported params_json type: {type(raw_params)!r}")

        return RouterPolicyRecord(
            intent_code=str(item["intent_code"]).strip(),
            w_kw=float(item["w_kw"]),
            w_vec=float(item["w_vec"]),
            rrf_k=int(item.get("rrf_k", 60)),
            gate_rerank=bool(item.get("gate_rerank", False)),
            rerank_top_n=int(item.get("rerank_top_n", 30)),
            description=str(item.get("description") or ""),
            params_json=params,
        )
    raise TypeError(f"Unsupported policy record type: {type(item)!r}")


def _should_trigger_rerank(
    policy: RouterPolicyRecord,
    *,
    selective_gating: bool,
    page: int,
) -> bool:
    if page != 1:
        return False
    if selective_gating:
        return bool(policy.gate_rerank)
    return True


class IntentRouter:
    """Zero-hardcode Aho-Corasick Intent Router + English/USD Track B CIR Parser + Edge Rescue."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._snapshot: RouterSnapshot | None = None
        self._genai_client: genai.Client | None = None

    @property
    def is_initialized(self) -> bool:
        return self._snapshot is not None

    def _require_snapshot(self) -> RouterSnapshot:
        snap = self._snapshot
        if snap is None:
            raise RuntimeError(
                "IntentRouter is not initialized; load terms and policies from AlloyDB first."
            )
        return snap

    def load_from_records(
        self,
        terms: Iterable[RouterTermRecord | Mapping[str, Any]],
        policies: Iterable[RouterPolicyRecord | Mapping[str, Any]],
        *,
        source: str = "alloydb",
    ) -> dict[str, Any]:
        """Compile DB terms & policies into immutable Aho-Corasick tries and swap atomically."""
        t0 = time.perf_counter()

        # 1. Validate required 5-class intent policies
        policy_map: dict[str, RouterPolicyRecord] = {}
        for raw_policy in policies:
            pol = _coerce_policy_record(raw_policy)
            if not (0.0 <= pol.w_kw <= 1.0) or not (0.0 <= pol.w_vec <= 1.0):
                raise ValueError(
                    f"Invalid RRF weights for policy {pol.intent_code!r}: "
                    f"w_kw={pol.w_kw}, w_vec={pol.w_vec}"
                )
            if pol.rrf_k <= 0:
                raise ValueError(f"Invalid rrf_k for policy {pol.intent_code!r}: {pol.rrf_k}")
            policy_map[pol.intent_code] = pol

        missing_policies = REQUIRED_INTENT_POLICIES - set(policy_map.keys())
        if missing_policies:
            raise ValueError(
                f"Missing required intent router policies: {sorted(missing_policies)}"
            )

        # 2. Normalize & deterministically deduplicate terms by (namespace, pattern)
        deduped: dict[tuple[str, str], RouterTermRecord] = {}
        for raw_term in terms:
            rec = _coerce_term_record(raw_term, default_source=source)
            if rec.match_mode not in VALID_MATCH_MODES:
                raise ValueError(
                    f"Invalid match_mode {rec.match_mode!r} for ({rec.namespace!r}, {rec.pattern!r})"
                )
            norm_pat = normalize_nfkc(rec.pattern)
            if not norm_pat:
                continue

            normalized_rec = RouterTermRecord(
                namespace=rec.namespace,
                pattern=norm_pat,
                canonical_value=rec.canonical_value,
                canonical_label=rec.canonical_label,
                match_mode=rec.match_mode,
                priority=rec.priority,
                source=rec.source,
            )
            key = (normalized_rec.namespace, normalized_rec.pattern)
            existing = deduped.get(key)
            if existing is None or (normalized_rec.priority, normalized_rec.canonical_value) < (
                existing.priority,
                existing.canonical_value,
            ):
                deduped[key] = normalized_rec

        if not deduped:
            raise ValueError(
                "IntentRouter requires non-empty term records; received 0 valid terms."
            )

        # 3. Compile query trie, CIR trie, exclusions, dynamic regexes, English color labels
        query_automaton: AhoCorasickAutomaton[RouterTermRecord] = AhoCorasickAutomaton()
        cir_automaton: AhoCorasickAutomaton[RouterTermRecord] = AhoCorasickAutomaton()
        tech_spec_set: set[str] = set()
        model_prefixes: set[str] = set()
        unit_suffixes: set[str] = set()
        cir_color_records: list[RouterTermRecord] = []
        brand_patterns = 0

        for term in deduped.values():
            ns = term.namespace
            if ns in _QUERY_AUTOMATON_NAMESPACES:
                query_automaton.add_word(term.pattern, term)
                if ns == "brand":
                    brand_patterns += 1
            elif ns in _CIR_AUTOMATON_NAMESPACES:
                cir_automaton.add_word(term.pattern, term)
                if ns == "cir_color":
                    cir_color_records.append(term)
            elif ns == "tech_spec_exclusion":
                tech_spec_set.add(term.pattern)
            elif ns == "model_code_prefix":
                model_prefixes.add(term.pattern)
            elif ns == "unit_suffix":
                unit_suffixes.add(term.pattern)

        query_automaton.build()
        cir_automaton.build()

        model_pair_re: re.Pattern[str] | None = None
        if model_prefixes:
            sorted_prefixes = sorted(model_prefixes, key=lambda s: (-len(s), s))
            model_pair_re = re.compile(
                rf"\b(?:{'|'.join(re.escape(p) for p in sorted_prefixes)})(?:[\s\-]+[a-z]?\d{{1,5}}[a-z0-9]*)\b",
                re.I,
            )

        unit_number_re: re.Pattern[str] | None = None
        if unit_suffixes:
            sorted_suffixes = sorted(unit_suffixes, key=lambda s: (-len(s), s))
            unit_number_re = re.compile(
                rf"^\d+(?:\.\d+)?(?:{'|'.join(re.escape(s) for s in sorted_suffixes)})$",
                re.I,
            )

        color_labels: dict[str, str] = {}
        for color_rec in sorted(cir_color_records, key=lambda r: (r.priority, r.canonical_value)):
            if color_rec.canonical_value:
                label = color_rec.canonical_label or color_rec.canonical_value.title()
                color_labels.setdefault(color_rec.canonical_value, label)

        total_build_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        loaded_at = datetime.now(timezone.utc).isoformat()
        stats: dict[str, Any] = {
            "initialized": True,
            "engine": "aho_corasick",
            "source": source,
            "loaded_at": loaded_at,
            "total_terms": len(deduped),
            "brand_patterns": brand_patterns,
            "query_trie_patterns": query_automaton.pattern_count,
            "query_trie_nodes": query_automaton.node_count,
            "cir_trie_patterns": cir_automaton.pattern_count,
            "cir_trie_nodes": cir_automaton.node_count,
            "policy_count": len(policy_map),
            "build_ms": total_build_ms,
        }

        snapshot = RouterSnapshot(
            query_automaton=query_automaton,
            cir_automaton=cir_automaton,
            policies=policy_map,
            tech_spec_exclusions=frozenset(tech_spec_set),
            model_pair_re=model_pair_re,
            unit_number_re=unit_number_re,
            color_labels=color_labels,
            stats=stats,
        )
        # Atomic pointer swap (thread-safe for concurrent readers)
        self._snapshot = snapshot
        return self.describe()

    def describe(self) -> dict[str, Any]:
        snap = self._snapshot
        if snap is None:
            return {
                "initialized": False,
                "engine": "aho_corasick",
                "source": None,
                "loaded_at": None,
                "total_terms": 0,
                "brand_patterns": 0,
                "query_trie_patterns": 0,
                "query_trie_nodes": 0,
                "cir_trie_patterns": 0,
                "cir_trie_nodes": 0,
                "policy_count": 0,
                "build_ms": 0.0,
            }
        return dict(snap.stats)

    def classify(
        self,
        raw_query: str,
        *,
        normalized: NormalizedQuery | None = None,
        selective_gating: bool = True,
        page: int = 1,
    ) -> IntentDecision:
        """Deterministically classify an English query into 5 intents in a single O(L + z) pass."""
        snap = self._require_snapshot()
        t0 = time.perf_counter()
        nq = normalized or normalize_search_query(raw_query)
        q = nq.nfkc_query
        tokens = nq.tokens
        min_usd, max_usd = parse_usd_budget(raw_query)

        # Single O(L + z) Aho-Corasick pass collecting brand, NL cues, and attribute cues
        best_brand_key: tuple[int, int, int] | None = None
        matched_brand: str | None = None
        has_nl_cue_en = False
        attr_hits: list[str] = []
        seen_attr_hits: set[str] = set()

        for m in snap.query_automaton.iter_matches(q):
            term = m.payload
            ns = term.namespace
            if ns not in ("brand", "nl_cue_en", "attr_cue"):
                continue
            if not matches_mode(q, m.start, m.end, m.pattern, term.match_mode):
                continue
            if ns == "brand":
                rank_key = (-len(m.pattern), term.priority, m.start)
                if best_brand_key is None or rank_key < best_brand_key:
                    best_brand_key = rank_key
                    matched_brand = term.canonical_value
            elif ns == "nl_cue_en":
                has_nl_cue_en = True
            elif ns == "attr_cue":
                val = term.canonical_value
                if val not in seen_attr_hits:
                    seen_attr_hits.add(val)
                    attr_hits.append(val)

        # 1. EXACT_SKU_MODEL
        sku_policy = snap.policies["EXACT_SKU_MODEL"]
        sku_max_tokens = int(sku_policy.params_json.get("max_tokens", 5))
        is_exact_sku = False
        sku_reason = ""
        if nq.stripped_sku or _PURE_NUMERIC_SKU_RE.fullmatch(q.replace("-", "")):
            is_exact_sku = True
            sku_reason = "Explicit numeric or prefixed SKU identifier match"
        elif len(tokens) <= sku_max_tokens and not has_nl_cue_en:
            if snap.model_pair_re is not None and snap.model_pair_re.search(q):
                is_exact_sku = True
                sku_reason = "Brand/series + model number code match"
            else:
                for tok in tokens:
                    if tok in snap.tech_spec_exclusions:
                        continue
                    if snap.unit_number_re is not None and snap.unit_number_re.fullmatch(tok):
                        continue
                    if (
                        _ALNUM_MODEL_TOKEN_RE.fullmatch(tok)
                        and any(c.isdigit() for c in tok)
                        and any(c.isalpha() for c in tok)
                    ):
                        is_exact_sku = True
                        sku_reason = f"Alphanumeric model/SKU token '{tok}' match"
                        break

        if is_exact_sku:
            return IntentDecision(
                intent="EXACT_SKU_MODEL",
                w_kw=sku_policy.w_kw,
                w_vec=sku_policy.w_vec,
                rrf_k=sku_policy.rrf_k,
                trigger_rerank=_should_trigger_rerank(
                    sku_policy, selective_gating=selective_gating, page=page
                ),
                rerank_top_n=sku_policy.rerank_top_n,
                reason=f"{sku_reason} ({sku_policy.description})" if sku_policy.description else sku_reason,
                matched_brand=matched_brand,
                matched_attrs=attr_hits,
                parsed_min_price_usd=min_usd,
                parsed_max_price_usd=max_usd,
                router_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # 2. NATURAL_LANGUAGE
        nl_policy = snap.policies["NATURAL_LANGUAGE"]
        min_en_words = int(nl_policy.params_json.get("min_en_words", 5))
        max_attr_hits_for_en_nl = int(nl_policy.params_json.get("max_attr_hits_for_en_nl", 2))
        en_words = _EN_WORD_RE.findall(q)
        if (
            has_nl_cue_en
            or (len(en_words) >= min_en_words and len(attr_hits) <= max_attr_hits_for_en_nl)
            or (max_usd is not None or min_usd is not None)
        ):
            reason = nl_policy.description or "Conversational / persona / budget natural-language query"
            return IntentDecision(
                intent="NATURAL_LANGUAGE",
                w_kw=nl_policy.w_kw,
                w_vec=nl_policy.w_vec,
                rrf_k=nl_policy.rrf_k,
                trigger_rerank=_should_trigger_rerank(
                    nl_policy, selective_gating=selective_gating, page=page
                ),
                rerank_top_n=nl_policy.rerank_top_n,
                reason=reason,
                matched_brand=matched_brand,
                matched_attrs=attr_hits,
                parsed_min_price_usd=min_usd,
                parsed_max_price_usd=max_usd,
                router_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # 3. BRAND_CATEGORY
        brand_policy = snap.policies["BRAND_CATEGORY"]
        brand_max_tokens = int(brand_policy.params_json.get("max_tokens", 4))
        brand_max_attr_hits = int(brand_policy.params_json.get("max_attr_hits", 1))
        if (
            matched_brand
            and len(attr_hits) <= brand_max_attr_hits
            and len(tokens) <= brand_max_tokens
        ):
            reason = f"Brand match '{matched_brand}' ({brand_policy.description})" if brand_policy.description else f"Brand match '{matched_brand}'"
            return IntentDecision(
                intent="BRAND_CATEGORY",
                w_kw=brand_policy.w_kw,
                w_vec=brand_policy.w_vec,
                rrf_k=brand_policy.rrf_k,
                trigger_rerank=_should_trigger_rerank(
                    brand_policy, selective_gating=selective_gating, page=page
                ),
                rerank_top_n=brand_policy.rerank_top_n,
                reason=reason,
                matched_brand=matched_brand,
                matched_attrs=attr_hits,
                parsed_min_price_usd=min_usd,
                parsed_max_price_usd=max_usd,
                router_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # 4. ATTRIBUTE_SPECIFIC
        attr_policy = snap.policies["ATTRIBUTE_SPECIFIC"]
        min_attr_hits_solo = int(attr_policy.params_json.get("min_attr_hits_solo", 2))
        min_attr_hits_with_tokens = int(
            attr_policy.params_json.get("min_attr_hits_with_tokens", 1)
        )
        attr_min_tokens = int(attr_policy.params_json.get("min_tokens", 2))
        if len(attr_hits) >= min_attr_hits_solo or (
            len(attr_hits) >= min_attr_hits_with_tokens and len(tokens) >= attr_min_tokens
        ):
            attr_preview = ", ".join(attr_hits[:3])
            reason = f"Attribute filter ({attr_preview})"
            return IntentDecision(
                intent="ATTRIBUTE_SPECIFIC",
                w_kw=attr_policy.w_kw,
                w_vec=attr_policy.w_vec,
                rrf_k=attr_policy.rrf_k,
                trigger_rerank=_should_trigger_rerank(
                    attr_policy, selective_gating=selective_gating, page=page
                ),
                rerank_top_n=attr_policy.rerank_top_n,
                reason=reason,
                matched_brand=matched_brand,
                matched_attrs=attr_hits,
                parsed_min_price_usd=min_usd,
                parsed_max_price_usd=max_usd,
                router_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

        # 5. BROAD_EXPLORATORY
        broad_policy = snap.policies["BROAD_EXPLORATORY"]
        return IntentDecision(
            intent="BROAD_EXPLORATORY",
            w_kw=broad_policy.w_kw,
            w_vec=broad_policy.w_vec,
            rrf_k=broad_policy.rrf_k,
            trigger_rerank=_should_trigger_rerank(
                broad_policy, selective_gating=selective_gating, page=page
            ),
            rerank_top_n=broad_policy.rerank_top_n,
            reason=broad_policy.description or "Broad exploratory browsing query",
            matched_brand=matched_brand,
            matched_attrs=attr_hits,
            parsed_min_price_usd=min_usd,
            parsed_max_price_usd=max_usd,
            router_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    def should_trigger_zero_result_rewrite(
        self,
        normalized: NormalizedQuery,
        intent: IntentDecision,
        lexical_hits: int,
        top1_vec_sim: float,
    ) -> bool:
        """Strictly gate edge typo/colloquial rescue (< 1-2% traffic; never fires on normal hits)."""
        snap = self._require_snapshot()
        if lexical_hits > 0:
            return False
        q = normalized.nfkc_query
        tokens = normalized.tokens
        if not tokens:
            return False

        has_category_noun = False
        has_device_placeholder = False
        for m in snap.query_automaton.iter_matches(q):
            term = m.payload
            ns = term.namespace
            if ns not in ("category_noun", "device_placeholder"):
                continue
            if not matches_mode(q, m.start, m.end, m.pattern, term.match_mode):
                continue
            if ns == "category_noun":
                has_category_noun = True
                break
            if ns == "device_placeholder":
                has_device_placeholder = True

        if has_category_noun:
            return False

        if intent.matched_brand is not None and len(tokens) >= 2:
            return True

        nl_policy = snap.policies["NATURAL_LANGUAGE"]
        raw_threshold = nl_policy.params_json.get("rewrite_vec_sim_threshold")
        if has_device_placeholder:
            return True
        if raw_threshold is not None and top1_vec_sim < float(raw_threshold):
            return True

        return False

    # ------------------------------------------------------------------
    # Track B CIR Deterministic Color / USD Budget / Attribute Parser (< 1 ms)
    # ------------------------------------------------------------------
    def parse_cir_modifier(self, modifier_text: str) -> TrackBResult:
        """Deterministically parse English color, USD budget range/ceiling/floor, and attributes."""
        snap = self._require_snapshot()
        t0 = time.perf_counter()
        raw = (modifier_text or "").strip()
        if not raw:
            return TrackBResult(
                raw_modifier_text="",
                target_color=None,
                target_color_label=None,
                min_price_usd=None,
                max_price_usd=None,
                attributes=[],
                extractor="none",
                extractor_ms=0.0,
            )

        norm = normalize_nfkc(raw)

        # Single O(L + z) Aho-Corasick pass extracting best cir_color & deduplicated cir_attribute
        # Ranking: lowest priority integer wins (20 multi-word shade > 40 shade > 80 base),
        # then earliest span in shopper text (so primary color in "matte black brushed metal"
        # wins over trailing finish), then longest match on identical start.
        best_color_key: tuple[int, int, int] | None = None
        target_color: str | None = None
        attrs: list[str] = []
        seen_attrs: set[str] = set()

        for m in snap.cir_automaton.iter_matches(norm):
            term = m.payload
            if not matches_mode(norm, m.start, m.end, m.pattern, term.match_mode):
                continue
            if term.namespace == "cir_color":
                rank_key = (term.priority, m.start, -len(m.pattern))
                if best_color_key is None or rank_key < best_color_key:
                    best_color_key = rank_key
                    target_color = term.canonical_value
            elif term.namespace == "cir_attribute":
                val = term.canonical_value
                if val not in seen_attrs:
                    seen_attrs.add(val)
                    attrs.append(val)

        min_price_usd, max_price_usd = parse_usd_budget(raw)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        extractor = (
            "rule_dict"
            if (target_color or max_price_usd is not None or min_price_usd is not None or attrs)
            else "none"
        )
        return TrackBResult(
            raw_modifier_text=raw,
            target_color=target_color,
            target_color_label=snap.color_labels.get(target_color) if target_color else None,
            min_price_usd=min_price_usd,
            max_price_usd=max_price_usd,
            attributes=attrs,
            extractor=extractor,
            extractor_ms=elapsed_ms,
        )

    # ------------------------------------------------------------------
    # Optional Edge Rescue ONLY (Flash-Lite; zero normal-path LLM overhead)
    # ------------------------------------------------------------------
    def _get_genai_client(self) -> genai.Client:
        if self._genai_client is None:
            if self._settings is None:
                raise RuntimeError("Settings required to invoke Flash-Lite edge rescue.")
            creds, _ = google.auth.default()
            if self._settings.gcp_project_id and hasattr(creds, "with_quota_project"):
                creds = creds.with_quota_project(self._settings.gcp_project_id)
            self._genai_client = genai.Client(
                vertexai=True,
                project=self._settings.gcp_project_id,
                location=self._settings.flash_lite_location,
                credentials=creds,
            )
        return self._genai_client

    def rewrite_zero_result_query(self, raw_query: str) -> tuple[str, float]:
        """Fix severe spelling typos or colloquial descriptions into clean English catalog keywords."""
        assert self._settings is not None
        client = self._get_genai_client()
        prompt = (
            "You are an English e-commerce search query spelling corrector.\n"
            "Fix spelling typos or translate colloquial descriptions into 2-5 concise English "
            "retail product search keywords (preserving any USD price constraint).\n"
            "Output ONLY the corrected English search query with no explanation or quotes.\n"
            f"Query: {raw_query}"
        )
        t0 = time.perf_counter()
        resp = client.models.generate_content(
            model=self._settings.flash_lite_model_id,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=32),
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        rewritten = (resp.text or "").strip().strip('"').strip("'").splitlines()[0].strip()
        return (rewritten or raw_query), latency_ms

    def parse_cir_modifier_with_fallback(self, modifier_text: str) -> TrackBResult:
        """Run < 1 ms deterministic Track B CIR parser; invoke Flash-Lite ONLY if unparsed."""
        snap = self._require_snapshot()
        res = self.parse_cir_modifier(modifier_text)
        if res.extractor == "rule_dict" or not modifier_text.strip() or self._settings is None:
            return res

        t0 = time.perf_counter()
        try:
            client = self._get_genai_client()
            valid_colors = ", ".join(sorted(snap.color_labels.keys()))
            color_clause = (
                f"Valid target_color values: {valid_colors}, or null.\n"
                if valid_colors
                else "Set target_color to null.\n"
            )
            prompt = (
                "Extract structured English e-commerce image-modification constraints as compact JSON.\n"
                f"{color_clause}"
                'Schema: {"target_color": string|null, "min_price_usd": number|null, "max_price_usd": number|null, "attributes": [string]}\n'
                "Return ONLY valid JSON.\n"
                f"Modifier: {modifier_text}"
            )
            resp = client.models.generate_content(
                model=self._settings.flash_lite_model_id,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=128,
                    response_mime_type="application/json",
                ),
            )
            data = json.loads((resp.text or "{}").strip())
            color = data.get("target_color")
            if not isinstance(color, str) or color not in snap.color_labels:
                color = None
            min_p = round(float(data["min_price_usd"]), 2) if data.get("min_price_usd") is not None else None
            max_p = round(float(data["max_price_usd"]), 2) if data.get("max_price_usd") is not None else None
            attrs = [str(a).strip().lower() for a in data.get("attributes", []) if a][:5]
            return TrackBResult(
                raw_modifier_text=modifier_text,
                target_color=color,
                target_color_label=snap.color_labels.get(color) if color else None,
                min_price_usd=min_p,
                max_price_usd=max_p,
                attributes=attrs,
                extractor=self._settings.flash_lite_model_id,
                extractor_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        except Exception as exc:
            logger.warning("Flash-Lite CIR fallback failed cleanly, returning rule result: %s", exc)
            return res
