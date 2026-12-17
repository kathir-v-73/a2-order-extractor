"""Tests for ProjectProfile YAML loading and validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from extraction_core.profile import ProjectProfile, load_profile


def test_load_jewellery_profile():
    profile = load_profile("jewellery")
    assert profile.name == "jewellery"
    assert profile.client_display_name == "SMJ Jewellery"
    assert profile.order_prefix == "SMJ"
    assert profile.default_output_language == "both"
    keys = [f.key for f in profile.fields]
    assert "name_en" in keys
    assert "name_ta" in keys
    assert "name_tanglish" in keys
    assert "total_weight" in keys
    assert "pcs" in profile.allowed_units()
    assert profile.expand_unit_aliases()["jodi"] == "pair"
    assert profile.expand_purity_aliases()["916"] == "22K"
    assert len(profile.profile_hash) == 64


def test_load_dynamic_custom_profile():
    from extraction_core.profile import FieldSpec

    custom = ProjectProfile(
        name="custom_retail",
        client_display_name="Custom Retail Demo",
        default_output_language="en",
        fields=[
            FieldSpec(key="product_name", label="Product Name", type="text", required=True),
            FieldSpec(key="unit", label="Unit", type="enum", values=["pcs", "kg", "g"]),
            FieldSpec(key="quantity", label="Qty", type="number"),
            FieldSpec(key="unit_price", label="Unit Price", type="number"),
        ],
        merge_key=["product_name", "unit", "unit_price"],
        unit_aliases={"கிலோ|kg": "kg"},
    )
    assert custom.name == "custom_retail"
    assert custom.expand_unit_aliases()["கிலோ"] == "kg"


def test_profile_hash_deterministic():
    p1 = load_profile("jewellery")
    p2 = load_profile("jewellery")
    assert p1.profile_hash == p2.profile_hash
    assert p1.profile_hash != load_profile("smj_bills").profile_hash


def test_duplicate_field_keys_rejected():
    with pytest.raises(ValidationError):
        ProjectProfile(
            name="bad",
            client_display_name="Bad",
            fields=[
                {"key": "name", "label": "Name", "type": "text"},
                {"key": "name", "label": "Name 2", "type": "text"},
            ],
        )


def test_missing_profile_raises():
    with pytest.raises(FileNotFoundError):
        load_profile("nonexistent_profile_xyz")
