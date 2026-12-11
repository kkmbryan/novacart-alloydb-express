"""Generate AlloyDB-Express-compatible Apache Iceberg v2 tables on GCS (250k orders + 50k reviews).

100% public-only and parameterized (zero hardcoded GCP project IDs or bucket names).

Produces TWO Apache Iceberg v2 tables aligned 1:1 with the 10,000-SKU catalog (`product_id` FK):
  1. `order_history`    (250,000 rows over trailing 12 months, ~10-15 MB Parquet)
     Location: gs://<bucket>/iceberg-warehouse/order_history
     Schema:
       order_id       BIGINT (int64)
       product_id     BIGINT (int64)
       region         TEXT   (string: US-West, US-East, US-Central, EU-West, APAC)
       order_date     DATE   (date32)
       qty            INT    (int32)
       unit_price_usd DOUBLE (float64)
       returned_flag  BOOL   (bool)
       return_reason  TEXT   (string nullable)

  2. `customer_reviews` (50,000 verified buyer reviews across all 10,000 SKUs; 15-18 rich
     multi-sentence reviews per Hero SKU + 4-6 authentic reviews per ABO SKU)
     Location: gs://<bucket>/iceberg-warehouse/customer_reviews
     Schema:
       review_id         BIGINT (int64)
       product_id        BIGINT (int64)
       rating            INT    (int32)
       verified_purchase BOOL   (bool)
       review_date       DATE   (date32)
       review_title      TEXT   (string)
       review_text       TEXT   (string)

Compatibility Guarantee for AlloyDB Express PG18 Direct Iceberg Access (`USING iceberg`):
  - Writes Iceberg format-version 2 with ZERO positional/equality delete files.
  - All data files and manifest paths inside metadata JSON & Avro manifests use
    canonical absolute `gs://<bucket>/iceberg-warehouse/<table>/...` URIs.
  - Emits BOTH standard catalog metadata (`metadata/00001-*.metadata.json`) AND
    Hadoop/filesystem pointers (`metadata/v1.metadata.json` + `metadata/version-hint.text`)
    so AlloyDB `USING iceberg WITH (uri = 'gs://...')` resolves the committed snapshot cleanly.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import random
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
from google.cloud import storage
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.io import fsspec as pyiceberg_fsspec
from pyiceberg.schema import Schema
from pyiceberg.types import (
    BooleanType,
    DateType,
    DoubleType,
    IntegerType,
    LongType,
    NestedField,
    StringType,
)

from text_utils import (
    GCS_BUCKET_NAME,
    L1_CATEGORIES,
    L2_CATEGORIES,
    PROJECT_ID,
    contains_cjk,
    get_adc_credentials,
)

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
CATALOG_JSON = CACHE_DIR / "catalog_10000.json"
ICEBERG_MANIFEST_JSON = CACHE_DIR / "iceberg_manifest.json"

SEED = 20261211

REGIONS = ["US-West", "US-East", "US-Central", "EU-West", "APAC"]
REGION_WEIGHTS = [0.30, 0.28, 0.20, 0.12, 0.10]

RETURN_REASONS_BY_L1: dict[int, list[tuple[str, float]]] = {
    10: [
        ("Noisier Than Expected", 0.28),
        ("Battery Life Below Spec", 0.26),
        ("Damaged In Transit", 0.22),
        ("Changed Mind", 0.24),
    ],
    20: [
        ("Damaged In Transit", 0.34),
        ("Color Mismatch", 0.26),
        ("Sizing Issue", 0.18),
        ("Changed Mind", 0.22),
    ],
    30: [
        ("Sizing Issue", 0.48),
        ("Color Mismatch", 0.24),
        ("Changed Mind", 0.18),
        ("Damaged In Transit", 0.10),
    ],
    40: [
        ("Damaged In Transit", 0.35),
        ("Noisier Than Expected", 0.25),
        ("Changed Mind", 0.25),
        ("Color Mismatch", 0.15),
    ],
    50: [
        ("Sizing Issue", 0.36),
        ("Changed Mind", 0.34),
        ("Damaged In Transit", 0.20),
        ("Battery Life Below Spec", 0.10),
    ],
    60: [
        ("Sizing Issue", 0.50),
        ("Color Mismatch", 0.26),
        ("Changed Mind", 0.20),
        ("Damaged In Transit", 0.04),
    ],
    70: [
        ("Damaged In Transit", 0.32),
        ("Changed Mind", 0.42),
        ("Color Mismatch", 0.26),
    ],
    80: [
        ("Sizing Issue", 0.32),
        ("Damaged In Transit", 0.26),
        ("Changed Mind", 0.24),
        ("Color Mismatch", 0.18),
    ],
}

# Category-tailored multi-sentence review phrase banks for rich ai.analyze_sentiment() & ai.agg_summarize()
POSITIVE_OPENERS = [
    "Exceeded expectations right out of the box.",
    "After a full month of daily use, this has easily earned a permanent spot in our routine.",
    "Build quality feels noticeably more solid than comparable options at this price.",
    "Arrived quickly with clean packaging and worked flawlessly from day one.",
    "Really impressed by the attention to detail and thoughtful ergonomics here.",
    "Genuinely great value for the money without cutting corners on materials.",
    "Bought this as an upgrade and immediately noticed the difference in everyday use.",
    "Does exactly what is advertised with zero setup friction or surprises.",
]

NEUTRAL_OPENERS = [
    "Solid overall performance with a couple of minor trade-offs worth knowing.",
    "Good everyday option for the price, though not completely without quirks.",
    "Meets expectations for casual use, with a few small design compromises.",
    "Decent quality and dependable so far, even if a couple details could be refined.",
]

NEGATIVE_OPENERS = [
    "Wanted to love this, but a few practical issues held it back for my use case.",
    "Packaging was fine, yet real-world durability and consistency fell short of the spec sheet.",
    "Returned after a week because it did not quite match what I needed.",
]

L1_PROS: dict[int, list[str]] = {
    10: [
        "Whisper-quiet motor acoustics make it comfortable to run in a small apartment or late at night",
        "Battery life holds steady across full sessions and USB-C/dock charging is fast and reliable",
        "Performance is snappy with zero thermal throttling even under sustained daily loads",
        "Controls are intuitive and the filtration/cooling design feels genuinely well-engineered",
    ],
    20: [
        "Assembly took under 15 minutes and the frame feels rock-solid with zero wobble",
        "The finish matches the studio photos accurately and elevates the whole room",
        "Comfort and lumbar/cushion support hold up nicely across long eight-hour workdays",
        "Compact footprint fits tight apartment spaces without feeling cramped or flimsy",
    ],
    30: [
        "Cushioning and arch support feel great straight out of the box with no break-in blisters",
        "Water-resistant exterior shrugged off a rainy commute and kept my laptop completely dry",
        "Spinner wheels glide silently across airport terminals and the zippers feel heavy-duty",
        "Stitching and hardware feel refined and the colorway looks even richer in natural light",
    ],
    40: [
        "Runs surprisingly quiet during morning prep and heats evenly with durable stainless construction",
        "Compact countertop footprint is super safe and practical for small kitchens and dorm spaces",
        "Temperature retention is impressive — keeps coffee hot all morning without a single leak",
        "Cleanup takes seconds thanks to the smooth non-stick and dishwasher-friendly finish",
    ],
    50: [
        "Provides steady joint stability without pinching behind the knee or slipping during stairs",
        "Breathable knit stays comfortable through full-day wear even in warmer weather",
        "Gentle, dependable formula with clean ingredients and easy-to-swallow daily dosing",
        "Noticeably eased post-workout tightness within the first week of regular use",
    ],
    60: [
        "Fabric drapes cleanly, breathes well, and held its shape after multiple cold washes",
        "True-to-size fit with neat seams and versatile styling from office to weekend",
        "Surprisingly lightweight while still delivering reliable warmth and wind protection",
        "Clasp and metallic finish look refined and haven't tarnished with daily wear",
    ],
    70: [
        "Absorbs cleanly in seconds with zero sticky residue and leaves skin calm and hydrated",
        "Subtle, pleasant scent that never feels overpowering on sensitive skin",
        "A little goes a long way so one bottle easily lasts through the season",
        "Noticeably smoother texture and brighter tone after three weeks of consistent use",
    ],
    80: [
        "Packs down light in a daypack yet stood up to gusty weekend trail conditions effortlessly",
        "Waterproof seams and rugged hardware inspire real confidence in unpredictable weather",
        "Grippy non-slip texture holds firm during intense sessions without chemical odor",
        "Setup is quick enough for one person and everything fits neatly back into the carry bag",
    ],
}

L1_CONS: dict[int, list[str]] = {
    10: [
        "the power cord or dock takes a bit of extra counter space",
        "max turbo mode drains the battery noticeably faster than eco mode",
        "the quick-start guide is sparse though the controls are easy to figure out",
        "fan hum picks up slightly on the highest setting",
    ],
    20: [
        "color tone looks a shade warmer under indoor LED lighting than in daylight",
        "shipping box was fairly heavy to carry upstairs solo",
        "instructions could use larger diagrams for the final bolts",
        "cushion firmness takes a few days to soften to peak comfort",
    ],
    30: [
        "sizing runs about a half-size snug if you wear thick socks",
        "external water bottle pocket is a tight fit for oversized 32oz flasks",
        "glossy trim shows minor scuff marks after checked-bag handling",
        "break-in took two short walks before the heel softened up",
    ],
    40: [
        "initial warm-up takes an extra 30 seconds compared to higher-wattage commercial units",
        "capacity is best suited for one to two people rather than a large dinner party",
        "lid seal needs to be aligned squarely before tightening",
        "exterior stays slightly warm to the touch right after a long cycle",
    ],
    50: [
        "snug compression takes a couple tries to pull on smoothly at first",
        "packaging seal was stubborn to open on delivery",
        "results take a consistent couple of weeks rather than overnight",
        "sizing chart sits right on the boundary if you are between M and L",
    ],
    60: [
        "sleeves run slightly long for shorter frames",
        "color appeared slightly darker than expected on my laptop screen",
        "arrived slightly wrinkled from folded shipping but steamed out easily",
        "pockets could be half an inch deeper for larger phones",
    ],
    70: [
        "pump dispenser takes several primes on the very first use",
        "bottle feels a bit compact for the price if used twice daily",
        "travel cap clicks loosely if tossed unprotected in a gym bag",
        "richer texture works best at night rather than under heavy sunscreen",
    ],
    80: [
        "carry sack is a snug squeeze once you roll it back up",
        "weight is a few ounces heavier than ultralight carbon-tier alternatives",
        "zipper pulls are small when wearing thick winter gloves",
        "stakes included are basic aluminum so rocky ground benefits from an upgrade",
    ],
}

HERO_SPECIFIC_SNIPPETS: dict[int, list[str]] = {
    9843211: [
        "The green laser dust beam on the Dyson V15 Detect exposes fine pet hair on hardwood I completely missed before, and the Submarine wet roller leaves zero streaks.",
        "240AW suction lifts deeply embedded rug debris on Auto mode while the LCD particle graph proves when a pass is truly clean.",
    ],
    9850801: [
        "The ASUS ROG Astral RTX 5080 holds steady 4K ultra frame rates with DLSS 4 while the quad-fan cooler stays remarkably quiet under 64C.",
        "Huge metal shroud requires a mid-to-full tower case, yet the GDDR7 bandwidth tears through both modern games and local AI models effortlessly.",
    ],
    9820101: [
        "At 34dB this Panasonic 6L dehumidifier is quiet enough to run beside my bed all night in a damp studio apartment, and my power bill barely budged.",
        "Compact footprint fits right beside a closet and pulls humidity from 78% down to a crisp 52% within two hours.",
    ],
    9810901: [
        "Sony WF-1000XM5 active noise cancellation silenced airplane engine drone on a 12-hour transpacific flight, and LDAC clarity is stellar.",
        "Compact charging case slips cleanly into jeans pockets and multipoint switching between laptop and phone works reliably.",
    ],
    9810904: [
        "Apple AirPods Pro 2 Adaptive Audio seamlessly transitions from loud airport terminals to gate announcements while staying well under $200 on sale.",
    ],
    9820502: [
        "The crimson red Nike Pegasus 41 colorway pops in person and the dual Air Zoom cushioning keeps 10K road runs bouncy and forgiving on knees.",
    ],
    9880101: [
        "Bought the 3M Futuro dual-stabilizer brace for my 72-year-old father — he puts it on effortlessly and walks upstairs with far less knee ache.",
    ],
    9880103: [
        "Bauerfeind GenuTrain German knit never bunches behind the knee and the viscoelastic patella pad provides remarkable everyday walking confidence.",
    ],
}


def build_order_history_table(catalog: list[dict[str, Any]], total_orders: int = 250_000) -> pa.Table:
    """Generate 250,000 realistic USD orders across the last 12 months aligned to the 10,000 SKUs."""
    rng = np.random.default_rng(SEED)
    today = dt.date.today()

    n_skus = len(catalog)
    pids = np.array([int(s["product_id"]) for s in catalog], dtype=np.int64)
    l1s = np.array([int(s["l1_category_id"]) for s in catalog], dtype=np.int16)
    prices = np.array([float(s["price_usd"]) for s in catalog], dtype=np.float64)
    is_hero = np.array([bool(s["is_hero"]) for s in catalog], dtype=bool)
    sales30 = np.array([max(1, int(s["sales_30d"])) for s in catalog], dtype=np.float64)
    stock_qty = np.array([int(s["stock_qty"]) for s in catalog], dtype=np.int32)
    flash_flags = np.array([bool(s["flash_sale_flag"]) for s in catalog], dtype=bool)

    # Guarantee every SKU gets at least 8 orders (~80k baseline), and distribute remaining 170k
    # with strong hero depth (~55k on 200 heroes) + velocity-weighted power law + trending cohort!
    base_per_sku = np.full(n_skus, 8, dtype=np.int64)
    remaining = total_orders - int(base_per_sku.sum())

    weights = np.log1p(sales30) ** 1.35
    weights[is_hero] *= 11.0  # Give every Hero SKU 150-600 annual orders for smooth forecasting & charts
    # Boost coffee/espresso/chair/headphone/low-stock SKUs so UC-07/09/10 have compelling trending velocity
    for idx, sku in enumerate(catalog):
        tl = sku["title"].lower()
        if any(k in tl for k in ("espresso", "coffee maker", "office chair", "dehumidifier", "headphone", "air fryer", "dyson", "rtx 5080")):
            weights[idx] *= 2.8
        if stock_qty[idx] <= 20 or flash_flags[idx]:
            weights[idx] *= 1.6

    weights /= weights.sum()
    extra = rng.multinomial(remaining, weights)
    counts_per_sku = base_per_sku + extra
    assert int(counts_per_sku.sum()) == total_orders

    # Expand per-SKU indices to 250,000 order rows
    sku_indices = np.repeat(np.arange(n_skus, dtype=np.int32), counts_per_sku)
    rng.shuffle(sku_indices)

    order_ids = np.arange(1_000_001, 1_000_001 + total_orders, dtype=np.int64)
    order_pids = pids[sku_indices]
    order_l1s = l1s[sku_indices]

    # Regions
    regions = rng.choice(REGIONS, size=total_orders, p=REGION_WEIGHTS)

    # Order dates over trailing 365 days with realistic seasonality + recent 30-day trend surge
    # Day offset 0 = 364 days ago, 364 = today
    day_grid = np.arange(365, dtype=np.float64)
    # Smooth seasonal wave + recent 30-day promotional acceleration
    day_weights = 1.0 + 0.22 * np.sin((2.0 * math.pi * day_grid) / 365.0 - 0.8) + 0.30 * np.exp(-((364.0 - day_grid) / 38.0))
    day_weights /= day_weights.sum()
    day_offsets = rng.choice(365, size=total_orders, p=day_weights)

    # For trending low-stock / flash-sale / hero SKUs, slightly bias a slice toward recent 30 days
    recent_boost_mask = (is_hero[sku_indices] | flash_flags[sku_indices] | (stock_qty[sku_indices] <= 20)) & (rng.random(total_orders) < 0.22)
    day_offsets[recent_boost_mask] = rng.integers(335, 365, size=int(recent_boost_mask.sum()))

    start_date = today - dt.timedelta(days=364)
    # Convert day_offsets to Arrow date32 (days since 1970-01-01)
    epoch = dt.date(1970, 1, 1)
    start_epoch_days = (start_date - epoch).days
    order_date_int32 = (start_epoch_days + day_offsets).astype(np.int32)

    # Quantities (1..4, slightly higher on affordable essentials)
    base_prices = prices[sku_indices]
    qty = np.ones(total_orders, dtype=np.int32)
    cheap_mask = base_prices < 45.0
    mid_mask = (base_prices >= 45.0) & (base_prices < 160.0)
    qty[cheap_mask] = rng.choice([1, 2, 3, 4], size=int(cheap_mask.sum()), p=[0.52, 0.28, 0.13, 0.07])
    qty[mid_mask] = rng.choice([1, 2, 3], size=int(mid_mask.sum()), p=[0.78, 0.17, 0.05])
    qty[~cheap_mask & ~mid_mask] = rng.choice([1, 2], size=int((~cheap_mask & ~mid_mask).sum()), p=[0.93, 0.07])

    # Unit price with realistic +-5% historical promo fluctuation
    promo_mult = rng.uniform(0.92, 1.04, size=total_orders)
    unit_price_usd = np.round(base_prices * promo_mult, 2)

    # Realistic SKU-specific return rates (2% to 18% depending on L1 & SKU cohort)
    sku_return_prob = np.empty(n_skus, dtype=np.float64)
    l1_base_ret = {10: 0.042, 20: 0.048, 30: 0.095, 40: 0.036, 50: 0.035, 60: 0.105, 70: 0.032, 80: 0.052}
    for i in range(n_skus):
        base_r = l1_base_ret[int(l1s[i])]
        # Keep top kitchen/home/audio heroes crisp (<4.5%) for UC-07/UC-10, while some footwear/apparel hit 12-17%
        jitter = rng.uniform(0.65, 1.55)
        if is_hero[i] and int(l1s[i]) in (10, 40, 20):
            jitter = rng.uniform(0.55, 0.95)
        sku_return_prob[i] = float(np.clip(base_r * jitter, 0.02, 0.18))

    returned_flag = rng.random(total_orders) < sku_return_prob[sku_indices]

    # Assign category-realistic return_reason where returned_flag is True, else ''
    return_reason = np.full(total_orders, "", dtype=object)
    for l1_id, reason_probs in RETURN_REASONS_BY_L1.items():
        mask = returned_flag & (order_l1s == l1_id)
        cnt = int(mask.sum())
        if cnt > 0:
            r_names = [x[0] for x in reason_probs]
            r_weights = [x[1] for x in reason_probs]
            return_reason[mask] = rng.choice(r_names, size=cnt, p=r_weights)

    # Note: AlloyDB PG18 Direct Iceberg Access strictly enforces nullability parity
    # between Postgres CREATE TABLE ... USING iceberg (nullable by default) and Iceberg
    # metadata fields; setting nullable=True / required=False ensures universal compatibility.
    arrow_schema = pa.schema(
        [
            pa.field("order_id", pa.int64(), nullable=True),
            pa.field("product_id", pa.int64(), nullable=True),
            pa.field("region", pa.string(), nullable=True),
            pa.field("order_date", pa.date32(), nullable=True),
            pa.field("qty", pa.int32(), nullable=True),
            pa.field("unit_price_usd", pa.float64(), nullable=True),
            pa.field("returned_flag", pa.bool_(), nullable=True),
            pa.field("return_reason", pa.string(), nullable=True),
        ]
    )
    table = pa.table(
        {
            "order_id": pa.array(order_ids, type=pa.int64()),
            "product_id": pa.array(order_pids, type=pa.int64()),
            "region": pa.array(regions.tolist(), type=pa.string()),
            "order_date": pa.array(order_date_int32, type=pa.date32()),
            "qty": pa.array(qty, type=pa.int32()),
            "unit_price_usd": pa.array(unit_price_usd, type=pa.float64()),
            "returned_flag": pa.array(returned_flag, type=pa.bool_()),
            "return_reason": pa.array(return_reason.tolist(), type=pa.string()),
        },
        schema=arrow_schema,
    )
    return table


def build_customer_reviews_table(catalog: list[dict[str, Any]], total_reviews: int = 50_000) -> pa.Table:
    """Generate 50,000 nuanced English buyer reviews across all 10,000 SKUs (15-18 per Hero, 4-6 per ABO)."""
    rng = random.Random(SEED + 2026)
    today = dt.date.today()
    epoch = dt.date(1970, 1, 1)

    heroes = [s for s in catalog if s["is_hero"]]
    abos = [s for s in catalog if not s["is_hero"]]
    assert len(heroes) == 200 and len(abos) == 9800

    # Allocate 17 reviews per Hero SKU = 3,400 reviews (each hero gets 15-19 via slight shuffle)
    hero_counts = [17] * len(heroes)  # sum = 3,400
    remaining = total_reviews - sum(hero_counts)  # 46,600 across 9,800 ABO SKUs (~4.75 avg -> 4, 5, or 6!)
    base_abo = remaining // len(abos)  # 4
    extra_abo = remaining - (base_abo * len(abos))  # 7,400 get +1 (so 7,400 get 5, 2,400 get 4; let's vary 4..6!)
    abo_counts = [base_abo] * len(abos)
    # Give extra_abo cleanly across ABO SKUs (boosting demo-priority coffee/chair/headphone/lamp items to 6)
    demo_indices = [
        i for i, s in enumerate(abos)
        if any(k in s["title"].lower() for k in ("espresso", "coffee", "office chair", "ergonomic", "headphone", "kettle", "blender", "desk lamp", "backpack"))
    ]
    for i in demo_indices:
        if extra_abo >= 2 and abo_counts[i] == 4:
            abo_counts[i] += 2
            extra_abo -= 2
    idx_order = list(range(len(abos)))
    rng.shuffle(idx_order)
    for i in idx_order:
        if extra_abo <= 0:
            break
        if abo_counts[i] < 6:
            abo_counts[i] += 1
            extra_abo -= 1
    assert sum(hero_counts) + sum(abo_counts) == total_reviews

    review_ids: list[int] = []
    product_ids: list[int] = []
    ratings: list[int] = []
    verified: list[bool] = []
    review_dates: list[int] = []
    titles: list[str] = []
    texts: list[str] = []

    next_rid = 2_000_001

    def _emit_reviews(sku: dict[str, Any], count: int) -> None:
        nonlocal next_rid
        pid = int(sku["product_id"])
        l1 = int(sku["l1_category_id"])
        l2_name = L2_CATEGORIES[int(sku["l2_category_id"])]["name"]
        brand = str(sku["brand_name"])
        title = str(sku["title"])
        short_title = title if len(title) <= 58 else title[:55].rsplit(" ", 1)[0]
        color = sku.get("color_group")
        price_str = f"${float(sku['price_usd']):.2f}"
        avg_r = float(sku["rating_avg"])
        highlights = sku.get("highlights") or []
        pros_pool = L1_PROS[l1]
        cons_pool = L1_CONS[l1]
        hero_snips = HERO_SPECIFIC_SNIPPETS.get(pid, [])

        for j in range(count):
            # Sample integer rating 1..5 centered around SKU's rating_avg
            draw = rng.gauss(avg_r, 0.72)
            r_val = max(1, min(5, int(round(draw))))
            # Ensure Hero SKUs have a realistic mix (mostly 4-5*, occasional 3* constructive, rare 2*)
            if sku["is_hero"] and j == count - 1:
                r_val = 3
            elif sku["is_hero"] and j == count - 2 and avg_r < 4.9:
                r_val = 4

            is_ver = rng.random() < (0.94 if sku["is_hero"] else 0.89)
            days_ago = rng.randint(1, 360)
            r_date = (today - dt.timedelta(days=days_ago) - epoch).days

            pro = pros_pool[(pid + j) % len(pros_pool)]
            pro2 = pros_pool[(pid + j + 1) % len(pros_pool)]
            con = cons_pool[(pid + j) % len(cons_pool)]
            hl_bit = f" Standout feature for me is {highlights[j % len(highlights)].lower()}." if highlights else ""
            color_bit = f" The {color} finish looks clean in person." if color and j % 3 == 0 else ""

            if r_val == 5:
                r_title = rng.choice([
                    f"Fantastic {brand} quality — worth every penny",
                    f"Love this {short_title[:36]}",
                    f"Best {l2_name.split('&')[0].strip().lower()} purchase this year",
                    f"Quiet, durable, and reliable at {price_str}",
                    f"Five stars — performs better than expected",
                ])
                if hero_snips and j < len(hero_snips):
                    body = f"{hero_snips[j]} {pro}.{hl_bit} Only tiny nitpick is {con}, yet I would happily buy from {brand} again."
                else:
                    body = f"{rng.choice(POSITIVE_OPENERS)} {pro}.{color_bit}{hl_bit} {pro2}, making {short_title} an easy recommendation at {price_str}."
            elif r_val == 4:
                r_title = rng.choice([
                    f"Very solid {brand} pick with one minor quirk",
                    f"Great daily value at {price_str}",
                    f"Dependable build and strong overall performance",
                    f"Happy with {short_title[:34]} overall",
                ])
                body = f"{rng.choice(POSITIVE_OPENERS)} {pro}.{hl_bit} My only small gripe is that {con}, but overall {brand} nailed the essentials for {price_str}."
            elif r_val == 3:
                r_title = rng.choice([
                    f"Good basics, though {con[:34]}",
                    f"Mixed feelings on {short_title[:32]}",
                    f"Fair for {price_str} with a few trade-offs",
                ])
                body = f"{rng.choice(NEUTRAL_OPENERS)} On the plus side, {pro.lower()}.{color_bit} However, {con}, so weigh that carefully if you need heavy-duty performance."
            else:
                r_title = rng.choice([
                    f"Not quite right for my setup — {con[:30]}",
                    f"Fell short of expectations for {price_str}",
                    f"Returned after a week of testing",
                ])
                body = f"{rng.choice(NEGATIVE_OPENERS)} While {pro.lower()}, in my household {con}. Customer return was smooth, though I expected tighter quality control from {brand}."

            review_ids.append(next_rid)
            product_ids.append(pid)
            ratings.append(r_val)
            verified.append(is_ver)
            review_dates.append(r_date)
            titles.append(r_title)
            texts.append(body)
            next_rid += 1

    for sku, cnt in zip(heroes, hero_counts):
        _emit_reviews(sku, cnt)
    for sku, cnt in zip(abos, abo_counts):
        _emit_reviews(sku, cnt)

    assert len(review_ids) == total_reviews
    # Quick CJK check on sample + all hero reviews
    for t in titles[:4000] + texts[:4000]:
        assert not contains_cjk(t), f"Unexpected CJK in review: {t[:60]}"

    arrow_schema = pa.schema(
        [
            pa.field("review_id", pa.int64(), nullable=True),
            pa.field("product_id", pa.int64(), nullable=True),
            pa.field("rating", pa.int32(), nullable=True),
            pa.field("verified_purchase", pa.bool_(), nullable=True),
            pa.field("review_date", pa.date32(), nullable=True),
            pa.field("review_title", pa.string(), nullable=True),
            pa.field("review_text", pa.string(), nullable=True),
        ]
    )
    return pa.table(
        {
            "review_id": pa.array(review_ids, type=pa.int64()),
            "product_id": pa.array(product_ids, type=pa.int64()),
            "rating": pa.array(ratings, type=pa.int32()),
            "verified_purchase": pa.array(verified, type=pa.bool_()),
            "review_date": pa.array(review_dates, type=pa.date32()),
            "review_title": pa.array(titles, type=pa.string()),
            "review_text": pa.array(texts, type=pa.string()),
        },
        schema=arrow_schema,
    )


def _clear_gcs_prefix(gcs_client: storage.Client, bucket_name: str, prefix: str) -> int:
    bucket = gcs_client.bucket(bucket_name)
    blobs = list(gcs_client.list_blobs(bucket_name, prefix=prefix))
    if blobs:
        bucket.delete_blobs(blobs)
    return len(blobs)


def _write_iceberg_v2_table_to_gcs(
    project_id: str,
    bucket_name: str,
    warehouse_prefix: str,
    table_name: str,
    iceberg_schema: Schema,
    arrow_table: pa.Table,
    gcs_client: storage.Client,
) -> dict[str, Any]:
    """Write a clean, AlloyDB-compatible Apache Iceberg v2 table directly to GCS."""
    warehouse_uri = f"gs://{bucket_name}/{warehouse_prefix}"
    table_location = f"{warehouse_uri}/{table_name}"
    table_prefix = f"{warehouse_prefix}/{table_name}/"

    # Clean prior objects under this table prefix so version numbering is strictly v1 & zero stale files
    deleted = _clear_gcs_prefix(gcs_client, bucket_name, table_prefix)
    if deleted:
        print(f"  Cleared {deleted} previous objects under gs://{bucket_name}/{table_prefix}")

    # Ensure gcsfs uses explicit GCP_ACCESS_TOKEN if set (without mutating global ADC), else ADC
    os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
    os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] = project_id

    explicit_token = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    orig_gs_factory = pyiceberg_fsspec.SCHEME_TO_FS.get("gs")
    if explicit_token:
        import google.oauth2.credentials
        from gcsfs import GCSFileSystem

        token_creds = google.oauth2.credentials.Credentials(token=explicit_token)
        pyiceberg_fsspec.SCHEME_TO_FS["gs"] = lambda props: GCSFileSystem(
            project=props.get("gcs.project-id", project_id),
            token=token_creds,
            access="full_control",
        )

    try:
        with tempfile.TemporaryDirectory(prefix=f"iceberg_{table_name}_") as tmpdir:
            sqlite_path = Path(tmpdir) / "catalog.db"
            catalog = SqlCatalog(
                "novacart",
                **{
                    "uri": f"sqlite:///{sqlite_path}",
                    "warehouse": warehouse_uri,
                    "py-io-impl": "pyiceberg.io.fsspec.FsspecFileIO",
                    "gcs.project-id": project_id,
                    "gcs.token": "google_default",
                },
            )
            catalog.create_namespace_if_not_exists("novacart")
            tbl = catalog.create_table(
                identifier=f"novacart.{table_name}",
                schema=iceberg_schema,
                location=table_location,
                properties={
                    "format-version": "2",
                    "write.format.default": "parquet",
                    "write.parquet.compression-codec": "snappy",
                },
            )
            tbl.append(arrow_table)
            tbl.refresh()
            meta_loc = tbl.metadata_location
            snapshot_id = tbl.metadata.current_snapshot_id
            format_version = tbl.metadata.format_version
    finally:
        if explicit_token and orig_gs_factory is not None:
            pyiceberg_fsspec.SCHEME_TO_FS["gs"] = orig_gs_factory

    # Emit Hadoop-compatible `metadata/v1.metadata.json` + `metadata/version-hint.text`
    # alongside PyIceberg's committed `00001-*.metadata.json`, and remove empty pre-append 00000-*.metadata.json
    bucket = gcs_client.bucket(bucket_name)
    meta_blob_name = meta_loc.replace(f"gs://{bucket_name}/", "", 1)
    committed_meta_bytes = bucket.blob(meta_blob_name).download_as_bytes()
    committed_meta = json.loads(committed_meta_bytes.decode("utf-8"))

    # Verify absolute gs:// paths inside committed metadata & manifest list
    assert committed_meta.get("format-version") == 2, f"Expected format-version 2, got {committed_meta.get('format-version')}"
    assert committed_meta.get("location") == table_location, f"Unexpected table location: {committed_meta.get('location')}"
    snapshots = committed_meta.get("snapshots") or []
    assert len(snapshots) == 1, f"Expected 1 committed snapshot, got {len(snapshots)}"
    manifest_list_uri = snapshots[0]["manifest-list"]
    assert manifest_list_uri.startswith(f"{table_location}/metadata/"), (
        f"Manifest list URI must be absolute gs:// path under {table_location}/metadata/, got {manifest_list_uri}"
    )

    # Remove empty 00000-*.metadata.json so any directory-scanning reader sees only the populated snapshot
    for b in list(gcs_client.list_blobs(bucket_name, prefix=f"{table_prefix}metadata/00000-")):
        b.delete()

    # Write canonical v1.metadata.json + version-hint.text
    v1_blob = bucket.blob(f"{table_prefix}metadata/v1.metadata.json")
    v1_blob.upload_from_string(committed_meta_bytes, content_type="application/json")

    hint_blob = bucket.blob(f"{table_prefix}metadata/version-hint.text")
    hint_blob.upload_from_string("1\n", content_type="text/plain")

    # Audit final GCS objects
    all_blobs = list(gcs_client.list_blobs(bucket_name, prefix=table_prefix))
    parquet_blobs = [b for b in all_blobs if b.name.endswith(".parquet")]
    avro_blobs = [b for b in all_blobs if b.name.endswith(".avro")]
    meta_blobs = [b for b in all_blobs if "/metadata/" in b.name]
    total_parquet_bytes = sum(b.size or 0 for b in parquet_blobs)

    assert len(parquet_blobs) >= 1, f"No Parquet data files written for {table_name}!"
    assert len(avro_blobs) >= 2, f"Expected manifest list + manifest Avro files for {table_name}, got {len(avro_blobs)}"

    summary = {
        "table_name": table_name,
        "gcs_uri": table_location,
        "format_version": format_version,
        "snapshot_id": snapshot_id,
        "row_count": arrow_table.num_rows,
        "parquet_files": len(parquet_blobs),
        "parquet_total_mb": round(total_parquet_bytes / (1024 * 1024), 2),
        "metadata_files": sorted(b.name.replace(table_prefix, "") for b in meta_blobs),
        "data_files": sorted(b.name.replace(table_prefix, "") for b in parquet_blobs),
    }
    print(
        f"  Iceberg v2 '{table_name}' READY -> {table_location} | "
        f"{arrow_table.num_rows:,} rows | {len(parquet_blobs)} Parquet ({summary['parquet_total_mb']} MB) | "
        f"snapshot={snapshot_id}"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate AlloyDB-compatible Apache Iceberg v2 tables on GCS (order_history + customer_reviews)."
    )
    parser.add_argument("--project-id", default=PROJECT_ID, help="GCP project ID (env: GCP_PROJECT_ID).")
    parser.add_argument("--bucket-name", default=GCS_BUCKET_NAME, help="GCS bucket name (env: GCS_BUCKET_NAME).")
    parser.add_argument(
        "--warehouse-prefix",
        default="iceberg-warehouse",
        help="GCS object prefix for the Iceberg warehouse (default: iceberg-warehouse).",
    )
    parser.add_argument("--orders-count", type=int, default=250_000, help="Number of synthetic orders (default: 250,000).")
    parser.add_argument("--reviews-count", type=int, default=50_000, help="Number of synthetic reviews (default: 50,000).")
    args = parser.parse_args()

    if not args.project_id:
        raise SystemExit("GCP_PROJECT_ID or --project-id is required.")
    bucket_name = args.bucket_name or f"{args.project_id}-novacart-express-assets"

    if not CATALOG_JSON.exists():
        raise FileNotFoundError("Run curate_catalog_10k.py first to produce catalog_10000.json.")
    catalog = json.loads(CATALOG_JSON.read_text(encoding="utf-8"))
    assert len(catalog) == 10000, f"Expected 10,000 SKUs, got {len(catalog)}"

    creds = get_adc_credentials(args.project_id)
    gcs_client = storage.Client(project=args.project_id, credentials=creds)
    if not gcs_client.bucket(bucket_name).exists():
        raise RuntimeError(f"GCS bucket gs://{bucket_name} does not exist!")

    print(f"=== [1/4] Generating {args.orders_count:,} Historical Orders (12 Months, USD) ===")
    orders_arrow = build_order_history_table(catalog, total_orders=args.orders_count)
    ret_rate = float(np.mean(orders_arrow["returned_flag"].to_numpy())) * 100.0
    print(f"  Generated {orders_arrow.num_rows:,} order rows (overall return rate: {ret_rate:.2f}%).")

    print(f"\n=== [2/4] Generating {args.reviews_count:,} Authentic Multi-Sentence Customer Reviews ===")
    reviews_arrow = build_customer_reviews_table(catalog, total_reviews=args.reviews_count)
    avg_rev_rating = float(np.mean(reviews_arrow["rating"].to_numpy()))
    print(f"  Generated {reviews_arrow.num_rows:,} review rows (mean rating: {avg_rev_rating:.2f}*).")

    orders_schema = Schema(
        NestedField(1, "order_id", LongType(), required=False),
        NestedField(2, "product_id", LongType(), required=False),
        NestedField(3, "region", StringType(), required=False),
        NestedField(4, "order_date", DateType(), required=False),
        NestedField(5, "qty", IntegerType(), required=False),
        NestedField(6, "unit_price_usd", DoubleType(), required=False),
        NestedField(7, "returned_flag", BooleanType(), required=False),
        NestedField(8, "return_reason", StringType(), required=False),
    )

    reviews_schema = Schema(
        NestedField(1, "review_id", LongType(), required=False),
        NestedField(2, "product_id", LongType(), required=False),
        NestedField(3, "rating", IntegerType(), required=False),
        NestedField(4, "verified_purchase", BooleanType(), required=False),
        NestedField(5, "review_date", DateType(), required=False),
        NestedField(6, "review_title", StringType(), required=False),
        NestedField(7, "review_text", StringType(), required=False),
    )

    print(f"\n=== [3/4] Writing Iceberg v2 'order_history' -> gs://{bucket_name}/{args.warehouse_prefix}/order_history ===")
    orders_summary = _write_iceberg_v2_table_to_gcs(
        project_id=args.project_id,
        bucket_name=bucket_name,
        warehouse_prefix=args.warehouse_prefix,
        table_name="order_history",
        iceberg_schema=orders_schema,
        arrow_table=orders_arrow,
        gcs_client=gcs_client,
    )

    print(f"\n=== [4/4] Writing Iceberg v2 'customer_reviews' -> gs://{bucket_name}/{args.warehouse_prefix}/customer_reviews ===")
    reviews_summary = _write_iceberg_v2_table_to_gcs(
        project_id=args.project_id,
        bucket_name=bucket_name,
        warehouse_prefix=args.warehouse_prefix,
        table_name="customer_reviews",
        iceberg_schema=reviews_schema,
        arrow_table=reviews_arrow,
        gcs_client=gcs_client,
    )

    manifest = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "warehouse_uri": f"gs://{bucket_name}/{args.warehouse_prefix}",
        "tables": {
            "order_history": orders_summary,
            "customer_reviews": reviews_summary,
        },
    }
    ICEBERG_MANIFEST_JSON.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("\n=== Apache Iceberg v2 Lakehouse Generation COMPLETE ===")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
