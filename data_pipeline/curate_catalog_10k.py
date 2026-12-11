"""Curate 10,000 English USD ($) SKUs (200 Hero + 9,800 Stratified ABO) & 512x512 Studio JPEGs.

100% public-only and parameterized (zero hardcoded GCP projects, buckets, or local user paths).
Zero LLM translation cost; zero image generation cost.

Outputs:
  - data_pipeline/cache/catalog_10000.json      (exact 10,000 pure-English USD SKUs)
  - data_pipeline/cache/brand_dictionary.json   (normalized English brand registry & aliases)
  - data_pipeline/cache/images/{product_id}.jpg (10,000 standardized 512x512 RGB JPEGs)
  - data_pipeline/cache/query_photos/*.jpg      (6 messy-background CIR/visual query photos)

Optional GCS sync (`--upload-gcs`):
  - gs://<bucket>/catalog-images/{product_id}.jpg
  - gs://<bucket>/demo-query-photos/{filename}
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import colorsys
import csv
import gzip
import json
import math
import os
import random
import re
import shutil
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
from google.cloud import storage
from PIL import Image
from tqdm import tqdm

from text_utils import (
    CANONICAL_COLORS,
    GCS_BUCKET_NAME,
    L1_CATEGORIES,
    L2_CATEGORIES,
    PROJECT_ID,
    build_multimodal_embed_text,
    build_search_text_nfkc,
    contains_cjk,
    format_specs_short,
    get_adc_credentials,
    normalize_color,
    normalize_nfkc,
    sha256_hex,
    standardize_to_512_jpeg,
    strip_non_english_noise,
)

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
DEFAULT_ABO_DIR = CACHE_DIR / "abo"
IMG_CACHE_DIR = CACHE_DIR / "images"
QUERY_PHOTO_DIR = CACHE_DIR / "query_photos"
OUT_ABO_JSON = CACHE_DIR / "abo_selected_9800.json"
OUT_HERO_JSON = CACHE_DIR / "hero_catalog_200_en.json"
OUT_CATALOG_JSON = CACHE_DIR / "catalog_10000.json"
OUT_BRANDS_JSON = CACHE_DIR / "brand_dictionary.json"

ABO_BASE_URL = "https://amazon-berkeley-objects.s3.amazonaws.com"
LISTINGS_TAR_URL = f"{ABO_BASE_URL}/archives/abo-listings.tar"
IMAGES_CSV_URL = f"{ABO_BASE_URL}/images/metadata/images.csv.gz"

SEED = 20261211

# Remap legacy hero L1/L2 category IDs into the NovaCart 8-category English taxonomy:
#   10 -> 10 (Electronics & Appliances)
#   40 -> 20 (Home & Living)
#   20 -> 30 (Footwear & Bags)
#   70 -> 40 (Kitchen & Dining)
#   80 -> 50 (Health & Personal Care)
#   60 -> 60 (Apparel & Accessories)
#   30 -> 70 (Beauty & Grooming)
#   50 -> 80 (Sports & Outdoors)
LEGACY_L1_REMAP: dict[int, int] = {
    10: 10,
    40: 20,
    20: 30,
    70: 40,
    80: 50,
    60: 60,
    30: 70,
    50: 80,
}

# Canonical English brand overrides by product_id for legacy non-English hero entries
HERO_BRAND_BY_PID: dict[int, str] = {
    9820703: "Eminent",
    9820708: "Eminent",
    9840991: "Mayflower",
    9840101: "Kleenex",
    9840102: "Delight",
    9840103: "Orange House",
    9840104: "Snuggle",
    9840116: "Farcent",
    9840118: "Imabari",
    9870401: "Zojirushi",
    9870402: "Thermos",
    9870403: "Tiger",
    9870405: "WOKY",
    9870506: "Tatung",
    9870507: "Mino Ware",
    9870510: "Corelle",
    9840706: "Daiken Health",
    9880201: "Daiken Health",
    9880202: "Centrum",
    9880203: "Niangjia Wellness",
    9880205: "Huei Yeh",
    9880207: "Quaker",
}

# Exact curated USD prices (price_usd, original_price_usd) for flagship Hero SKUs
HERO_USD_OVERRIDES: dict[int, tuple[float, float]] = {
    # Cordless Vacuums
    9843211: (749.00, 849.00),  # Dyson V15 Detect Submarine
    9843212: (599.00, 699.00),  # Dyson V12 Detect Slim
    9843213: (399.00, 469.00),  # Dyson V8 Focus Mattress
    9843214: (549.00, 649.00),  # LG CordZero A9K+
    9843215: (449.00, 549.00),  # Electrolux Well Q9
    9843216: (219.00, 269.00),  # Xiaomi G20 Max
    # GPUs & Gaming Hardware
    9850801: (1299.00, 1399.00),  # ASUS ROG Astral GeForce RTX 5080
    9850701: (699.00, 749.00),    # MSI Gaming Trio RTX 5070
    9850802: (1099.00, 1199.00),  # GIGABYTE AORUS Master RTX 4080 Super
    9850803: (899.00, 969.00),    # ASUS TUF RTX 5070 Ti
    9899001: (399.00, 449.00),    # Nintendo Switch 2 OLED
    # Quiet Compact Dehumidifiers ($169 - $299)
    9820101: (219.00, 259.00),  # Panasonic 6L 34dB
    9820102: (259.00, 299.00),  # HITACHI 8L
    9820103: (299.00, 349.00),  # LG PuriCare 10L
    9820104: (169.00, 199.00),  # Whirlpool 6L
    9820105: (289.00, 339.00),  # Mitsubishi 9L
    9820106: (199.00, 239.00),  # SHARP 7L 35dB
    9820107: (179.00, 219.00),  # CHIMEI 6L
    9820108: (189.00, 229.00),  # SAMPO 8L
    # Headphones & ANC Earbuds (Bayesian tie-break pair + UC-01 under $200)
    9810901: (249.00, 299.00),  # Sony WF-1000XM5 (4.8* / 620 reviews)
    9810902: (99.00, 129.00),   # SoundCore Liberty Pro (5.0* / 1 review)
    9810903: (179.00, 199.00),  # Shokz OpenRun Pro 2
    9810904: (189.00, 249.00),  # Apple AirPods Pro 2
    9810905: (279.00, 299.00),  # Bose QC Ultra Earbuds
    9810906: (269.00, 299.00),  # Sennheiser MTW4
    9810907: (199.00, 249.00),  # JBL Tour Pro 3
    9810908: (179.00, 199.00),  # Shokz OpenSwim Pro
    9810909: (109.00, 129.00),  # Philips A6606
    9810910: (139.00, 159.00),  # Mojawa Run Plus
    9810911: (159.00, 189.00),  # Cleer ARC 3 Sport
    9810912: (129.00, 149.00),  # Sony Float Run
    # Flagship Laptop / TV / Hair Dryer
    9810701: (1099.00, 1199.00),  # Apple MacBook Air 13 M4
    9810702: (1199.00, 1399.00),  # Sony BRAVIA 55 4K Mini LED
    9899004: (499.00, 549.00),    # Dyson Supersonic Nural
    # CIR-01 Running Shoes ($69 - $139)
    9820501: (119.00, 139.00),  # Nike Pegasus 41 Blue
    9820502: (89.00, 119.00),   # Nike Pegasus 41 Red
    9820503: (69.00, 85.00),    # Nike Revolution 7 Red
    9820504: (84.00, 105.00),   # Nike Winflo 11 Red
    9820505: (109.00, 135.00),  # Nike Pegasus 41 Black
    9820506: (115.00, 135.00),  # Nike Pegasus 41 White
    9820507: (125.00, 145.00),  # Nike Structure 25 Green
    9820508: (139.00, 160.00),  # Nike Vomero 17 Blue
    9820509: (74.00, 90.00),    # ASICS GEL-CONTEND 9 Red
    9820510: (79.00, 95.00),    # New Balance Arishi v4 Red
    # CIR-02 Waterproof Backpacks ($49 - $119)
    9820601: (99.00, 129.00),   # Samsonite Black
    9820602: (79.00, 99.00),    # Doughnut Beige
    9820603: (49.00, 65.00),    # anello Beige
    9820604: (119.00, 139.00),  # Bellroy Lite Beige
    9820605: (89.00, 109.00),   # Herschel Blue
    9820606: (69.00, 85.00),    # Fjallraven Kanken Red
    9820607: (85.00, 105.00),   # The North Face Vault Green
    9820608: (95.00, 115.00),   # Porter Beige
    # CIR-03 20-inch Carry-On Suitcases ($119 - $229)
    9820701: (149.00, 189.00),  # American Tourister Silver
    9820702: (189.00, 229.00),  # Samsonite Black
    9820703: (159.00, 199.00),  # Eminent Black
    9820704: (119.00, 149.00),  # Deseno Black
    9820705: (229.00, 269.00),  # LOJEL Cubo Black
    9820706: (219.00, 259.00),  # Crown Silver
    9820707: (139.00, 179.00),  # American Tourister Red
    9820708: (149.00, 185.00),  # Eminent Blue
    9820709: (169.00, 209.00),  # Deseno Beige
    9899005: (599.00, 699.00),  # RIMOWA Essential Cabin Silver
    # CIR-04 Insulated Travel Tumblers ($24 - $45)
    9870401: (32.00, 39.00),  # Zojirushi Silver
    9870402: (29.00, 36.00),  # Thermos Black
    9870403: (34.00, 42.00),  # Tiger Red
    9870404: (45.00, 52.00),  # Stanley Blue
    9870405: (24.00, 30.00),  # WOKY Beige
    # CIR-05 Waterproof Outdoor Jackets ($69 - $129)
    9850501: (119.00, 149.00),  # The North Face Blue
    9850502: (99.00, 129.00),   # Columbia Red
    9850503: (129.00, 159.00),  # Jack Wolfskin Black
    9850504: (89.00, 115.00),   # Hilltop Beige
    9850505: (69.00, 89.00),    # Mont-bell Green
    # CIR-06 Leather Totes ($59 - $119)
    9820801: (119.00, 149.00),  # COACH Black
    9820802: (79.00, 99.00),    # Charles & Keith Beige
    9820803: (69.00, 89.00),    # ROBINMAY Red
    9820804: (89.00, 109.00),   # PEDRO Brown
    9820805: (109.00, 139.00),  # agnes b. Blue
    9820806: (59.00, 75.00),    # Longchamp Pouch Beige
    # Elderly Knee Braces ($29 - $69)
    9880101: (39.00, 49.00),  # 3M Futuro
    9880102: (44.00, 55.00),  # LP Support
    9880103: (69.00, 84.00),  # Bauerfeind GenuTrain
    9880104: (29.00, 36.00),  # Vantelin Beige
    9880105: (34.00, 42.00),  # AQ Support Gray
    # High-Sales Consumable Decoys
    9840991: (28.99, 34.99),  # Mayflower Tissue 60-Pack (98,500 sales)
    9840992: (34.99, 42.99),  # ARIEL 4D Laundry Pods 6-Pack (68,000 sales)
}

# Detailed English highlights & descriptions for flagship Hero SKUs (zero LLM cost)
HERO_CUSTOM_COPY: dict[int, tuple[str, list[str]]] = {
    9843211: (
        "Flagship Dyson V15 Detect Submarine wet-and-dry cordless stick vacuum featuring optical dust illumination, LCD particle count display, and 240AW fade-free suction for hardwood and carpet.",
        ["240AW suction power", "Laser dust detection", "Submarine wet roller head", "Whole-machine HEPA"],
    ),
    9843212: (
        "Ultralight 2.2 kg cordless stick vacuum with single-button power control, Fluffy Optic cleaner head, and anti-tangle hair screw tool for effortless everyday cleaning.",
        ["2.2 kg lightweight build", "Single-button trigger", "Fluffy Optic dust beam", "HEPA filtration"],
    ),
    9843213: (
        "Classic two-tier radial cyclone cordless vacuum with mattress tool and crevice nozzle, delivering up to 40 minutes of fade-free runtime for apartments and upholstery.",
        ["Radial cyclone suction", "40-minute runtime", "Mattress brush included", "Lightweight handheld mode"],
    ),
    9850801: (
        "Flagship ASUS ROG Astral GeForce RTX 5080 16GB GDDR7 gaming graphics card built with quad-fan vapor-chamber cooling, DLSS 4 neural rendering, and PCIe 5.0 bandwidth for 4K gaming and local AI.",
        ["GeForce RTX 5080 16GB", "GDDR7 memory", "Quad-fan vapor cooling", "DLSS 4 & PCIe 5.0"],
    ),
    9850701: (
        "MSI Gaming Trio GeForce RTX 5070 12GB GDDR7 GPU with TRI FROZR triple-fan cooling, zero-RPM silent idle mode, and ray tracing acceleration for high-refresh 1440p and 4K play.",
        ["GeForce RTX 5070 12GB", "GDDR7 memory", "Triple-fan silent cooling", "DLSS 4 ray tracing"],
    ),
    9820101: (
        "Compact 6L energy-efficient dehumidifier engineered for quiet 34dB bedroom and studio operation, featuring auto-humidity sensing, washable filter, and low daily electricity draw.",
        ["Whisper-quiet 34dB", "6L/day moisture removal", "Energy Star low power", "Compact studio footprint"],
    ),
    9820102: (
        "Quiet 8L microcomputer-controlled dehumidifier with rapid clothes-dry mode, automatic defrost, and low-wattage compressor ideal for small apartments and closets.",
        ["Low-noise 35dB operation", "8L/day capacity", "Auto humidity sensor", "Laundry dry mode"],
    ),
    9820103: (
        "LG PuriCare 10L dual-inverter dehumidifier delivering whisper-quiet night operation, Wi-Fi smart control, and included shoe-and-closet drying hose.",
        ["Dual inverter quiet motor", "10L/day capacity", "Smart app control", "Shoe & closet dry kit"],
    ),
    9820104: (
        "Compact 6L dorm and apartment dehumidifier featuring continuous drainage option, auto shut-off tank indicator, and ultra-low power consumption for tight spaces.",
        ["Compact dorm size", "6L/day dehumidification", "Auto tank shut-off", "Energy efficient"],
    ),
    9820105: (
        "Japanese-engineered Mitsubishi Electric 9L inverter dehumidifier offering whisper-quiet overnight moisture control, smart room-dry louver, and durable washable filter.",
        ["Quiet inverter compressor", "9L/day moisture control", "Wide-angle louver", "Energy saving"],
    ),
    9820106: (
        "SHARP 7L Plasmacluster dehumidifier pairing 35dB low-noise operation with active air-ion odor neutralization in a warm beige compact chassis.",
        ["Plasmacluster air care", "35dB quiet night mode", "7L/day removal", "Compact warm beige"],
    ),
    9820107: (
        "CHIMEI 6L compact high-efficiency dehumidifier built for quiet bedroom comfort, featuring 3-level humidity presets and easy-carry recessed handle.",
        ["Whisper-quiet sleep mode", "6L/day capacity", "Level-1 energy efficiency", "Compact lightweight"],
    ),
    9820108: (
        "SAMPO 8L ionizer dehumidifier combining quiet moisture extraction with negative-ion air freshening and timer shut-off for damp bedrooms.",
        ["Negative-ion purifier", "8L/day capacity", "Quiet compressor", "Programmable timer"],
    ),
    9810901: (
        "Award-winning Sony WF-1000XM5 true wireless earbuds with dual-processor active noise cancellation, LDAC hi-res audio, multipoint Bluetooth, and 24-hour total battery life.",
        ["Industry-leading ANC", "LDAC hi-res audio", "24h battery with case", "Multipoint Bluetooth"],
    ),
    9810902: (
        "Newly released SoundCore Liberty Pro true wireless ANC earbuds featuring adaptive noise reduction, custom EQ app support, and compact wireless charging case.",
        ["Adaptive ANC", "Wireless charging case", "Custom EQ app", "Bluetooth 5.3"],
    ),
    9810904: (
        "Apple AirPods Pro 2 with USB-C MagSafe charging case, H2 chip active noise cancellation, Adaptive Audio transparency, and precision Find My support.",
        ["H2 active noise cancelling", "USB-C MagSafe case", "Adaptive Audio", "IP54 sweat resistant"],
    ),
    9840991: (
        "Bulk 60-pack case of Mayflower ultra-thick 3-ply virgin-pulp facial tissues (90 sheets per pack), lint-free and gentle for everyday household use.",
        ["3-ply thick softness", "90 sheets x 60 packs", "100% virgin pulp", "Value bulk case"],
    ),
    9840992: (
        "Bulk 6-pack bundle of ARIEL 4D antibacterial laundry detergent pods engineered for deep stain lifting, odor elimination, and single-toss cold-water convenience.",
        ["4D stain removal", "Antibacterial formula", "Cold-water soluble", "6-pack value bundle"],
    ),
    # Zero-lexical semantic wellness/bedtime SKUs (deliberately avoid literal query tokens)
    9840701: (
        "Minimalist MUJI ultrasonic essential oil mist diffuser with warm dimmable ambient LED glow and programmable timer for a tranquil lavender bedroom atmosphere.",
        ["Ultrasonic fine mist", "Warm ambient LED", "Auto shut-off timer", "Minimalist matte finish"],
    ),
    9840702: (
        "Self-warming steam eye compress masks infused with natural lavender botanicals, gently soothing tired eyes at 40C for 20 minutes after screen-heavy days.",
        ["40C gentle steam warmth", "Lavender botanical scent", "36 single-use masks", "Soft ear-loop fit"],
    ),
    9840703: (
        "Grade-6A mulberry silk weighted blackout eye mask contoured for zero pressure on eyelashes, blocking 100% of ambient light during travel or evening wind-down.",
        ["100% mulberry silk", "Total light blackout", "Gentle weighted contour", "Adjustable strap"],
    ),
    9840704: (
        "Botanical linen and pillow spray blended with English lavender, sweet basil, and jasmine essential oils to create a serene evening sanctuary.",
        ["Pure essential oil blend", "Lavender & jasmine notes", "Fine linen mist", "30ml travel glass bottle"],
    ),
    9840705: (
        "Naturally caffeine-free Twinings pure golden camomile herbal infusion crafted from whole blossoms for a gentle, comforting evening cup.",
        ["100% caffeine-free", "Whole camomile blossoms", "2-pack value set", "Soothing floral aroma"],
    ),
    9840706: (
        "Premium botanical night-support capsule formula combining sesame lignan sesamin, vitamin E, and fermented GABA for calm evening recovery.",
        ["Sesamin + Vitamin E", "Fermented GABA complex", "60 easy-swallow capsules", "Daily evening formula"],
    ),
    # Senior Knee Braces
    9880101: (
        "3M Futuro dual-stabilizer orthopedic knee brace designed for seniors and active adults, featuring flexible side stays, breathable moisture-wicking knit, and wraparound compression.",
        ["Dual side stabilizers", "Breathable comfort knit", "Senior-friendly wrap", "Adjustable compression"],
    ),
    9880102: (
        "LP Support medical-grade open-patella knee stabilizer delivering targeted joint tracking, shock absorption, and gentle everyday comfort for aging knees.",
        ["Open-patella stabilization", "Medical-grade support", "Soft breathable lining", "All-day joint comfort"],
    ),
    9880103: (
        "German-engineered Bauerfeind GenuTrain anatomical knit knee brace with viscoelastic Omega+ patella pad to relieve joint pressure during walking and stairs.",
        ["German precision knit", "Viscoelastic patella pad", "Zero-bunching fit", "Clinically trusted"],
    ),
    9880104: (
        "Japanese Kowa Vantelin lightweight taping-structure knee sleeve in neutral beige, offering easy pull-on everyday joint stabilization for older adults.",
        ["Taping-structure support", "Ultralight breathable weave", "Easy pull-on fit", "Neutral beige finish"],
    ),
    9880105: (
        "AQ Support dual-spring hinged knee brace with anti-slip silicone grip strips and breathable perforated neoprene for confident walking and stair support.",
        ["Dual-spring stability", "Anti-slip silicone grip", "Breathable mesh back", "Ergonomic patella ring"],
    ),
}

# Known English brand aliases for the <1ms Aho-Corasick Intent Router
KNOWN_BRAND_ALIASES: dict[str, list[str]] = {
    "Dyson": ["dyson"],
    "ASUS": ["asus", "rog", "asus rog", "tuf"],
    "MSI": ["msi", "gaming trio"],
    "GIGABYTE": ["gigabyte", "aorus"],
    "Panasonic": ["panasonic"],
    "HITACHI": ["hitachi"],
    "LG": ["lg", "lg puricare", "cordzero"],
    "Whirlpool": ["whirlpool"],
    "MITSUBISHI": ["mitsubishi", "mitsubishi electric"],
    "SHARP": ["sharp", "plasmacluster"],
    "Sony": ["sony", "bravia"],
    "Apple": ["apple", "airpods", "macbook"],
    "Bose": ["bose", "quietcomfort"],
    "Shokz": ["shokz", "aftershokz"],
    "Sennheiser": ["sennheiser", "momentum"],
    "JBL": ["jbl"],
    "Philips": ["philips"],
    "Xiaomi": ["xiaomi", "mi"],
    "Electrolux": ["electrolux"],
    "BALMUDA": ["balmuda"],
    "IRIS OHYAMA": ["iris", "iris ohyama"],
    "MUJI": ["muji"],
    "VORNADO": ["vornado"],
    "Nintendo": ["nintendo", "switch"],
    "Nike": ["nike", "pegasus"],
    "Adidas": ["adidas", "ultraboost"],
    "ASICS": ["asics", "gel-contend"],
    "New Balance": ["new balance", "nb"],
    "Mizuno": ["mizuno"],
    "Samsonite": ["samsonite"],
    "Eminent": ["eminent"],
    "American Tourister": ["american tourister"],
    "LOJEL": ["lojel"],
    "RIMOWA": ["rimowa"],
    "COACH": ["coach"],
    "Charles & Keith": ["charles & keith", "charles and keith"],
    "Fjallraven": ["fjallraven", "kanken"],
    "Bellroy": ["bellroy"],
    "Timberland": ["timberland"],
    "Birkenstock": ["birkenstock"],
    "LANCOME": ["lancome", "genifique"],
    "Estee Lauder": ["estee lauder"],
    "SK-II": ["sk-ii", "sk2", "skii"],
    "SHISEIDO": ["shiseido"],
    "Kiehl's": ["kiehl's", "kiehls"],
    "La Roche-Posay": ["la roche-posay", "lrp"],
    "CeraVe": ["cerave"],
    "Jo Malone": ["jo malone"],
    "Dior": ["dior"],
    "YSL": ["ysl", "yves saint laurent"],
    "Kleenex": ["kleenex"],
    "Mayflower": ["mayflower"],
    "ARIEL": ["ariel"],
    "TEMPUR": ["tempur"],
    "BenQ": ["benq"],
    "The North Face": ["the north face", "tnf"],
    "Columbia": ["columbia"],
    "Snow Peak": ["snow peak"],
    "Coleman": ["coleman"],
    "Hydro Flask": ["hydro flask", "hydroflask"],
    "YETI": ["yeti"],
    "Helinox": ["helinox"],
    "UNIQLO": ["uniqlo", "heattech"],
    "Ray-Ban": ["ray-ban", "rayban"],
    "SEIKO": ["seiko"],
    "Zojirushi": ["zojirushi"],
    "Thermos": ["thermos"],
    "Tiger": ["tiger"],
    "Stanley": ["stanley"],
    "Le Creuset": ["le creuset"],
    "Staub": ["staub"],
    "Tefal": ["tefal"],
    "ZWILLING": ["zwilling"],
    "Corelle": ["corelle"],
    "3M": ["3m", "futuro", "scotch-brite"],
    "LP Support": ["lp support"],
    "Bauerfeind": ["bauerfeind", "genutrain"],
    "Vantelin": ["vantelin", "kowa"],
    "Theragun": ["theragun"],
    "Manduka": ["manduka"],
    "Centrum": ["centrum"],
    "Twinings": ["twinings"],
}

# Realistic USD retail price bands per L1 category for ABO items
L1_USD_PRICE_RANGES: dict[int, tuple[float, float]] = {
    10: (19.99, 549.00),  # Electronics & Appliances
    20: (18.99, 499.00),  # Home & Living
    30: (29.99, 249.00),  # Footwear & Bags
    40: (14.99, 299.00),  # Kitchen & Dining
    50: (12.99, 149.00),  # Health & Personal Care
    60: (16.99, 279.00),  # Apparel & Accessories
    70: (12.99, 129.00),  # Beauty & Grooming
    80: (16.99, 349.00),  # Sports & Outdoors
}

# Product-type-specific realistic USD ranges (overrides L1 band where specific)
PT_USD_PRICE_RANGES: dict[str, tuple[float, float]] = {
    "SOFA": (299.00, 899.00),
    "BED": (249.00, 749.00),
    "BED_FRAME": (179.00, 499.00),
    "DESK": (119.00, 399.00),
    "TABLE": (89.00, 429.00),
    "CHAIR": (79.00, 349.00),
    "DRESSER": (149.00, 449.00),
    "CABINET": (119.00, 399.00),
    "MAJOR_HOME_APPLIANCES": (149.00, 699.00),
    "AIR_CONDITIONER": (199.00, 499.00),
    "VACUUM_CLEANER": (99.00, 399.00),
    "DEHUMIDIFIER": (119.00, 299.00),
    "PERSONAL_COMPUTER": (399.00, 899.00),
    "HEADPHONES": (24.99, 199.00),
    "SPEAKERS": (29.99, 229.00),
    "COFFEE_MAKER": (34.99, 349.00),
    "ELECTRIC_WATER_BOILER": (24.99, 74.99),
    "FOOD_BLENDER": (24.99, 129.00),
    "DUTCH_OVENS": (49.99, 229.00),
    "SAUTE_FRY_PAN": (22.99, 99.00),
    "DRINKING_CUP": (14.99, 44.99),
    "LAMP": (29.99, 149.00),
    "SUITCASE": (69.99, 229.00),
    "LUGGAGE": (59.99, 219.00),
    "BACKPACK": (24.99, 139.00),
    "SHOES": (34.99, 159.00),
    "BOOT": (49.99, 189.00),
    "HANDBAG": (29.99, 179.00),
    "WATCH": (39.99, 249.00),
    "TENT": (79.99, 349.00),
    "ORTHOPEDIC_BRACE": (18.99, 64.99),
    "VITAMIN": (12.99, 44.99),
    "FACIAL_TISSUE": (12.99, 32.99),
}

# Map ABO product_type -> (l1_category_id, l2_category_id, primary_cap)
# Strictly excludes CELLULAR_PHONE_CASE and bulk grocery food filler.
ABO_TYPE_MAP: dict[str, tuple[int, int, int]] = {
    # L1 10: Electronics & Appliances (ABO target: 1,060)
    "VACUUM_CLEANER": (10, 1001, 40),
    "HEADPHONES": (10, 1004, 120),
    "SPEAKERS": (10, 1004, 80),
    "PORTABLE_AUDIO": (10, 1004, 40),
    "MICROPHONE": (10, 1004, 30),
    "SOUND_AND_RECORDING_EQUIPMENT": (10, 1004, 25),
    "ELECTRIC_FAN": (10, 1005, 80),
    "AIR_CONDITIONER": (10, 1003, 40),
    "HUMIDIFIER": (10, 1003, 40),
    "DEHUMIDIFIER": (10, 1003, 40),
    "MAJOR_HOME_APPLIANCES": (10, 1007, 90),
    "SECURITY_ELECTRONICS": (10, 1007, 50),
    "LIGHT_BULB": (10, 1007, 90),
    "COMPUTER_COMPONENT": (10, 1002, 50),
    "VIDEO_GAME_ACCESSORIES": (10, 1002, 40),
    "PERSONAL_COMPUTER": (10, 1002, 30),
    "INPUT_MOUSE": (10, 1006, 45),
    "KEYBOARDS": (10, 1006, 40),
    "COMPUTER_DRIVE_OR_STORAGE": (10, 1006, 50),
    "MULTIPORT_HUB": (10, 1006, 40),
    "CHARGING_ADAPTER": (10, 1006, 70),
    "ELECTRONIC_ADAPTER": (10, 1006, 80),
    "FLASH_MEMORY": (10, 1006, 35),
    "POWER_STRIP": (10, 1006, 35),
    "OFFICE_ELECTRONICS": (10, 1006, 75),
    "COMPUTER_ADD_ON": (10, 1006, 95),
    "CE_ACCESSORY": (10, 1006, 40),
    "WIRELESS_ACCESSORY": (10, 1006, 85),
    "BATTERY": (10, 1006, 70),
    "POWER_SUPPLIES_OR_PROTECTION": (10, 1006, 55),
    "FLAT_SCREEN_DISPLAY_MOUNT": (10, 1006, 65),
    "PORTABLE_ELECTRONIC_DEVICE_STAND": (10, 1006, 35),
    "PORTABLE_ELECTRONIC_DEVICE_MOUNT": (10, 1006, 35),
    "PORTABLE_ELECTRONIC_DEVICE_COVER": (10, 1006, 40),
    "SCREEN_PROTECTOR": (10, 1006, 30),
    "CAMERA_OTHER_ACCESSORIES": (10, 1007, 35),
    "CAMERA_TRIPOD": (10, 1007, 30),
    "CAMERA_BAGS_AND_CASES": (10, 1007, 30),
    "PHONE_ACCESSORY": (10, 1006, 25),
    "COMPUTER_INPUT_DEVICE": (10, 1006, 25),
    "ANTENNA": (10, 1007, 20),
    "CE_CARRYING_CASE_OR_BAG": (10, 1006, 20),
    "MOUSE_PAD": (10, 1006, 25),
    "INK_OR_TONER": (10, 1006, 25),
    "BLANK_MEDIA": (10, 1006, 20),
    "ELECTROMECHANICAL_GAUGE": (10, 1007, 20),

    # L1 20: Home & Living (ABO target: 1,975)
    "CHAIR": (20, 2006, 320),
    "SOFA": (20, 2006, 150),
    "TABLE": (20, 2006, 150),
    "DESK": (20, 2006, 110),
    "STOOL_SEATING": (20, 2006, 70),
    "OTTOMAN": (20, 2006, 65),
    "BED": (20, 2006, 55),
    "BED_FRAME": (20, 2006, 45),
    "HEADBOARD": (20, 2006, 45),
    "DRESSER": (20, 2006, 55),
    "BENCH": (20, 2006, 45),
    "CABINET": (20, 2006, 65),
    "FURNITURE": (20, 2006, 55),
    "BEAN_BAG_CHAIR": (20, 2006, 35),
    "LAMP": (20, 2005, 190),
    "LIGHT_FIXTURE": (20, 2005, 110),
    "HOME_LIGHTING_AND_LAMPS": (20, 2005, 70),
    "HOME_LIGHTING_ACCESSORY": (20, 2005, 30),
    "RUG": (20, 2005, 130),
    "PILLOW": (20, 2005, 95),
    "FLAT_SHEET": (20, 2005, 75),
    "HOME_BED_AND_BATH": (20, 2005, 160),
    "HOME_FURNITURE_AND_DECOR": (20, 2007, 140),
    "HOME": (20, 2007, 150),
    "WALL_ART": (20, 2007, 80),
    "CLOCK": (20, 2007, 65),
    "HOME_MIRROR": (20, 2007, 65),
    "VASE": (20, 2007, 45),
    "FURNITURE_COVER": (20, 2007, 45),
    "SHELF": (20, 2004, 85),
    "STORAGE_BOX": (20, 2004, 65),
    "STORAGE_BAG": (20, 2004, 55),
    "BASKET": (20, 2004, 55),
    "CLOTHES_HANGER": (20, 2004, 50),
    "CLOTHES_RACK": (20, 2004, 45),
    "STORAGE_HOOK": (20, 2004, 50),
    "TRASH_CAN": (20, 2004, 35),
    "LAUNDRY_HAMPER": (20, 2004, 30),
    "DRYING_RACK": (20, 2004, 30),
    "STORAGE_RACK": (20, 2004, 25),
    "OFFICE_PRODUCTS": (20, 2004, 80),
    "STORAGE_BINDER": (20, 2004, 35),
    "FILE_FOLDER": (20, 2004, 30),
    "WRITING_BOARD": (20, 2004, 25),
    "SAFE": (20, 2004, 25),
    "CANDLE": (20, 2003, 45),
    "CANDLE_HOLDER": (20, 2003, 20),
    "INCENSE": (20, 2003, 25),
    "AREA_DEODORIZER": (20, 2003, 40),
    "FACIAL_TISSUE": (20, 2001, 35),
    "PAPER_PRODUCT": (20, 2001, 45),
    "LAUNDRY_DETERGENT": (20, 2002, 50),
    "CLEANING_AGENT": (20, 2002, 65),
    "CLEANING_BRUSH": (20, 2002, 25),
    "WASTE_BAG": (20, 2002, 45),
    "JANITORIAL_SUPPLY": (20, 2002, 55),
    "TOWEL_HOLDER": (20, 2007, 40),
    "TOILET_PAPER_HOLDER": (20, 2007, 30),
    "FAUCET": (20, 2007, 35),
    "PLUMBING_FIXTURE": (20, 2007, 35),
    "HARDWARE_HANDLE": (20, 2007, 45),
    "WINDOW_SHADE": (20, 2005, 25),

    # L1 30: Footwear & Bags (ABO target: 1,760)
    "TECHNICAL_SPORT_SHOE": (30, 3001, 80),
    "SHOES": (30, 3001, 680),
    "BOOT": (30, 3005, 230),
    "SANDAL": (30, 3005, 210),
    "HANDBAG": (30, 3004, 280),
    "TOTE_BAG": (30, 3004, 40),
    "SUITCASE": (30, 3003, 190),
    "LUGGAGE": (30, 3003, 110),
    "BACKPACK": (30, 3002, 180),
    "WALLET": (30, 3006, 110),
    "CARRYING_CASE_OR_BAG": (30, 3006, 30),
    "BAG": (30, 3004, 25),

    # L1 40: Kitchen & Dining (ABO target: 985)
    "COFFEE_MAKER": (40, 4002, 40),
    "ELECTRIC_WATER_BOILER": (40, 4002, 30),
    "FOOD_BLENDER": (40, 4002, 40),
    "KITCHEN": (40, 4002, 280),
    "ABIS_KITCHEN": (40, 4002, 30),
    "DRINKING_CUP": (40, 4001, 170),
    "SAUTE_FRY_PAN": (40, 4003, 115),
    "DUTCH_OVENS": (40, 4003, 45),
    "JAR": (40, 4004, 120),
    "FLATWARE": (40, 4004, 60),
    "DISHWARE_PLACE_SETTING": (40, 4004, 50),
    "DISHWARE_PLATE": (40, 4004, 40),
    "DISHWARE_BOWL": (40, 4004, 30),
    "MEAL_HOLDER": (40, 4004, 30),
    "FOOD_STORAGE_BAG": (40, 4004, 35),
    "PLACEMAT": (40, 4004, 35),
    "KITCHEN_KNIFE": (40, 4005, 30),
    "FOOD_SLICER": (40, 4005, 25),
    "FOOD_SERVICE_SUPPLY": (40, 4005, 95),
    "WATER_PURIFICATION_UNIT": (40, 4002, 25),
    "DISHWASHER_DETERGENT": (40, 4005, 25),
    "BOTTLE_RACK": (40, 4004, 20),
    "POT_HOLDER": (40, 4005, 20),
    "PUMP_DISPENSER": (40, 4005, 25),
    "COFFEE": (40, 4005, 90),
    "TEA": (40, 4005, 65),

    # L1 50: Health & Personal Care (ABO target: 985)
    "ORTHOPEDIC_BRACE": (50, 5001, 40),
    "BODY_POSITIONER": (50, 5001, 45),
    "MASSAGER": (50, 5002, 30),
    "EARPLUG": (50, 5002, 25),
    "VITAMIN": (50, 5003, 175),
    "NUTRITIONAL_SUPPLEMENT": (50, 5003, 170),
    "PROTEIN_SUPPLEMENT_POWDER": (50, 5003, 70),
    "HERBAL_SUPPLEMENT": (50, 5003, 55),
    "MINERAL_SUPPLEMENT": (50, 5003, 45),
    "HEALTH_PERSONAL_CARE": (50, 5004, 420),
    "MEDICATION": (50, 5004, 95),
    "ABIS_DRUGSTORE": (50, 5004, 70),
    "MOUTHWASH": (50, 5004, 40),
    "TOOTHBRUSH": (50, 5004, 25),
    "PERSONAL_CARE_APPLIANCE": (70, 7005, 40),
    "PROFESSIONAL_HEALTHCARE": (50, 5004, 40),
    "SAFETY_SUPPLY": (50, 5004, 80),
    "BABY_PRODUCT": (50, 5004, 65),

    # L1 60: Apparel & Accessories (ABO target: 1,380)
    "HAT": (60, 6003, 250),
    "ACCESSORY": (60, 6003, 290),
    "EYEWEAR": (60, 6003, 55),
    "SUNGLASSES": (60, 6003, 30),
    "EARMUFF": (60, 6003, 45),
    "LEOTARD": (60, 6001, 30),
    "CHILDRENS_COSTUME": (60, 6001, 20),
    "WATCH": (60, 6004, 30),
    "NECKLACE": (60, 6004, 180),
    "EARRING": (60, 6004, 150),
    "RING": (60, 6004, 130),
    "BRACELET": (60, 6004, 100),
    "FINENECKLACEBRACELETANKLET": (60, 6004, 210),
    "FINEEARRING": (60, 6004, 170),
    "FINERING": (60, 6004, 150),
    "FINEOTHER": (60, 6004, 55),
    "FASHIONNECKLACEBRACELETANKLET": (60, 6004, 40),
    "FASHIONRING": (60, 6004, 35),
    "FASHIONEARRING": (60, 6004, 30),
    "JEWELRY_SET": (60, 6004, 30),
    "JEWELRY_STORAGE": (60, 6003, 30),
    "CHARM": (60, 6004, 20),

    # L1 70: Beauty & Grooming (ABO target: 775)
    "BEAUTY": (70, 7001, 380),
    "SKIN_MOISTURIZER": (70, 7002, 140),
    "SKIN_CLEANING_AGENT": (70, 7004, 185),
    "SUNSCREEN": (70, 7004, 45),
    "SKIN_CLEANING_WIPE": (70, 7004, 65),
    "SHAMPOO": (70, 7005, 65),
    "CONDITIONER": (70, 7005, 45),
    "BATHWATER_ADDITIVE": (70, 7005, 40),
    "COSMETIC_CASE": (70, 7003, 55),
    "COSMETIC_BRUSH": (70, 7003, 40),
    "LIP_COLOR": (70, 7003, 35),
    "ABIS_BEAUTY": (70, 7002, 35),
    "HAIR_STYLING_AGENT": (70, 7005, 30),
    "HAIR_CLEANER_CONDITIONER": (70, 7005, 30),
    "HAIR_COLORING_AGENT": (70, 7005, 25),
    "HAIR_BRUSH": (70, 7005, 25),
    "HAIR_DRYER": (70, 7005, 25),
    "SKIN_TREATMENT_MASK": (70, 7002, 30),
    "SKIN_SERUM": (70, 7001, 30),
    "SKIN_EXFOLIANT": (70, 7004, 25),
    "SKIN_FOUNDATION_CONCEALER": (70, 7003, 25),
    "FRAGRANCE": (70, 7005, 30),
    "DEODORANT": (70, 7005, 30),
    "SHAVING_AGENT": (70, 7005, 25),
    "RAZOR": (70, 7005, 25),
    "ELECTRIC_SHAVER": (70, 7005, 25),
    "LIP_BALM": (70, 7003, 25),
    "NAIL_POLISH": (70, 7003, 25),
    "MASCARA": (70, 7003, 25),
    "EYELINER": (70, 7003, 25),
    "BODY_LUBRICANT": (70, 7002, 20),
    "TOILETRY": (70, 7005, 30),

    # L1 80: Sports & Outdoors (ABO target: 880)
    "SPORTING_GOODS": (80, 8005, 290),
    "OUTDOOR_LIVING": (80, 8002, 240),
    "RECREATION_BALL": (80, 8005, 75),
    "EXERCISE_MAT": (80, 8005, 60),
    "EXERCISE_BAND": (80, 8005, 30),
    "MUSCLE_ROLLER": (80, 8005, 40),
    "FITNESS_BENCH": (80, 8005, 20),
    "BOTTLE": (80, 8004, 45),
    "UMBRELLA": (80, 8004, 55),
    "CARGO_STRAP": (80, 8004, 65),
    "OUTDOOR_RECREATION_PRODUCT": (80, 8004, 40),
    "TENT": (80, 8001, 25),
    "SLEEPING_BAG": (80, 8001, 20),
    "FREESTANDING_SHELTER": (80, 8001, 35),
    "STRING_LIGHT": (80, 8002, 55),
    "ABIS_LAWN_AND_GARDEN": (80, 8002, 50),
    "PLANTER": (80, 8002, 130),
    "WILDLIFE_FEEDER": (80, 8002, 20),
    "TOOLS": (80, 8004, 90),
    "AUTO_ACCESSORY": (80, 8004, 70),
}

BEAUTY_KEYWORD_RE = re.compile(
    r"\b(shampoo|conditioner|serum|moisturiz|lotion|cream|sunscreen|spf|cleanser|"
    r"lipstick|mascara|makeup|fragrance|perfume|cologne|facial|hair|razor|shav|"
    r"groom|cosmetic|nail|body wash|soap|bath|toner|exfoliat|skincare|skin|face|"
    r"lip|scrub|deodorant|balm|beard|salon|essence|oil|gel|wash|wipes|cotton)\b",
    re.I,
)

DEMO_PRIORITY_RE = re.compile(
    r"\b(espresso|coffee maker|office chair|ergonomic|lumbar|electric kettle|gooseneck|"
    r"blender|headphone|earbud|noise cancel|desk lamp|table lamp|backpack|waterproof|"
    r"dehumidifier|vacuum|carry-on|suitcase|running shoe|sneaker|knee brace|tumbler|"
    r"air fryer|dutch oven|yoga mat|tent|camping)\b",
    re.I,
)

CONSUMABLE_TYPES = {
    "FACIAL_TISSUE", "PAPER_PRODUCT", "LAUNDRY_DETERGENT", "CLEANING_AGENT",
    "DISHWASHER_DETERGENT", "VITAMIN", "NUTRITIONAL_SUPPLEMENT",
    "PROTEIN_SUPPLEMENT_POWDER", "HERBAL_SUPPLEMENT", "MINERAL_SUPPLEMENT",
    "SKIN_CLEANING_WIPE", "BATHWATER_ADDITIVE", "AREA_DEODORIZER", "WASTE_BAG",
    "MEDICATION", "MOUTHWASH", "COFFEE", "TEA",
}


def _snap_usd_price(raw_usd: float, lo: float, hi: float) -> float:
    clamped = max(lo, min(hi, raw_usd))
    if clamped < 40.0:
        return round(math.floor(clamped) + 0.99, 2)
    if clamped < 150.0:
        return float(round(clamped / 5.0) * 5) - 0.01 if int(clamped) % 2 == 0 else float(round(clamped))
    return float(round(clamped / 10.0) * 10) - 1.0


def _clean_hero_brand(pid: int, raw: str) -> str:
    if pid in HERO_BRAND_BY_PID:
        return HERO_BRAND_BY_PID[pid]
    cleaned = strip_non_english_noise(str(raw or "").strip())
    return cleaned or "NovaCart Select"


def _build_hero_english_copy(hero: dict[str, Any], new_l1: int, new_l2: int) -> tuple[str, list[str]]:
    pid = int(hero["product_id"])
    if pid in HERO_CUSTOM_COPY:
        return HERO_CUSTOM_COPY[pid]

    title = strip_non_english_noise(hero["title_en"])
    brand = _clean_hero_brand(pid, hero["brand_name"])
    color = hero.get("color_group")
    l2_name = L2_CATEGORIES[new_l2]["name"]
    cir = hero.get("cir_family")

    color_phrase = f" in {color}" if color else ""
    cir_map = {
        "CIR-01": (
            f"Responsive cushioned {title} engineered for daily road miles, featuring breathable engineered mesh upper, energy-returning foam midsole, and durable traction outsole.",
            ["Responsive foam cushion", "Breathable mesh upper", f"{color.title() if color else 'Classic'} colorway", "Durable grip outsole"],
        ),
        "CIR-02": (
            f"Weather-resistant {title} designed for daily commuting and laptop carry, featuring padded 15-inch tech sleeve, quick-access pockets, and ergonomic shoulder straps.",
            ["Waterproof shell", "Padded 15-inch laptop sleeve", f"{color.title() if color else 'Classic'} finish", "Ergonomic commuter straps"],
        ),
        "CIR-03": (
            f"Lightweight airline-approved {title} built with impact-resistant shell, 360-degree whisper-quiet spinner wheels, and TSA-accepted combination lock.",
            ["20-inch cabin size", "360-degree quiet spinners", "Lightweight durable shell", "TSA combination lock"],
        ),
        "CIR-04": (
            f"Double-wall vacuum insulated {title} crafted to keep drinks piping hot or ice-cold for hours with leak-resistant travel lid and cup-holder-friendly base.",
            ["Double-wall vacuum seal", "Leak-resistant lid", "600ml daily capacity", "Sweat-free exterior"],
        ),
        "CIR-05": (
            f"All-weather {title} combining windproof breathable shell fabric, sealed seams, adjustable storm hood, and packable lightweight comfort for trails and city commutes.",
            ["Windproof & waterproof", "Breathable shell fabric", "Adjustable storm hood", "Lightweight packable"],
        ),
        "CIR-06": (
            f"Refined minimalist {title} crafted with structured leather-grain silhouette, detachable crossbody strap, and organized interior pockets for workday-to-weekend polish.",
            ["Structured minimalist silhouette", "Detachable crossbody strap", f"{color.title() if color else 'Classic'} leather tone", "Organized interior"],
        ),
    }
    if cir in cir_map:
        return cir_map[cir]

    desc = (
        f"Authentic {brand} {title}{color_phrase} from our curated {l2_name} collection. "
        f"Engineered for everyday reliability, thoughtful ergonomics, and lasting performance."
    )
    hl = [
        f"Authentic {brand}",
        l2_name.split("&")[0].strip(),
        f"{color.title()} finish" if color else "Everyday value",
        "Fast US fulfillment",
    ]
    return desc, hl[:4]


def migrate_hero_200(
    source_cache_dir: Path | None,
    bucket_name: str,
) -> list[dict[str, Any]]:
    """Migrate all 200 Hero SKUs to pure English & USD, copying their 512x512 JPEGs + 6 query photos."""
    IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    QUERY_PHOTO_DIR.mkdir(parents=True, exist_ok=True)

    # Copy 6 preset query photos if source_cache_dir provided
    if source_cache_dir is not None:
        src_qp = source_cache_dir / "query_photos"
        if src_qp.exists():
            for pf in sorted(src_qp.glob("*.jpg")):
                dst = QUERY_PHOTO_DIR / pf.name
                if not dst.exists():
                    shutil.copy2(pf, dst)

    if OUT_HERO_JSON.exists() and source_cache_dir is None:
        heroes_en = json.loads(OUT_HERO_JSON.read_text(encoding="utf-8"))
        if len(heroes_en) == 200:
            for h in heroes_en:
                h["image_gcs_uri"] = f"gs://{bucket_name}/catalog-images/{h['product_id']}.jpg"
            return heroes_en

    if source_cache_dir is None:
        raise FileNotFoundError(
            f"Neither {OUT_HERO_JSON} nor --source-cache-dir was provided to migrate the 200 Hero SKUs."
        )

    src_hero_json = source_cache_dir / "hero_catalog_200.json"
    src_img_dir = source_cache_dir / "images"
    if not src_hero_json.exists():
        raise FileNotFoundError(f"Missing hero source JSON: {src_hero_json}")

    raw_heroes = json.loads(src_hero_json.read_text(encoding="utf-8"))
    assert len(raw_heroes) == 200, f"Expected 200 source hero SKUs, got {len(raw_heroes)}"

    migrated: list[dict[str, Any]] = []
    for h in raw_heroes:
        pid = int(h["product_id"])
        old_l1 = int(h["l1_category_id"])
        old_l2 = int(h["l2_category_id"])
        new_l1 = LEGACY_L1_REMAP[old_l1]
        new_l2 = (new_l1 * 100) + (old_l2 % 100)
        assert new_l2 in L2_CATEGORIES, f"Unmapped hero L2: old={old_l2} -> new={new_l2}"

        brand_name = _clean_hero_brand(pid, h["brand_name"])
        title = strip_non_english_noise(h["title_en"])
        desc, highlights = _build_hero_english_copy(h, new_l1, new_l2)

        if pid in HERO_USD_OVERRIDES:
            price_usd, orig_usd = HERO_USD_OVERRIDES[pid]
        else:
            src_price = float(h.get("price_usd") or 29.99)
            lo, hi = L1_USD_PRICE_RANGES[new_l1]
            price_usd = _snap_usd_price(src_price, lo, hi)
            raw_orig = float(h.get("original_price_usd") or src_price)
            orig_ratio = max(1.10, raw_orig / max(1.0, src_price))
            orig_usd = _snap_usd_price(price_usd * min(1.35, orig_ratio), price_usd + 5.0, max(hi * 1.4, price_usd + 10.0))

        # Normalize fulfillment_tags & promo_badge cleanly to English
        raw_tags = h.get("fulfillment_tags") or []
        eng_tags: list[str] = []
        for t in raw_tags:
            ts = str(t).strip()
            if ts in ("Express Delivery", "\u901f\u9054"):
                eng_tags.append("Express Delivery")
            elif ts in ("Official Store", "\u5b98\u65b9\u76f4\u71df"):
                eng_tags.append("Official Store")
        if not eng_tags:
            eng_tags = ["Express Delivery"]

        raw_badge = h.get("promo_badge")
        badge_map = {
            "\u71b1\u92b7": "Best Seller",
            "\u9650\u6642\u6436\u8cfc": "Flash Sale",
            "\u901f\u9054": "Express Delivery",
            "Best Seller": "Best Seller",
            "Flash Sale": "Flash Sale",
            "Express Delivery": "Express Delivery",
        }
        promo_badge = badge_map.get(raw_badge) if raw_badge else None

        # Copy 512x512 Hero JPEG into local cache
        src_img = src_img_dir / f"{pid}.jpg"
        dst_img = IMG_CACHE_DIR / f"{pid}.jpg"
        if not dst_img.exists():
            if not src_img.exists():
                raise FileNotFoundError(f"Missing hero 512x512 JPEG: {src_img}")
            shutil.copy2(src_img, dst_img)

        migrated.append(
            {
                "product_id": pid,
                "sku_code": str(h["sku_code"]),
                "l1_category_id": new_l1,
                "l2_category_id": new_l2,
                "brand_name": brand_name,
                "title": title,
                "description": desc,
                "highlights": highlights,
                "color_group": h.get("color_group"),
                "fulfillment_tags": sorted(set(eng_tags)),
                "price_usd": round(float(price_usd), 2),
                "original_price_usd": round(float(orig_usd), 2),
                "promo_badge": promo_badge,
                "stock_qty": int(h["stock_qty"]),
                "stock_status": str(h["stock_status"]),
                "stock_factor": float(h["stock_factor"]),
                "sales_30d": int(h["sales_30d"]),
                "rating_avg": float(h["rating_avg"]),
                "rating_count": int(h["rating_count"]),
                "flash_sale_flag": bool(promo_badge == "Flash Sale"),
                "cir_family": h.get("cir_family"),
                "suppress_synonyms": bool(h.get("suppress_synonyms", False)),
                "is_hero": True,
                "local_image_path": str(dst_img),
                "image_gcs_uri": f"gs://{bucket_name}/catalog-images/{pid}.jpg",
            }
        )

    OUT_HERO_JSON.write_text(json.dumps(migrated, ensure_ascii=True, indent=2), encoding="utf-8")
    return migrated


def _ensure_abo_archives(abo_dir: Path) -> tuple[Path, Path]:
    abo_dir.mkdir(parents=True, exist_ok=True)
    tar_path = abo_dir / "abo-listings.tar"
    csv_path = abo_dir / "images.csv.gz"
    if not csv_path.exists():
        print(f"Downloading public ABO images metadata -> {csv_path}...")
        urllib.request.urlretrieve(IMAGES_CSV_URL, csv_path)
    if not tar_path.exists():
        print(f"Downloading public ABO listings archive (~85 MB) -> {tar_path}...")
        urllib.request.urlretrieve(LISTINGS_TAR_URL, tar_path)
    return tar_path, csv_path


def _pick_en_value(entries: list[dict[str, Any]] | None) -> str:
    if not entries:
        return ""
    for pref in ("en_US", "en_GB", "en_CA", "en_AU", "en_SG", "en_IN"):
        for item in entries:
            if item.get("language_tag") == pref and item.get("value"):
                val = strip_non_english_noise(str(item["value"]))
                if val:
                    return val
    for item in entries:
        if str(item.get("language_tag", "")).startswith("en") and item.get("value"):
            val = strip_non_english_noise(str(item["value"]))
            if val:
                return val
    return ""


def _pick_en_bullets(entries: list[dict[str, Any]] | None, limit: int = 4) -> list[str]:
    if not entries:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in entries:
        if str(item.get("language_tag", "")).startswith("en") and item.get("value"):
            val = strip_non_english_noise(str(item["value"]))
            if val and 4 <= len(val) <= 220 and val.lower() not in seen:
                seen.add(val.lower())
                out.append(val)
            if len(out) >= limit:
                break
    return out


def _pick_color(entries: list[dict[str, Any]] | None) -> str | None:
    if not entries:
        return None
    for item in entries:
        for sv in item.get("standardized_values") or []:
            c = normalize_color(sv)
            if c:
                return c
        c = normalize_color(item.get("value"))
        if c:
            return c
    return None


def _load_image_index(csv_gz_path: Path) -> dict[str, tuple[int, int, str]]:
    idx: dict[str, tuple[int, int, str]] = {}
    with gzip.open(csv_gz_path, "rt", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                idx[row["image_id"]] = (int(row["width"]), int(row["height"]), row["path"])
            except (ValueError, KeyError):
                continue
    return idx


def _build_reusable_image_map(source_cache_dir: Path | None) -> dict[str, Path]:
    """Index already-standardized 512x512 ABO images by main_image_id to avoid redundant downloads."""
    reusable: dict[str, Path] = {}
    if source_cache_dir is None:
        return reusable
    src_abo_json = source_cache_dir / "abo_selected_1800.json"
    src_img_dir = source_cache_dir / "images"
    if src_abo_json.exists() and src_img_dir.exists():
        for rec in json.loads(src_abo_json.read_text(encoding="utf-8")):
            img_id = rec.get("main_image_id")
            pid = rec.get("product_id")
            p = src_img_dir / f"{pid}.jpg"
            if img_id and p.exists():
                reusable[str(img_id)] = p
    return reusable


def collect_abo_candidates(
    tar_path: Path,
    image_index: dict[str, tuple[int, int, str]],
) -> dict[int, list[dict[str, Any]]]:
    """Stream abo-listings.tar and build stratified candidate pools across all 8 English L1 categories."""
    pools: dict[int, dict[str, list[dict[str, Any]]]] = {
        l1: collections.defaultdict(list) for l1 in L1_CATEGORIES
    }
    seen_images: set[str] = set()
    seen_titles: set[str] = set()

    with tarfile.open(tar_path, "r") as tf:
        members = sorted(
            [m for m in tf.getmembers() if m.name.endswith(".json.gz")],
            key=lambda m: m.name,
        )
        for m in members:
            fobj = tf.extractfile(m)
            if fobj is None:
                continue
            with gzip.open(fobj, "rt", encoding="utf-8") as gz:
                for line in gz:
                    d = json.loads(line)
                    img_id = d.get("main_image_id")
                    if not img_id or img_id in seen_images or img_id not in image_index:
                        continue
                    w, h, rel_path = image_index[img_id]
                    if min(w, h) < 256:
                        continue

                    pts = [pt.get("value", "") for pt in d.get("product_type") or [] if pt.get("value")]
                    if not pts or "CELLULAR_PHONE_CASE" in pts:
                        continue

                    matched_pt = None
                    for pt in pts:
                        if pt in ABO_TYPE_MAP:
                            matched_pt = pt
                            break
                    if not matched_pt:
                        continue

                    title = _pick_en_value(d.get("item_name"))
                    if not title or len(title) < 10 or len(title) > 200 or contains_cjk(title):
                        continue
                    title_key = title[:90].lower()
                    if title_key in seen_titles:
                        continue

                    brand = _pick_en_value(d.get("brand")) or "Amazon Essentials"
                    for prefix in ("Amazon Brand - ", "Amazon Brand – ", "AmazonBasics ", "Amazon Basics "):
                        if brand.startswith(prefix):
                            brand = brand[len(prefix) :].strip() or "NovaCart Basics"
                    brand = strip_non_english_noise(brand) or "NovaCart Basics"

                    color_group = _pick_color(d.get("color"))
                    bullets = _pick_en_bullets(d.get("bullet_point"), limit=4)
                    material = _pick_en_value(d.get("material"))
                    style = _pick_en_value(d.get("style"))

                    l1_id, l2_id, _ = ABO_TYPE_MAP[matched_pt]
                    # Smart reclassification: beauty/grooming items under HEALTH_PERSONAL_CARE / ABIS_DRUGSTORE -> L1 70
                    if matched_pt in ("HEALTH_PERSONAL_CARE", "ABIS_DRUGSTORE") and BEAUTY_KEYWORD_RE.search(title):
                        l1_id, l2_id = 70, 7002

                    is_demo_priority = bool(DEMO_PRIORITY_RE.search(title))

                    seen_images.add(img_id)
                    seen_titles.add(title_key)
                    pools[l1_id][matched_pt].append(
                        {
                            "abo_item_id": str(d.get("item_id", "")),
                            "main_image_id": str(img_id),
                            "image_rel_path": rel_path,
                            "image_width": w,
                            "image_height": h,
                            "abo_product_type": matched_pt,
                            "l1_category_id": l1_id,
                            "l2_category_id": l2_id,
                            "title": title,
                            "brand_name": brand,
                            "color_group": color_group,
                            "bullets": bullets,
                            "material": material,
                            "style": style,
                            "is_demo_priority": is_demo_priority,
                        }
                    )

    rng = random.Random(SEED)
    ordered_pools: dict[int, list[dict[str, Any]]] = {}
    for l1_id in sorted(L1_CATEGORIES):
        by_pt = pools[l1_id]
        priority_l1: list[dict[str, Any]] = []
        selected_l1: list[dict[str, Any]] = []
        overflow_l1: list[dict[str, Any]] = []

        for pt, items in sorted(by_pt.items()):
            rng.shuffle(items)
            # Prioritize demo-relevant items first, then items with explicit color & higher resolution
            items.sort(
                key=lambda x: (
                    0 if x["is_demo_priority"] else 1,
                    0 if x["color_group"] else 1,
                    0 if x["bullets"] else 1,
                    -min(x["image_width"], x["image_height"]),
                )
            )
            cap = ABO_TYPE_MAP.get(pt, (l1_id, l1_id * 100 + 1, 100))[2]
            prio = [x for x in items[:cap] if x["is_demo_priority"]]
            rest_cap = [x for x in items[:cap] if not x["is_demo_priority"]]
            priority_l1.extend(prio)
            selected_l1.extend(rest_cap)
            overflow_l1.extend(items[cap:])

        rng.shuffle(selected_l1)
        rng.shuffle(overflow_l1)
        ordered_pools[l1_id] = priority_l1 + selected_l1 + overflow_l1
        print(
            f"  L1 {l1_id} ({L1_CATEGORIES[l1_id]['name']:24s}): "
            f"target={L1_CATEGORIES[l1_id]['abo_target']:4d}, "
            f"priority={len(priority_l1):3d}, primary={len(priority_l1) + len(selected_l1):4d}, "
            f"total_pool={len(ordered_pools[l1_id]):5d}"
        )

    return ordered_pools


async def _fetch_or_reuse_image(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    item: dict[str, Any],
    reusable_images: dict[str, Path],
) -> bytes | None:
    img_id = item["main_image_id"]
    cached_src = reusable_images.get(img_id)
    if cached_src and cached_src.exists():
        raw = cached_src.read_bytes()
        if len(raw) > 500:
            return raw

    rel_path = item["image_rel_path"]
    urls = [
        f"{ABO_BASE_URL}/images/small/{rel_path}",
        f"{ABO_BASE_URL}/images/original/{rel_path}",
    ]
    async with sem:
        for url in urls:
            for attempt in range(3):
                try:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=25)) as resp:
                        if resp.status == 200:
                            raw = await resp.read()
                            if len(raw) > 500:
                                return standardize_to_512_jpeg(raw, quality=88)
                        elif resp.status == 404:
                            break
                except Exception:
                    await asyncio.sleep(0.4 * (attempt + 1))
    return None


async def download_stratified_9800(
    ordered_pools: dict[int, list[dict[str, Any]]],
    reusable_images: dict[str, Path],
    bucket_name: str,
    workers: int = 50,
) -> list[dict[str, Any]]:
    """Download & standardize exact 9,800 real ABO 512x512 studio JPEGs across 8 L1 categories."""
    IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(workers)
    connector = aiohttp.TCPConnector(limit=workers + 16, ttl_dns_cache=300)
    final_items: list[dict[str, Any]] = []
    next_pid = 100001
    reused_count = 0
    downloaded_count = 0

    async with aiohttp.ClientSession(connector=connector) as session:
        for l1_id in sorted(L1_CATEGORIES):
            target = L1_CATEGORIES[l1_id]["abo_target"]
            pool = ordered_pools[l1_id]
            picked: list[dict[str, Any]] = []
            cursor = 0

            pbar = tqdm(
                total=target,
                desc=f"ABO L1={l1_id} ({L1_CATEGORIES[l1_id]['name'][:18]})",
                unit="img",
            )
            while len(picked) < target and cursor < len(pool):
                need = target - len(picked)
                batch_size = min(max(need + 12, 80), len(pool) - cursor)
                batch = pool[cursor : cursor + batch_size]
                cursor += batch_size

                results = await asyncio.gather(
                    *[_fetch_or_reuse_image(session, sem, it, reusable_images) for it in batch]
                )
                for it, jpg_bytes in zip(batch, results):
                    if jpg_bytes is None:
                        continue
                    if len(picked) >= target:
                        break
                    if it["main_image_id"] in reusable_images:
                        reused_count += 1
                    else:
                        downloaded_count += 1
                    pid = next_pid
                    next_pid += 1
                    local_path = IMG_CACHE_DIR / f"{pid}.jpg"
                    local_path.write_bytes(jpg_bytes)
                    rec = dict(it)
                    rec["product_id"] = pid
                    rec["sku_code"] = f"ABO-{it['abo_item_id']}"
                    rec["local_image_path"] = str(local_path)
                    rec["image_gcs_uri"] = f"gs://{bucket_name}/catalog-images/{pid}.jpg"
                    picked.append(rec)
                    pbar.update(1)
            pbar.close()

            if len(picked) != target:
                raise RuntimeError(
                    f"Failed to acquire exact {target} real ABO images for L1 {l1_id}; got {len(picked)}"
                )
            final_items.extend(picked)

    print(f"ABO images complete: {len(final_items):,} total ({reused_count:,} reused from cache, {downloaded_count:,} downloaded from S3)")
    return final_items


def _infer_color_from_image(img_path: Path) -> str:
    """Infer canonical color_group from non-white foreground pixels of a studio JPEG."""
    with Image.open(img_path) as im:
        small = im.convert("RGB").resize((64, 64))
        arr = np.asarray(small, dtype=np.float32) / 255.0

    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = np.where(mx > 1e-5, (mx - mn) / np.maximum(mx, 1e-5), 0.0)
    fg = ~((mx > 0.92) & (sat < 0.08))
    if fg.sum() < 25:
        return "white"

    mr, mg, mb = float(np.median(r[fg])), float(np.median(g[fg])), float(np.median(b[fg]))
    h, s, v = colorsys.rgb_to_hsv(mr, mg, mb)
    h_deg = h * 360.0

    if v < 0.24:
        return "black"
    if s < 0.14:
        if v > 0.80:
            return "white"
        if v > 0.58:
            return "silver"
        return "gray"
    if 15 <= h_deg < 48:
        if v < 0.55:
            return "brown"
        if s < 0.38:
            return "beige"
        return "yellow"
    if 48 <= h_deg < 75:
        return "yellow"
    if 75 <= h_deg < 165:
        return "green"
    if 165 <= h_deg < 255:
        return "blue"
    if 255 <= h_deg < 310:
        return "purple"
    if 310 <= h_deg < 345:
        return "pink"
    if s < 0.45 and v > 0.65:
        return "pink"
    return "red"


def _build_abo_description_and_highlights(it: dict[str, Any]) -> tuple[str, list[str]]:
    bullets = [strip_non_english_noise(b) for b in (it.get("bullets") or []) if b]
    l2_name = L2_CATEGORIES[int(it["l2_category_id"])]["name"]
    material = strip_non_english_noise(it.get("material") or "")
    style = strip_non_english_noise(it.get("style") or "")

    highlights: list[str] = []
    for b in bullets[:3]:
        short_b = b if len(b) <= 64 else b[:61].rsplit(" ", 1)[0].rstrip(",;:") + "..."
        if short_b:
            highlights.append(short_b)
    if material and len(highlights) < 3:
        highlights.append(f"Material: {material[:36]}")
    if style and len(highlights) < 3:
        highlights.append(f"Style: {style[:36]}")
    if not highlights:
        highlights = [
            f"Brand: {it['brand_name']}",
            l2_name.split("&")[0].strip(),
            "Studio verified quality",
        ]

    if bullets:
        desc = " ".join(bullets[:2])
        if len(desc) > 360:
            desc = desc[:357].rsplit(" ", 1)[0] + "..."
    else:
        extras = []
        if material:
            extras.append(f"crafted with {material}")
        if style:
            extras.append(f"in {style} style")
        extra_str = (" " + ", ".join(extras)) if extras else ""
        desc = (
            f"{it['title']} by {it['brand_name']}{extra_str}. "
            f"Part of our {l2_name} catalog with verified studio photography and fast US shipping."
        )
    return strip_non_english_noise(desc), [strip_non_english_noise(h) for h in highlights[:4]]


def build_brand_dictionary(all_skus: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Assign deterministic brand_id and English aliases across all 10,000 SKUs."""
    canonical_brands: dict[str, str] = {}
    for sku in sorted(all_skus, key=lambda x: (0 if x["is_hero"] else 1, x["product_id"])):
        raw = re.sub(r"\s+", " ", strip_non_english_noise(str(sku["brand_name"]))).strip() or "NovaCart Select"
        key = normalize_nfkc(raw)
        if key not in canonical_brands:
            canonical_brands[key] = raw
        sku["brand_name"] = canonical_brands[key]

    brand_names = sorted(canonical_brands.values(), key=lambda x: normalize_nfkc(x))
    brand_to_id: dict[str, int] = {}
    brand_rows: list[dict[str, Any]] = []
    for idx, bname in enumerate(brand_names, start=1):
        brand_to_id[bname] = idx
        aliases = {normalize_nfkc(bname)}
        if bname in KNOWN_BRAND_ALIASES:
            for al in KNOWN_BRAND_ALIASES[bname]:
                aliases.add(normalize_nfkc(al))
        brand_rows.append(
            {
                "brand_id": idx,
                "brand_name": bname,
                "aliases": sorted(aliases),
            }
        )
    return brand_rows, brand_to_id


