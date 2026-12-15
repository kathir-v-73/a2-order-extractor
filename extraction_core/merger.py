"""Cross-image deterministic merger with unit conversion, group tagging, and reconciliation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from extraction_core.nlp import (
    MASS_TO_GRAMS,
    LENGTH_TO_METERS,
    canonical_base_unit,
    convert_unit_value,
    normalize_alias_key,
)
from extraction_core.profile import ProjectProfile
from extraction_core.schemas import ExtractedLineSchema


class MergeReconciliationError(RuntimeError):
    """Raised if merged sum(quantity) does not reconcile with source rows."""


@dataclass
class SourceLineRef:
    """Audit link back to the original extracted line and image."""

    extracted_line_id: int | None
    image_id: int | None
    image_name: str
    line_no: int
    line: ExtractedLineSchema
    catalogue_item_id: int | None = None
    suggested_catalogue_item_id: int | None = None
    match_method: str = "none"
    match_score: float = 0.0


@dataclass
class MergedOrderRow:
    """Final merged/grouped row ready for Review UI and export."""

    row_order: int
    line: ExtractedLineSchema
    catalogue_item_id: int | None = None
    suggested_catalogue_item_id: int | None = None
    match_method: str = "none"
    match_score: float = 0.0
    group_id: str | None = None
    merged_from: int = 1
    sources: list[SourceLineRef] = field(default_factory=list)
    possible_duplicate_of: int | None = None


def _get_field_val(src: SourceLineRef, field_name: str) -> Any:
    ln = src.line
    if field_name == "catalogue_item_id_or_name_en":
        if src.catalogue_item_id is not None:
            return f"cat:{src.catalogue_item_id}"
        return f"name:{normalize_alias_key(ln.name_en or ln.product_name or ln.raw_line_text)}"
    if field_name == "product_name":
        if src.catalogue_item_id is not None:
            return f"cat:{src.catalogue_item_id}"
        return normalize_alias_key(ln.product_name or ln.name_en or ln.raw_line_text)
    if field_name == "unit":
        return canonical_base_unit(ln.unit)
    val = getattr(ln, field_name, None)
    if isinstance(val, str):
        return normalize_alias_key(val)
    return val


def _product_identity(src: SourceLineRef) -> str:
    if src.catalogue_item_id is not None:
        return f"cat:{src.catalogue_item_id}"
    return normalize_alias_key(src.line.name_en or src.line.product_name or src.line.raw_line_text)


def _converted_qty(src: SourceLineRef, target_unit: str | None) -> float:
    qty = float(src.line.quantity or 0.0)
    if not src.line.unit or not target_unit:
        return qty
    conv, _ = convert_unit_value(qty, src.line.unit, target_unit)
    return conv


def merge_order_lines(
    sources: list[SourceLineRef],
    profile: ProjectProfile,
    bare_number_meaning: str = "ask",
) -> tuple[list[MergedOrderRow], list[dict[str, Any]]]:
    """Merge rows ONLY when every merge_key field is equal (after normalisation & unit conversion).

    Returns (merged_rows, suggestions) where suggestions lists null-vs-value possible duplicates.
    """
    if not sources:
        return [], []

    merge_keys = profile.merge_key or ["product_name", "unit", "unit_price"]
    buckets: dict[tuple[Any, ...], list[SourceLineRef]] = {}
    unmergeable: list[SourceLineRef] = []

    for src in sources:
        # Bare numbers with unresolved meaning must NEVER be auto-merged
        if src.line.bare_number is not None and bare_number_meaning == "ask":
            unmergeable.append(src)
            continue

        key_tuple = tuple(_get_field_val(src, k) for k in merge_keys)
        buckets.setdefault(key_tuple, []).append(src)

    merged_rows: list[MergedOrderRow] = []
    row_idx = 1

    # Helper to compute total quantity per bucket for reconciliation
    expected_bucket_sums: dict[tuple[Any, ...], tuple[float, str | None]] = {}

    for key_tuple, group in buckets.items():
        base_unit = canonical_base_unit(group[0].line.unit)
        # If all units are identical (e.g. 'g' and 'g'), keep that unit; if mixed ('kg' and 'g'), use base_unit ('kg')
        distinct_units = {g.line.unit for g in group if g.line.unit}
        out_unit = next(iter(distinct_units)) if len(distinct_units) == 1 else base_unit

        total_qty = sum(_converted_qty(g, out_unit) for g in group)
        expected_bucket_sums[key_tuple] = (round(total_qty, 6), out_unit)

        rep = group[0]
        cloned_line = rep.line.model_copy(deep=True)
        cloned_line.unit = out_unit
        if any(g.line.quantity is not None for g in group):
            cloned_line.quantity = round(total_qty, 6)
        if cloned_line.quantity is not None and cloned_line.unit_price is not None:
            cloned_line.amount = round(cloned_line.quantity * cloned_line.unit_price, 2)
        if cloned_line.quantity is not None and cloned_line.individual_weight is not None:
            cloned_line.total_weight = round(cloned_line.quantity * cloned_line.individual_weight, 4)

        merged_rows.append(
            MergedOrderRow(
                row_order=row_idx,
                line=cloned_line,
                catalogue_item_id=rep.catalogue_item_id,
                suggested_catalogue_item_id=rep.suggested_catalogue_item_id,
                match_method=rep.match_method,
                match_score=rep.match_score,
                merged_from=len(group),
                sources=list(group),
            )
        )
        row_idx += 1

    for src in unmergeable:
        cloned = src.line.model_copy(deep=True)
        cloned.needs_review = True
        if not cloned.review_reason:
            cloned.review_reason = "Bare number without unit"
        merged_rows.append(
            MergedOrderRow(
                row_order=row_idx,
                line=cloned,
                catalogue_item_id=src.catalogue_item_id,
                suggested_catalogue_item_id=src.suggested_catalogue_item_id,
                match_method=src.match_method,
                match_score=src.match_score,
                merged_from=1,
                sources=[src],
            )
        )
        row_idx += 1

    # Tag rows with same product identity but differing merge_key fields (e.g. different price/grade)
    by_product: dict[str, list[MergedOrderRow]] = {}
    for row in merged_rows:
        ident = _product_identity(row.sources[0])
        by_product.setdefault(ident, []).append(row)

    suggestions: list[dict[str, Any]] = []
    for ident, rows in by_product.items():
        if len(rows) > 1:
            gid = f"grp-{uuid.uuid4().hex[:8]}"
            for r in rows:
                r.group_id = gid

            # Check for null-vs-value differences to emit possible_duplicate suggestions
            for i in range(len(rows)):
                for j in range(i + 1, len(rows)):
                    r1, r2 = rows[i], rows[j]
                    null_vs_filled = False
                    for k in merge_keys:
                        v1 = _get_field_val(r1.sources[0], k)
                        v2 = _get_field_val(r2.sources[0], k)
                        if (v1 is None) != (v2 is None):
                            null_vs_filled = True
                            break
                    if null_vs_filled:
                        suggestions.append(
                            {
                                "type": "possible_duplicate",
                                "row_a": r1.row_order,
                                "row_b": r2.row_order,
                                "product": r1.line.name_en or r1.line.product_name,
                            }
                        )

    # Final reconciliation assert per merge key
    for row in merged_rows:
        if len(row.sources) > 1:
            key_tuple = tuple(_get_field_val(row.sources[0], k) for k in merge_keys)
            exp_qty, _ = expected_bucket_sums[key_tuple]
            actual_qty = round(float(row.line.quantity or 0.0), 6)
            if abs(actual_qty - exp_qty) > 1e-4:
                raise MergeReconciliationError(
                    f"Reconciliation failed for {key_tuple}: merged={actual_qty} != source_sum={exp_qty}"
                )

    return merged_rows, suggestions
