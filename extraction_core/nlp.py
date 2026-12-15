"""NLP utilities: Tamil Unicode normalisation, language detection, number words, units, and qualifier splitting."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from extraction_core.profile import ProjectProfile

# Zero-width characters often injected by OCR / PDF copy-paste
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")

# Pre-base Tamil vowel signs (ெ U+0BC6, ே U+0BC7, ை U+0BC8) that sometimes arrive
# BEFORE the consonant in visual-order OCR/PDF text (e.g., "ெகா" instead of "கொ").
_TAMIL_PREBASE_SIGNS = "\u0bc6\u0bc7\u0bc8"
_TAMIL_CONSONANTS = (
    "\u0b95\u0b99\u0b9a\u0b9c\u0b9e\u0b9f\u0ba3\u0ba4\u0ba8\u0ba9"
    "\u0baa\u0bae\u0baf\u0bb0\u0bb1\u0bb2\u0bb3\u0bb4\u0bb5\u0bb6"
    "\u0bb7\u0bb8\u0bb9"
)
_TAMIL_VISUAL_ORDER_RE = re.compile(
    rf"(?<![{_TAMIL_CONSONANTS}])([{_TAMIL_PREBASE_SIGNS}])([{_TAMIL_CONSONANTS}])"
)
_MULTI_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s\u0b80-\u0bff]", re.UNICODE)

TANGLISH_CUES = {
    "thanga", "thangam", "velli", "kolusu", "golusu", "mothiram", "modhiram",
    "valayal", "valaiyal", "kammal", "thodu", "maalai", "malai", "kaasu",
    "jodi", "oru", "rendu", "moonu", "naalu", "anju", "aaru", "ezhu", "ettu",
    "ombathu", "pathu", "kappu", "thandai", "vanki", "metti", "thaali",
    "thali", "jimikki", "jhumka", "mookuthi", "ottiyanam", "nethi", "chutti",
    "rakkodi", "haram", "adukku", "kayiru", "kodi", "siluvai", "pavadai",
    "sada", "kal", "kallu", "kuzhanthai", "vaira", "vairam", "mutthu", "muthu",
    "suthiyal", "kuzhai", "kulaai",
}

QUALIFIER_PREFIXES = {
    "silver", "gold", "platinum", "rose gold", "baby", "kids", "child",
    "mens", "gents", "ladies", "bridal", "antique", "temple", "fancy",
    "plain", "sada", "velli", "thanga", "kuzhanthai", "ss", "ms", "gi",
    "upvc", "cpvc", "pvc", "brass", "copper",
}

# Base unit conversion factors (to grams for mass, meters for length)
MASS_TO_GRAMS = {"mg": 0.001, "g": 1.0, "kg": 1000.0}
LENGTH_TO_METERS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "ft": 0.3048, "inch": 0.0254}


def normalize_tamil(text: str) -> str:
    """Normalise Tamil text: strip zero-width chars, fix visual-order vowel signs, apply NFC."""
    if not text:
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    cleaned = _TAMIL_VISUAL_ORDER_RE.sub(r"\2\1", cleaned)
    cleaned = unicodedata.normalize("NFC", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def normalize_alias_key(text: str) -> str:
    """Normalise an alias or product name into a canonical lookup key."""
    cleaned = normalize_tamil(text).lower()
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def detect_language(text: str) -> Literal["en", "ta", "tanglish", "mixed"]:
    """Detect English, Tamil (Unicode U+0B80-0BFF), Tanglish, or Mixed."""
    if not text or not text.strip():
        return "en"
    norm = normalize_tamil(text)
    has_tamil = any("\u0b80" <= ch <= "\u0bff" for ch in norm)
    tokens = set(normalize_alias_key(norm).split())
    has_tanglish = bool(tokens & TANGLISH_CUES)
    has_ascii_words = any(ch.isascii() and ch.isalpha() for ch in norm)

    if has_tamil and has_ascii_words:
        return "mixed"
    if has_tamil:
        return "ta"
    if has_tanglish:
        return "tanglish"
    return "en"


def parse_number_word(token: str, profile: ProjectProfile) -> float | None:
    """Convert a Tamil/Tanglish/English number word or numeric string to float."""
    cleaned = normalize_tamil(token).strip().lower()
    if cleaned in profile.number_words:
        return float(profile.number_words[cleaned])
    try:
        return float(cleaned)
    except ValueError:
        return None


def normalize_unit(unit: str | None, profile: ProjectProfile) -> str | None:
    """Map raw unit string to a canonical profile unit."""
    if not unit:
        return None
    cleaned = normalize_tamil(unit).strip().lower()
    alias_map = profile.expand_unit_aliases()
    if cleaned in alias_map:
        return alias_map[cleaned]
    allowed = profile.allowed_units()
    if cleaned in allowed:
        return cleaned
    return cleaned


def convert_unit_value(value: float, from_unit: str | None, to_unit: str | None) -> tuple[float, str | None]:
    """Convert numeric value between compatible mass (mg/g/kg) or length (mm/cm/m/ft) units."""
    if not from_unit or not to_unit or from_unit == to_unit:
        return value, from_unit
    f_u = from_unit.lower()
    t_u = to_unit.lower()
    if f_u in MASS_TO_GRAMS and t_u in MASS_TO_GRAMS:
        grams = value * MASS_TO_GRAMS[f_u]
        return round(grams / MASS_TO_GRAMS[t_u], 6), t_u
    if f_u in LENGTH_TO_METERS and t_u in LENGTH_TO_METERS:
        meters = value * LENGTH_TO_METERS[f_u]
        return round(meters / LENGTH_TO_METERS[t_u], 6), t_u
    return value, from_unit


def canonical_base_unit(unit: str | None) -> str | None:
    """Return canonical base unit for merging/summing compatible units."""
    if not unit:
        return None
    u = unit.lower()
    if u in MASS_TO_GRAMS:
        return "kg"
    if u in LENGTH_TO_METERS:
        return "m"
    return u


def normalize_purity(purity: str | None, profile: ProjectProfile) -> str | None:
    """Normalise purity string (22K, 24K, 18K, 916, 925, 999) using profile aliases."""
    if not purity:
        return None
    cleaned = normalize_tamil(purity).strip().lower()
    alias_map = profile.expand_purity_aliases()
    if cleaned in alias_map:
        return alias_map[cleaned]
    return purity.strip().upper()


def split_head_and_qualifiers(name: str, profile: ProjectProfile | None = None) -> tuple[str, str | None, str | None]:
    """Split a product phrase into (head_name, qualifier, purity_or_spec) without losing qualifiers.

    Example: 'Silver Anklet' -> ('Anklet', 'Silver', None)
    Example: 'SS Hex Bolt 10mm' -> ('Hex Bolt', 'SS', '10mm')
    """
    cleaned = normalize_tamil(name).strip()
    if not cleaned:
        return "", None, None

    tokens = cleaned.split()
    qualifiers: list[str] = []
    specs: list[str] = []
    head_tokens: list[str] = []

    purity_map = profile.expand_purity_aliases() if profile else {}

    for tok in tokens:
        low = tok.lower()
        if low in QUALIFIER_PREFIXES and not head_tokens:
            qualifiers.append(tok)
        elif low in purity_map:
            specs.append(purity_map[low])
        elif re.match(r"^\d+(\.\d+)?(mm|cm|m|ft|inch|in)$", low):
            specs.append(tok)
        else:
            head_tokens.append(tok)

    head = " ".join(head_tokens) if head_tokens else cleaned
    qual_str = " ".join(qualifiers) if qualifiers else None
    spec_str = " ".join(specs) if specs else None
    return head, qual_str, spec_str