def compute_business_signals(all_skus: list[dict[str, Any]]) -> None:
    """Compute category-normalized sales_norm, Bayesian rating_norm, cvr_norm, and biz_score."""
    sales_by_l1: dict[int, list[int]] = collections.defaultdict(list)
    for sku in all_skus:
        sales_by_l1[int(sku["l1_category_id"])].append(int(sku["sales_30d"]))

    p99_by_l1: dict[int, float] = {}
    for l1_id, vals in sorted(sales_by_l1.items()):
        p99_by_l1[l1_id] = max(float(np.percentile(vals, 99)), 10.0)
        print(
            f"  L1 {l1_id} ({L1_CATEGORIES[l1_id]['name']:24s}): "
            f"n={len(vals):4d}, max_sales={max(vals):6d}, p99_sales={p99_by_l1[l1_id]:6.1f}"
        )

    m_prior = 30.0
    c_mean = 4.35
    rng = random.Random(SEED + 99)

    for sku in all_skus:
        l1_id = int(sku["l1_category_id"])
        s30 = int(sku["sales_30d"])
        denom = math.log1p(p99_by_l1[l1_id])
        sales_norm = min(1.0, math.log1p(s30) / denom) if denom > 0 else 0.0

        r_avg = float(sku["rating_avg"])
        r_cnt = int(sku["rating_count"])
        bayes_r = (r_cnt * r_avg + m_prior * c_mean) / (r_cnt + m_prior)
        rating_norm = max(0.0, min(1.0, (bayes_r - 3.0) / 2.0))

        pid = int(sku["product_id"])
        if pid == 9810901:
            cvr_norm = 0.88
        elif pid == 9810902:
            cvr_norm = 0.25
        elif pid in (9840991, 9840992):
            cvr_norm = 0.96
        else:
            cvr_norm = max(
                0.10,
                min(0.95, 0.45 * sales_norm + 0.35 * rating_norm + rng.uniform(-0.08, 0.12)),
            )

        biz_score = max(0.0, min(1.0, 0.50 * sales_norm + 0.30 * rating_norm + 0.20 * cvr_norm))
        sku["sales_norm"] = round(float(sales_norm), 6)
        sku["rating_norm"] = round(float(rating_norm), 6)
        sku["cvr_norm"] = round(float(cvr_norm), 6)
        sku["biz_score"] = round(float(biz_score), 6)

    by_id = {int(s["product_id"]): s for s in all_skus}
    s_sony = by_id[9810901]
    s_new = by_id[9810902]
    s_tissue = by_id[9840991]
    assert s_sony["rating_norm"] > s_new["rating_norm"], "Bayesian check failed!"
    assert s_sony["biz_score"] > s_new["biz_score"], "Sony vs SoundCore biz_score check failed!"
    assert s_tissue["sales_norm"] >= 0.999, f"Tissue decoy sales_norm expected 1.0, got {s_tissue['sales_norm']}"
    print(
        f"  Bayesian Proof PASS: Sony 4.8*(620) rating_norm={s_sony['rating_norm']:.4f} "
        f"(biz={s_sony['biz_score']:.4f}) > SoundCore 5.0*(1) rating_norm={s_new['rating_norm']:.4f} "
        f"(biz={s_new['biz_score']:.4f})"
    )


