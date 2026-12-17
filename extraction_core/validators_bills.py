"""Deterministic row & document reconciliation validators for SMJ Bills (no LLM calls)."""

from __future__ import annotations

import re
from typing import Iterable

from extraction_core.schemas_bills import BillDocumentResult, BillLine, BillTotals

_SLASH_DEC_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")


def parse_slash_decimal(val: str | float | int | None) -> float | None:
    """Convert handwritten '95/675' -> 95.675 or '1,318' -> 1318.0."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip().replace(",", "")
    if not text:
        return None
    m = _SLASH_DEC_RE.match(text)
    if m:
        return float(f"{m.group(1)}.{m.group(2)}")
    try:
        return float(text)
    except ValueError:
        return None


def normalise_bhav_per_gram(silver_rate: float | None, unit: str | None) -> float | None:
    """Normalise silver rate / BHAV to INR per gram (e.g. 93900 per_kg -> 93.9 per_g)."""
    if silver_rate is None or silver_rate <= 0:
        return None
    if unit == "per_kg" or (unit is None and silver_rate > 5000):
        return round(silver_rate / 1000.0, 4)
    return float(silver_rate)


def _suggest_digit_swap_for_fine(net_wt: float, eff_touch: float, printed_fine: float) -> str | None:
    """If net * eff_touch / 100 != printed_fine, check single-digit swap/drop on fine_wt."""
    expected = round(net_wt * eff_touch / 100.0, 3)
    if abs(expected - printed_fine) <= 0.15:
        return None
    return f"expected fine={expected:.3f} (printed {printed_fine:.3f})"


_RAJESH_ROW_RE = re.compile(
    r"(\d[\d,]*\.?\d*)\s+"        # net_wt
    r"(\d[\d,]*\.?\d*)\s+"        # effective_touch_pct
    r"(\d[\d,]*\.?\d*)\s+"        # touch_pct
    r"(\d[\d,]*\.?\d*)\s+"        # labour_rate
    r"(PCS|GM|KG)\s+"             # labour_basis
    r"(\d[\d,]*\.?\d*)"           # fine_wt
    r"(?:\s+(\d[\d,]*\.?\d*))?"   # labour_amount
    r"(?:\s+(\d+))?\s*$",         # us_code
    re.IGNORECASE,
)


def _backfill_from_raw_row_text(row: BillLine) -> None:
    """Fill missing numeric fields from raw_row_text when anchored by PCS|GM|KG (never overwrites non-null fields)."""
    if not row.raw_row_text:
        return
    if row.net_wt is not None and row.fine_wt is not None and row.labour_amount is not None:
        return
    m = _RAJESH_ROW_RE.search(row.raw_row_text.strip())
    if not m:
        return
    basis_map = {"PCS": "per_pc", "GM": "per_g", "KG": "per_kg"}
    if row.net_wt is None:
        row.net_wt = parse_slash_decimal(m.group(1))
    if row.effective_touch_pct is None:
        row.effective_touch_pct = parse_slash_decimal(m.group(2))
    if row.touch_pct is None:
        row.touch_pct = parse_slash_decimal(m.group(3))
    if row.effective_touch_pct is not None and row.touch_pct is not None and row.wastage_pct is None:
        w = round(row.effective_touch_pct - row.touch_pct, 3)
        if 0 <= w <= 25:
            row.wastage_pct = w
    if row.labour_rate is None:
        row.labour_rate = parse_slash_decimal(m.group(4))
    if row.labour_basis is None:
        row.labour_basis = basis_map.get(m.group(5).upper())  # type: ignore[assignment]
    if row.fine_wt is None:
        row.fine_wt = parse_slash_decimal(m.group(6))
    if row.labour_amount is None and m.group(7):
        row.labour_amount = parse_slash_decimal(m.group(7))
    if row.us_code is None and m.group(8):
        row.us_code = m.group(8)


def validate_bill_row(row: BillLine, silver_rate_per_g: float | None = None) -> BillLine:
    """Validate a single bill line against verified silver-billing identities. Never overwrites printed values."""
    _backfill_from_raw_row_text(row)
    flags: list[str] = list(row.flags)

    def _add_flag(flag: str) -> None:
        if flag not in flags:
            flags.append(flag)

    # 1. Gross - Less ≈ Net (±0.15 g)
    if row.gross_wt is not None and row.less_wt is not None and row.net_wt is not None:
        if abs((row.gross_wt - row.less_wt) - row.net_wt) > 0.15:
            _add_flag("GROSS_LESS_NET_MISMATCH")

    # 2. Net <= Gross sanity
    if row.gross_wt is not None and row.net_wt is not None and row.net_wt > row.gross_wt + 0.15:
        _add_flag("NET_EXCEEDS_GROSS")

    # 3. Touch + Wastage ≈ Effective (±0.015)
    if row.touch_pct is not None and row.wastage_pct is not None and row.effective_touch_pct is not None:
        if abs((row.touch_pct + row.wastage_pct) - row.effective_touch_pct) > 0.015:
            _add_flag("TOUCH_WASTAGE_MISMATCH")

    # 4. Sanity ranges
    if row.touch_pct is not None and not (30.0 <= row.touch_pct <= 100.0):
        _add_flag("TOUCH_OUT_OF_RANGE")
    if row.wastage_pct is not None and not (0.0 <= row.wastage_pct <= 25.0):
        _add_flag("WASTAGE_OUT_OF_RANGE")
    if row.pcs is not None and row.pcs < 0:
        _add_flag("NEGATIVE_PCS")
    if row.metal_rate is not None and row.metal_rate <= 0:
        _add_flag("NON_POSITIVE_RATE")

    # 5. Net * effective_touch / 100 ≈ Fine (±0.15 g or ±0.5%)
    eff = row.effective_touch_pct if row.effective_touch_pct is not None else row.touch_pct
    if row.net_wt is not None and eff is not None and row.fine_wt is not None:
        expected_fine = row.net_wt * eff / 100.0
        tol = max(0.15, abs(expected_fine) * 0.005)
        if abs(expected_fine - row.fine_wt) > tol:
            _add_flag("FINE_WT_MISMATCH")
            if not row.alt_reading:
                row.alt_reading = _suggest_digit_swap_for_fine(row.net_wt, eff, row.fine_wt)

    # 6. Labour check: labour_rate * (net_wt | pcs) ≈ labour_amount (±1 ₹)
    if row.labour_rate is not None and row.labour_amount is not None and row.labour_basis is not None:
        expected_lab = None
        if row.labour_basis == "per_pc" and row.pcs is not None:
            expected_lab = row.labour_rate * row.pcs
        elif row.labour_basis == "per_g" and row.net_wt is not None:
            expected_lab = row.labour_rate * row.net_wt
        elif row.labour_basis == "per_kg" and row.net_wt is not None:
            expected_lab = (row.labour_rate / 1000.0) * row.net_wt
        if expected_lab is not None and abs(expected_lab - row.labour_amount) > 1.5:
            _add_flag("LABOUR_MISMATCH")

    # 7. Amount check: net_wt (or pcs) * metal_rate ≈ amount (±1 ₹)
    if row.metal_rate is not None and row.amount is not None:
        basis_val = row.pcs if (row.unit == "pcs" and row.pcs is not None and row.net_wt is None) else row.net_wt
        if basis_val is not None:
            rate_per_unit = row.metal_rate / 1000.0 if row.metal_rate_unit == "per_kg" else row.metal_rate
            if abs((basis_val * rate_per_unit) - row.amount) > 1.5:
                _add_flag("AMOUNT_MISMATCH")

    # 8. Weight converted to price (when silver_rate_per_g is printed)
    if silver_rate_per_g is not None and row.fine_wt is not None:
        row.fine_value_rs = round(row.fine_wt * silver_rate_per_g, 2)

    if row.has_handwritten_overwrite:
        _add_flag("HANDWRITTEN_OVERWRITE")

    row.flags = flags
    if flags:
        row.needs_review = True
        if not row.review_reason:
            row.review_reason = ", ".join(flags)

    # Calibrate confidence (never 1.0)
    rule_score = 0.97
    if row.has_handwritten_overwrite:
        rule_score -= 0.25
    if flags:
        rule_score -= min(0.40, 0.15 * len(flags))
    if row.alt_reading:
        rule_score -= 0.10
    row.confidence = round(min(float(row.confidence), max(0.05, min(0.99, rule_score))), 3)
    return row


def _sum_opt(values: Iterable[float | int | None]) -> float | None:
    present = [float(v) for v in values if v is not None]
    return round(sum(present), 3) if present else None


def reconcile_bill_document(doc: BillDocumentResult) -> BillDocumentResult:
    """Validate all rows and reconcile Σ rows against printed footer totals."""
    bhav_per_g = normalise_bhav_per_gram(doc.header.silver_rate, doc.header.silver_rate_unit)
    doc.lines = [validate_bill_row(ln, silver_rate_per_g=bhav_per_g) for ln in doc.lines]

    t = doc.totals
    t.item_count_computed = len(doc.lines)
    pcs_sum = _sum_opt(ln.pcs for ln in doc.lines)
    t.total_pcs_computed = int(round(pcs_sum)) if pcs_sum is not None else None
    t.total_gross_wt_computed = _sum_opt(ln.gross_wt for ln in doc.lines)
    t.total_less_wt_computed = _sum_opt(ln.less_wt for ln in doc.lines)
    t.total_net_wt_computed = _sum_opt(ln.net_wt for ln in doc.lines)
    t.total_fine_wt_computed = _sum_opt(ln.fine_wt for ln in doc.lines)
    t.total_labour_computed = _sum_opt(ln.labour_amount for ln in doc.lines)
    t.total_amount_computed = _sum_opt(ln.amount for ln in doc.lines)

    if t.total_pcs is not None and t.total_pcs_computed is not None:
        t.total_pcs_delta = round(t.total_pcs_computed - t.total_pcs, 3)
    if t.total_gross_wt is not None and t.total_gross_wt_computed is not None:
        t.total_gross_wt_delta = round(t.total_gross_wt_computed - t.total_gross_wt, 3)
    if t.total_less_wt is not None and t.total_less_wt_computed is not None:
        t.total_less_wt_delta = round(t.total_less_wt_computed - t.total_less_wt, 3)
    if t.total_net_wt is not None and t.total_net_wt_computed is not None:
        t.total_net_wt_delta = round(t.total_net_wt_computed - t.total_net_wt, 3)
    if t.total_fine_wt is not None and t.total_fine_wt_computed is not None:
        t.total_fine_wt_delta = round(t.total_fine_wt_computed - t.total_fine_wt, 3)
    if t.total_labour is not None and t.total_labour_computed is not None:
        t.total_labour_delta = round(t.total_labour_computed - t.total_labour, 2)
    if t.total_amount is not None and t.total_amount_computed is not None:
        t.total_amount_delta = round(t.total_amount_computed - t.total_amount, 2)

    # Determine reconciliation_status (ok | warn | fail)
    hard_fail = False
    for delta, tol in [
        (t.total_gross_wt_delta, 0.5),
        (t.total_less_wt_delta, 0.5),
        (t.total_net_wt_delta, 0.5),
        (t.total_fine_wt_delta, 0.5),
        (t.total_labour_delta, 2.0),
        (t.total_amount_delta, 2.0),
    ]:
        if delta is not None and abs(delta) > tol:
            hard_fail = True

    if t.item_count is not None and t.item_count_computed is not None and t.item_count != t.item_count_computed:
        hard_fail = True

    any_flagged = any(bool(ln.flags) or ln.needs_review for ln in doc.lines)
    if hard_fail:
        doc.header.reconciliation_status = "fail"
    elif any_flagged or (t.total_pcs_delta is not None and abs(t.total_pcs_delta) > 0):
        doc.header.reconciliation_status = "warn"
    else:
        doc.header.reconciliation_status = "ok"

    if doc.lines:
        doc.header.overall_confidence = round(
            min(0.99, sum(ln.confidence for ln in doc.lines) / len(doc.lines)),
            3,
        )
    return doc
