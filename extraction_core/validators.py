"""Deterministic validation, arithmetic checks, per-line bare-number checks, and confidence calibration."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from extraction_core.nlp import normalize_alias_key, normalize_unit
from extraction_core.profile import ProjectProfile
from extraction_core.schemas import ChunkExtractionResponse, ExtractedLineSchema

_ORPHAN_ARROW_QTY_RE = re.compile(r"^[\s\-–—Ll|>*→↳↪]+\s*(\d+(?:\.\d+)?)\s*\.?$")


def merge_orphan_arrow_quantities(items: list[ExtractedLineSchema]) -> list[ExtractedLineSchema]:
    """Attach orphan arrow/continuation quantity lines (e.g. '-> 10.', 'L> 10') to the previous item."""
    if not items:
        return items
    cleaned: list[ExtractedLineSchema] = []
    for item in items:
        raw = (item.raw_line_text or "").strip()
        m = _ORPHAN_ARROW_QTY_RE.match(raw)
        if m and cleaned:
            qty_val = float(m.group(1))
            prev = cleaned[-1]
            prev.raw_line_text = f"{prev.raw_line_text} {raw}".strip()
            if prev.quantity is None and prev.bare_number is None:
                prev.bare_number = qty_val
                prev.needs_review = True
            elif prev.quantity is None:
                prev.quantity = qty_val
            continue
        cleaned.append(item)
    for idx, it in enumerate(cleaned, start=1):
        it.line_no = idx
    return cleaned


@dataclass
class ValidationReport:
    ok: bool
    line_count_mismatch: bool = False
    low_confidence_indices: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def calibrate_confidence(
    line: ExtractedLineSchema,
    *,
    matched_catalogue: bool = True,
    arithmetic_ok: bool = True,
    sanity_ok: bool = True,
) -> float:
    """Compute calibrated confidence = min(model_confidence, rule_score), never 1.0."""
    rule_score = 0.98
    if not matched_catalogue:
        rule_score -= 0.25
    if line.alt_reading:
        rule_score -= 0.30
    if line.bare_number is not None:
        rule_score -= 0.30
    if not arithmetic_ok:
        rule_score -= 0.35
    if not sanity_ok:
        rule_score -= 0.35
    rule_score = max(0.05, min(0.99, rule_score))
    model_conf = min(0.99, max(0.0, float(line.confidence)))
    return round(min(model_conf, rule_score), 3)


def validate_chunk(chunk: ChunkExtractionResponse, profile: ProjectProfile) -> ValidationReport:
    """Validate chunk extraction loudly: line count, units, arithmetic, sanity ranges, bare numbers, duplicates."""
    errors: list[str] = []
    low_conf: list[int] = []
    mismatch = len(chunk.items) != chunk.lines_detected
    if mismatch:
        errors.append(f"Line count mismatch: detected={chunk.lines_detected}, extracted={len(chunk.items)}")

    allowed_units = set(profile.allowed_units())
    seen_raw: set[str] = set()

    for idx, ln in enumerate(chunk.items):
        arith_ok = True
        sanity_ok = True

        # Normalise unit aliases before checking allowed_units
        if ln.unit:
            ln.unit = normalize_unit(ln.unit, profile)

        # Unit check
        if ln.unit and allowed_units and ln.unit not in allowed_units:
            ln.needs_review = True
            ln.review_reason = ln.review_reason or f"Unknown unit '{ln.unit}'"
            sanity_ok = False

        # Bare number rule (PER LINE)
        if ln.bare_number is not None and ln.quantity is None and ln.unit_price is None:
            ln.needs_review = True
            ln.review_reason = ln.review_reason or "Bare number without unit"

        # Arithmetic check: amount == quantity * unit_price (tolerance 0.01)
        if ln.quantity is not None and ln.unit_price is not None and ln.amount is not None:
            expected = round(ln.quantity * ln.unit_price, 2)
            if abs(ln.amount - expected) > 0.01:
                arith_ok = False
                ln.needs_review = True
                ln.review_reason = ln.review_reason or f"Arithmetic mismatch ({ln.amount} != {expected})"

        # Sanity ranges from profile
        for field_name, bounds in profile.sanity_ranges.items():
            val = getattr(ln, field_name, None)
            if val is not None:
                if bounds.min is not None and val < bounds.min:
                    sanity_ok = False
                    ln.needs_review = True
                    ln.review_reason = ln.review_reason or f"{field_name} below min ({val})"
                if bounds.max is not None and val > bounds.max:
                    sanity_ok = False
                    ln.needs_review = True
                    ln.review_reason = ln.review_reason or f"{field_name} above max ({val})"

        # Duplicate raw_line_text check on page (allowed, but flagged)
        raw_key = normalize_alias_key(ln.raw_line_text)
        if raw_key in seen_raw:
            ln.review_reason = ln.review_reason or "Duplicate raw line on page"
        seen_raw.add(raw_key)

        ln.confidence = calibrate_confidence(
            ln,
            matched_catalogue=True,
            arithmetic_ok=arith_ok,
            sanity_ok=sanity_ok,
        )
        if ln.confidence < 0.6:
            ln.needs_review = True
            low_conf.append(idx)

    # Trigger repair if line count mismatched or >40% of lines are low confidence
    too_many_low = len(chunk.items) > 0 and (len(low_conf) / len(chunk.items)) > 0.40
    ok = not mismatch and not too_many_low
    return ValidationReport(
        ok=ok,
        line_count_mismatch=mismatch,
        low_confidence_indices=low_conf,
        errors=errors,
    )