def upload_assets_to_gcs(
    catalog: list[dict[str, Any]],
    project_id: str,
    bucket_name: str,
    upload_workers: int = 32,
) -> dict[str, int]:
    """Upload all 10,000 catalog 512x512 JPEGs and 6 query photos to private GCS (resumable)."""
    creds = get_adc_credentials(project_id)
    client = storage.Client(project=project_id, credentials=creds)
    bucket = client.bucket(bucket_name)
    if not bucket.exists():
        raise RuntimeError(f"GCS bucket gs://{bucket_name} does not exist yet!")

    existing = {b.name for b in client.list_blobs(bucket_name, prefix="catalog-images/")}
    to_upload = [
        sku for sku in catalog if f"catalog-images/{sku['product_id']}.jpg" not in existing
    ]
    print(
        f"GCS catalog-images sync: {len(catalog) - len(to_upload):,} already present, "
        f"{len(to_upload):,} to upload..."
    )

    def _upload_one(sku: dict[str, Any]) -> None:
        blob_name = f"catalog-images/{sku['product_id']}.jpg"
        blob = bucket.blob(blob_name)
        blob.cache_control = "public, max-age=86400"
        blob.upload_from_filename(sku["local_image_path"], content_type="image/jpeg")

    if to_upload:
        with ThreadPoolExecutor(max_workers=upload_workers) as ex:
            list(
                tqdm(
                    ex.map(_upload_one, to_upload),
                    total=len(to_upload),
                    desc="Uploading 10k JPEGs to GCS",
                    unit="img",
                )
            )

    qp_files = sorted(QUERY_PHOTO_DIR.glob("*.jpg"))
    for pf in qp_files:
        blob = bucket.blob(f"demo-query-photos/{pf.name}")
        blob.cache_control = "public, max-age=86400"
        blob.upload_from_filename(str(pf), content_type="image/jpeg")
    print(f"Uploaded {len(qp_files)} preset query photos to gs://{bucket_name}/demo-query-photos/")

    return {
        "catalog_images_total": len(catalog),
        "catalog_images_uploaded": len(to_upload),
        "catalog_images_skipped": len(catalog) - len(to_upload),
        "query_photos_uploaded": len(qp_files),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Curate 10,000 English USD SKUs (200 Hero + 9,800 ABO) and 512x512 studio JPEGs."
    )
    parser.add_argument(
        "--source-cache-dir",
        type=Path,
        default=Path(os.environ["SOURCE_CACHE_DIR"]) if os.environ.get("SOURCE_CACHE_DIR") else None,
        help="Optional existing cache directory containing hero_catalog_200.json, images/, and query_photos/.",
    )
    parser.add_argument(
        "--abo-dir",
        type=Path,
        default=Path(os.environ.get("ABO_DIR", str(DEFAULT_ABO_DIR))),
        help="Directory holding abo-listings.tar & images.csv.gz (downloaded if absent).",
    )
    parser.add_argument("--project-id", default=PROJECT_ID, help="GCP project ID (env: GCP_PROJECT_ID).")
    parser.add_argument("--bucket-name", default=GCS_BUCKET_NAME, help="GCS assets bucket (env: GCS_BUCKET_NAME).")
    parser.add_argument("--workers", type=int, default=50, help="Concurrent async image download workers (default: 50).")
    parser.add_argument("--upload-gcs", action="store_true", help="Upload 10,000 JPEGs & 6 query photos to GCS.")
    parser.add_argument("--force-rebuild", action="store_true", help="Force rebuilding ABO selection even if cached.")
    args = parser.parse_args()

    bucket_name = (
        args.bucket_name
        or (f"{args.project_id}-novacart-express-assets" if args.project_id else "novacart-express-assets")
    )

    print("=== Step 1: Migrating 200 English Hero SKUs + 512x512 JPEGs + 6 Query Photos ===")
    hero_items = migrate_hero_200(args.source_cache_dir, bucket_name)
    print(f"  Migrated {len(hero_items)} English USD Hero SKUs.")

    print("\n=== Step 2: Stratifying & Downloading 9,800 Real ABO Studio SKUs ===")
    if OUT_ABO_JSON.exists() and not args.force_rebuild:
        abo_raw = json.loads(OUT_ABO_JSON.read_text(encoding="utf-8"))
        if len(abo_raw) == 9800 and all(Path(it["local_image_path"]).exists() for it in abo_raw):
            print(f"  Resuming from cached {OUT_ABO_JSON} ({len(abo_raw):,} ABO items).")
            for it in abo_raw:
                it["image_gcs_uri"] = f"gs://{bucket_name}/catalog-images/{it['product_id']}.jpg"
        else:
            abo_raw = None
    else:
        abo_raw = None

    if abo_raw is None:
        tar_path, csv_path = _ensure_abo_archives(args.abo_dir)
        print("  Loading ABO images.csv.gz index...")
        image_index = _load_image_index(csv_path)
        print(f"  Loaded {len(image_index):,} ABO image metadata entries.")
        reusable = _build_reusable_image_map(args.source_cache_dir)
        print(f"  Indexed {len(reusable):,} reusable local 512x512 ABO images from source cache.")
        ordered_pools = collect_abo_candidates(tar_path, image_index)
        abo_raw = asyncio.run(
            download_stratified_9800(ordered_pools, reusable, bucket_name, workers=args.workers)
        )
        # Ensure unique sku_codes across all 9,800 ABO SKUs
        seen_skus = {h["sku_code"] for h in hero_items}
        for it in abo_raw:
            if it["sku_code"] in seen_skus:
                it["sku_code"] = f"ABO-{it['product_id']}"
            seen_skus.add(it["sku_code"])
        OUT_ABO_JSON.write_text(json.dumps(abo_raw, ensure_ascii=True, indent=2), encoding="utf-8")
        print(f"  Saved {len(abo_raw):,} ABO records -> {OUT_ABO_JSON}")

    print("\n=== Step 3: Enriching 9,800 ABO + 200 Hero = 10,000 Pure-English USD SKUs ===")
    rng = random.Random(SEED)
    merged_skus: list[dict[str, Any]] = []

    for it in tqdm(abo_raw, desc="Building 9,800 ABO catalog rows", unit="sku"):
        pid = int(it["product_id"])
        l1 = int(it["l1_category_id"])
        l2 = int(it["l2_category_id"])
        pt = str(it["abo_product_type"])

        desc, highlights = _build_abo_description_and_highlights(it)
        lo_p, hi_p = PT_USD_PRICE_RANGES.get(pt, L1_USD_PRICE_RANGES[l1])
        # Skew slightly toward affordable mid-tier retail prices (log-uniform feel)
        price_usd = _snap_usd_price(lo_p + (hi_p - lo_p) * (rng.random() ** 1.35), lo_p, hi_p)
        orig_usd = _snap_usd_price(price_usd * rng.uniform(1.12, 1.32), price_usd + 3.0, hi_p * 1.45)

        if pt in CONSUMABLE_TYPES and rng.random() < 0.45:
            color_group = None
        else:
            color_group = normalize_color(it.get("color_group"))
            if color_group is None:
                color_group = _infer_color_from_image(Path(it["local_image_path"]))

        # ~62% Express Delivery so broad queries trigger 1,000+ capped counts cleanly
        fulfillment_tags: list[str] = []
        if rng.random() < 0.62:
            fulfillment_tags.append("Express Delivery")
        if rng.random() < 0.18:
            fulfillment_tags.append("Official Store")

        sales_30d = int(min(2400, max(4, round(rng.paretovariate(1.65) * 26))))
        rating_count = int(min(1100, max(3, round(sales_30d * rng.uniform(0.22, 0.72)))))
        rating_avg = round(min(5.0, max(3.8, rng.gauss(4.52, 0.27))), 1)

        roll = rng.random()
        if roll < 0.955:
            stock_qty = rng.randint(12, 220)
            stock_status = "IN_STOCK"
            stock_factor = 1.0
        elif roll < 0.99:
            stock_qty = rng.randint(1, 6)
            stock_status = "LOW_STOCK"
            stock_factor = 0.85
        else:
            stock_qty = 0
            stock_status = "OUT_OF_STOCK"
            stock_factor = 0.20

        promo_badge = None
        flash_sale_flag = False
        if stock_status == "IN_STOCK":
            if sales_30d >= 520:
                promo_badge = "Best Seller"
            elif rng.random() < 0.08:
                promo_badge = "Flash Sale"
                flash_sale_flag = True
            elif "Express Delivery" in fulfillment_tags and rng.random() < 0.30:
                promo_badge = "Express Delivery"

        merged_skus.append(
            {
                "product_id": pid,
                "sku_code": str(it["sku_code"]),
                "l1_category_id": l1,
                "l2_category_id": l2,
                "brand_name": str(it["brand_name"]),
                "title": str(it["title"]),
                "description": desc,
                "highlights": highlights,
                "specs_json": {
                    "source": "abo",
                    "abo_item_id": it["abo_item_id"],
                    "abo_product_type": pt,
                    "l1_name": L1_CATEGORIES[l1]["name"],
                    "l2_name": L2_CATEGORIES[l2]["name"],
                    "material": it.get("material") or None,
                    "style": it.get("style") or None,
                    "highlights": highlights,
                },
                "color_group": color_group,
                "fulfillment_tags": fulfillment_tags,
                "price_usd": round(float(price_usd), 2),
                "original_price_usd": round(float(orig_usd), 2),
                "promo_badge": promo_badge,
                "stock_qty": stock_qty,
                "stock_status": stock_status,
                "stock_factor": stock_factor,
                "sales_30d": sales_30d,
                "rating_avg": rating_avg,
                "rating_count": rating_count,
                "flash_sale_flag": flash_sale_flag,
                "is_hero": False,
                "suppress_synonyms": False,
                "local_image_path": it["local_image_path"],
                "image_gcs_uri": it["image_gcs_uri"],
            }
        )

    for h in hero_items:
        merged_skus.append(
            {
                "product_id": int(h["product_id"]),
                "sku_code": str(h["sku_code"]),
                "l1_category_id": int(h["l1_category_id"]),
                "l2_category_id": int(h["l2_category_id"]),
                "brand_name": str(h["brand_name"]),
                "title": str(h["title"]),
                "description": str(h["description"]),
                "highlights": list(h["highlights"]),
                "specs_json": {
                    "source": "novacart_hero",
                    "cir_family": h.get("cir_family"),
                    "l1_name": L1_CATEGORIES[int(h["l1_category_id"])]["name"],
                    "l2_name": L2_CATEGORIES[int(h["l2_category_id"])]["name"],
                    "highlights": list(h["highlights"]),
                },
                "color_group": h.get("color_group"),
                "fulfillment_tags": list(h["fulfillment_tags"]),
                "price_usd": round(float(h["price_usd"]), 2),
                "original_price_usd": round(float(h["original_price_usd"]), 2),
                "promo_badge": h.get("promo_badge"),
                "stock_qty": int(h["stock_qty"]),
                "stock_status": str(h["stock_status"]),
                "stock_factor": float(h["stock_factor"]),
                "sales_30d": int(h["sales_30d"]),
                "rating_avg": float(h["rating_avg"]),
                "rating_count": int(h["rating_count"]),
                "flash_sale_flag": bool(h["flash_sale_flag"]),
                "is_hero": True,
                "suppress_synonyms": bool(h.get("suppress_synonyms", False)),
                "local_image_path": str(h["local_image_path"]),
                "image_gcs_uri": str(h["image_gcs_uri"]),
            }
        )

    assert len(merged_skus) == 10000, f"Expected exactly 10,000 SKUs, got {len(merged_skus)}"

    brand_rows, brand_to_id = build_brand_dictionary(merged_skus)
    brand_alias_map = {r["brand_name"]: r["aliases"] for r in brand_rows}

    print("\n=== Step 4: Computing Category-Normalized Signals & Bayesian Ratings ===")
    compute_business_signals(merged_skus)

    for sku in merged_skus:
        sku["brand_id"] = brand_to_id[sku["brand_name"]]
        specs_short = format_specs_short(
            title=sku["title"],
            brand_name=sku["brand_name"],
            color_group=sku["color_group"],
            highlights=sku["highlights"],
        )
        sku["specs_short"] = specs_short
        sku["search_text_nfkc"] = build_search_text_nfkc(
            sku_code=sku["sku_code"],
            product_id=sku["product_id"],
            title=sku["title"],
            brand_name=sku["brand_name"],
            l1_category_id=sku["l1_category_id"],
            l2_category_id=sku["l2_category_id"],
            color_group=sku["color_group"],
            specs_short=specs_short,
            fulfillment_tags=sku["fulfillment_tags"],
            stock_status=sku["stock_status"],
            extra_aliases=brand_alias_map.get(sku["brand_name"], ()),
            suppress_synonyms=sku["suppress_synonyms"],
        )
        mm_text = build_multimodal_embed_text(
            title=sku["title"],
            brand_name=sku["brand_name"],
            color_group=sku["color_group"],
            specs_short=specs_short,
        )
        sku["multimodal_embed_text"] = mm_text
        sku["content_hash"] = sha256_hex(
            f"{sku['sku_code']}|{sku['title']}|{sku['description']}|{specs_short}|{sku['color_group']}"
        )
        sku["vector_hash"] = sha256_hex(f"{sku['image_gcs_uri']}|{mm_text}")

    # Strict Quality Audits (Zero CJK, Exact 10,000 SKUs, Exact L1 distribution, Valid 512x512 JPEGs)
    print("\n=== Step 5: Auditing 10,000 English SKUs & 10,000 512x512 JPEGs ===")
    cjk_violations = []
    for sku in merged_skus:
        for field in ("title", "description", "brand_name", "specs_short", "search_text_nfkc", "multimodal_embed_text", "promo_badge"):
            if contains_cjk(sku.get(field)):
                cjk_violations.append((sku["product_id"], field, str(sku.get(field))[:60]))
        for tag in sku["fulfillment_tags"]:
            if contains_cjk(tag):
                cjk_violations.append((sku["product_id"], "fulfillment_tags", tag))
    assert not cjk_violations, f"CJK characters found in English catalog: {cjk_violations[:10]}"

    for br in brand_rows:
        assert not contains_cjk(br["brand_name"]), f"CJK brand: {br}"
        for al in br["aliases"]:
            assert not contains_cjk(al), f"CJK alias: {br}"

    by_l1 = collections.Counter(int(s["l1_category_id"]) for s in merged_skus)
    for l1_id, meta in L1_CATEGORIES.items():
        assert by_l1[l1_id] == meta["target"], f"L1 {l1_id} expected {meta['target']}, got {by_l1[l1_id]}"

    # Verify all 10,000 JPEGs exist and are valid 512x512 RGB
    bad_imgs = []
    for sku in tqdm(merged_skus, desc="Verifying 10,000 512x512 JPEGs", unit="img"):
        p = Path(sku["local_image_path"])
        if not p.exists():
            bad_imgs.append((sku["product_id"], "missing"))
            continue
        try:
            with Image.open(p) as im:
                if im.size != (512, 512) or im.mode != "RGB":
                    bad_imgs.append((sku["product_id"], f"{im.size}/{im.mode}"))
        except Exception as e:
            bad_imgs.append((sku["product_id"], str(e)))
    assert not bad_imgs, f"Invalid 512x512 JPEGs found: {bad_imgs[:10]}"

    express_cnt = sum(1 for s in merged_skus if "Express Delivery" in s["fulfillment_tags"])
    null_color_cnt = sum(1 for s in merged_skus if s["color_group"] is None)
    assert express_cnt >= 5500, f"Expected >= 5,500 Express Delivery SKUs, got {express_cnt}"

    OUT_CATALOG_JSON.write_text(json.dumps(merged_skus, ensure_ascii=True, indent=2), encoding="utf-8")
    OUT_BRANDS_JSON.write_text(json.dumps(brand_rows, ensure_ascii=True, indent=2), encoding="utf-8")

    print("\n=== 10,000-SKU English Catalog Curation & Audit PASS ===")
    print(f"  Total SKUs            : {len(merged_skus):,} (9,800 ABO + 200 Hero)")
    print(f"  Total Brands          : {len(brand_rows):,}")
    print(f"  CJK Violations        : 0")
    print(f"  Valid 512x512 JPEGs   : 10,000")
    print(f"  Query Photos          : {len(list(QUERY_PHOTO_DIR.glob('*.jpg')))}")
    print(f"  Express Delivery SKUs : {express_cnt:,} ({100.0 * express_cnt / len(merged_skus):.1f}%)")
    print(f"  NULL color_group SKUs : {null_color_cnt:,} ({100.0 * null_color_cnt / len(merged_skus):.1f}%)")
    print(f"  L1 Distribution       : {dict(sorted(by_l1.items()))}")

    if args.upload_gcs:
        if not args.project_id:
            raise SystemExit("--upload-gcs requires --project-id or GCP_PROJECT_ID")
        print(f"\n=== Step 6: Uploading 10,000 Images & 6 Query Photos to gs://{bucket_name}/ ===")
        stats = upload_assets_to_gcs(merged_skus, args.project_id, bucket_name)
        print("  GCS Upload Stats:", stats)


if __name__ == "__main__":
    main()
