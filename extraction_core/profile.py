"""ProjectProfile Pydantic v2 model and YAML loader."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator


class FieldSpec(BaseModel):
    """Definition of a single output column in a business profile."""

    key: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    type: Literal["text", "number", "integer", "enum"] = "text"
    required: bool = False
    auto: bool = False
    values: list[str] = Field(default_factory=list)
    formula: str | None = None


class SanityRange(BaseModel):
    """Min/max numeric sanity bounds for a field."""

    min: float | None = None
    max: float | None = None


class ProjectProfile(BaseModel):
    """Business-specific configuration loaded from a YAML profile."""

    name: str = Field(..., min_length=1)
    client_display_name: str = Field(..., min_length=1)
    order_prefix: str = Field(default="A2", min_length=1)
    mode: Literal["order", "document"] = "order"
    merge_enabled: bool = True
    catalogue_matching: bool = True
    default_output_language: Literal["en", "ta", "both"] = "en"
    currency: str = "INR"
    catalogue_file: str | None = None
    extra_aliases_file: str | None = None
    glossary_max_terms: int = Field(default=120, ge=1, le=500)
    pinned_terms: list[str] = Field(default_factory=list)

    fields: list[FieldSpec] = Field(..., min_length=1)
    merge_key: list[str] = Field(default_factory=list)
    sum_fields: list[str] = Field(default_factory=lambda: ["quantity"])
    sanity_ranges: dict[str, SanityRange] = Field(default_factory=dict)

    number_words: dict[str, int | float] = Field(default_factory=dict)
    unit_aliases: dict[str, str] = Field(default_factory=dict)
    purity_aliases: dict[str, str] = Field(default_factory=dict)
    examples: list[str] = Field(default_factory=list)

    @field_validator("fields")
    @classmethod
    def validate_unique_field_keys(cls, v: list[FieldSpec]) -> list[FieldSpec]:
        keys = [f.key for f in v]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate field keys in profile.fields")
        return v

    @property
    def profile_hash(self) -> str:
        """Deterministic SHA-256 hash of the profile configuration."""
        payload = self.model_dump(mode="json")
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def allowed_units(self) -> list[str]:
        """Return enum values for the 'unit' field if defined."""
        for f in self.fields:
            if f.key == "unit" and f.values:
                return list(f.values)
        return []

    def expand_unit_aliases(self) -> dict[str, str]:
        """Expand pipe-delimited unit alias keys into a flat lowercase lookup dict."""
        mapping: dict[str, str] = {}
        for pattern, canonical in self.unit_aliases.items():
            for token in pattern.split("|"):
                cleaned = token.strip().lower()
                if cleaned:
                    mapping[cleaned] = canonical
        return mapping

    def expand_purity_aliases(self) -> dict[str, str]:
        """Expand pipe-delimited purity alias keys into a flat lowercase lookup dict."""
        import unicodedata

        mapping: dict[str, str] = {}
        for pattern, canonical in self.purity_aliases.items():
            for token in pattern.split("|"):
                cleaned = unicodedata.normalize("NFC", token.strip()).lower()
                if cleaned:
                    mapping[cleaned] = canonical
        return mapping


def load_profile(path_or_name: str | Path, profiles_dir: Path | None = None) -> ProjectProfile:
    """Load and validate a ProjectProfile from a YAML file path or profile name."""
    candidate = Path(path_or_name)
    if not candidate.exists():
        base_dir = profiles_dir or Path(__file__).resolve().parent.parent / "profiles"
        name_str = str(path_or_name)
        if not name_str.endswith((".yaml", ".yml")):
            name_str = f"{name_str}.yaml"
        candidate = base_dir / name_str

    if not candidate.exists():
        raise FileNotFoundError(f"Profile not found: {candidate}")

    raw_data: Any = yaml.safe_load(candidate.read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        raise ValueError(f"Profile YAML must be a mapping: {candidate}")
    return ProjectProfile.model_validate(raw_data)
