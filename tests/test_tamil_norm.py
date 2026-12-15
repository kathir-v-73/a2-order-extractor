"""Tests for Tamil Unicode normalisation and alias key normalisation."""

from __future__ import annotations

from extraction_core.nlp import normalize_alias_key, normalize_tamil


def test_tamil_visual_vowel_sign_reordering():
    # Logical order "கொ" (க + ெ + ா) vs visual order "ெகா" (ெ + க + ா)
    logical = "கொலுசு"
    visual = "\u0bc6\u0b95\u0bbeலுசு"
    assert normalize_tamil(visual) == normalize_tamil(logical)


def test_tamil_zero_width_removal():
    with_zw = "தங்க\u200b\u200c\u200d\ufeff மோதிரம்"
    assert normalize_tamil(with_zw) == "தங்க மோதிரம்"


def test_tamil_nfc_equivalence():
    # Decomposed vs composed Tamil vowel signs
    decomposed = "க\u0bc6\u0bbe"
    composed = "க\u0bca"
    assert normalize_tamil(decomposed) == normalize_tamil(composed)


def test_normalize_alias_key():
    assert normalize_alias_key("  Gold Ring! (22K) ") == "gold ring 22k"
    assert normalize_alias_key("\u0bc6\u0b95\u0bbeலுசு  ") == "கொலுசு"
