"""Pydantic v2 schemas for SMJ Supplier Bills / Estimates / On-Approval Vouchers."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class BillHeader(BaseModel):
    """Document-level header & party metadata."""

    doc_id: str | None = None
    source_images: list[str] = Field(default_factory=list)
    supplier_name: str | None = None
    doc_type: Literal[
        "estimate_slip",
        "bill",
        "on_approval",
        "estimate",
        "issue_voucher",
        "sales_estimate",
    ] | None = None
    doc_no: str | None = None
    serial_no: str | None = None
    cust_code: str | None = None
    doc_date: str | None = None
    date_raw: str | None = None
    doc_time: str | None = None
    party_name: str | None = None
    firm_name: str | None = None
    city: str | None = None
    mobile: str | None = None
    page_count: int | None = None
    silver_rate: float | None = None
    silver_rate_unit: Literal["per_g", "per_kg"] | None = None
    rate_basis_note: str | None = None
    annotations: str | None = None
    overall_confidence: float = Field(default=0.5, ge=0.0, le=0.99)
    reconciliation_status: Literal["ok", "warn", "fail"] = "warn"


class BillLine(BaseModel):
    """Line item schema (Tier 1 + Tier 2 audit + Tier 3 quality)."""

    # Tier 1: weight / price / quantity
    line_no: int = Field(..., ge=1)
    page_no: int | None = 1
    item_code: str | None = None
    item_name: str | None = None
    pcs: int | None = None
    unit: Literal["pcs", "g"] | None = None
    gross_wt: float | None = None
    less_wt: float | None = None
    net_wt: float | None = None
    touch_pct: float | None = None
    wastage_pct: float | None = None
    effective_touch_pct: float | None = None
    fine_wt: float | None = None
    metal_rate: float | None = None
    metal_rate_unit: Literal["per_g", "per_kg"] | None = None
    labour_rate: float | None = None
    labour_basis: Literal["per_pc", "per_g", "per_kg"] | None = None
    labour_amount: float | None = None
    amount: float | None = None
    fine_value_rs: float | None = None  # Computed: fine_wt * silver_rate_per_g

    # Tier 2: audit
    remark: str | None = None
    wt_c: float | None = None
    bag_wt_expr: str | None = None
    us_code: str | None = None
    raw_row_text: str = Field(..., min_length=1)
    annotations: str | None = None
    has_handwritten_overwrite: bool = False
    corrected: str | None = None  # Empty operator-editable column

    # Tier 3: quality
    confidence: float = Field(default=0.5, ge=0.0, le=0.99)
    needs_review: bool = False
    review_reason: str | None = None
    alt_reading: str | None = None
    source_image: str | None = None
    flags: list[str] = Field(default_factory=list)


class BillTotals(BaseModel):
    """Printed footer totals + code-computed counterparts & deltas."""

    item_count: int | None = None
    total_pcs: int | None = None
    total_gross_wt: float | None = None
    total_less_wt: float | None = None
    total_net_wt: float | None = None
    total_fine_wt: float | None = None
    total_labour: float | None = None
    total_amount: float | None = None
    old_balance_fine: float | None = None
    old_balance_rs: float | None = None
    closing_balance_fine: float | None = None
    closing_balance_rs: float | None = None
    balance_side: Literal["Dr", "Cr"] | None = None
    fine_value_rs: float | None = None
    cash_received: float | None = None
    gst_amount: float | None = None
    discount: float | None = None
    plus_wt: float | None = None
    diff_wt: float | None = None
    efp_wt: float | None = None

    # Computed & delta fields
    item_count_computed: int | None = None
    total_pcs_computed: int | None = None
    total_pcs_delta: float | None = None
    total_gross_wt_computed: float | None = None
    total_gross_wt_delta: float | None = None
    total_less_wt_computed: float | None = None
    total_less_wt_delta: float | None = None
    total_net_wt_computed: float | None = None
    total_net_wt_delta: float | None = None
    total_fine_wt_computed: float | None = None
    total_fine_wt_delta: float | None = None
    total_labour_computed: float | None = None
    total_labour_delta: float | None = None
    total_amount_computed: float | None = None
    total_amount_delta: float | None = None


class VisionBillHeader(BaseModel):
    """Compact header schema for Gemini vision output."""

    supplier_name: str | None = None
    doc_type: str | None = None
    doc_no: str | None = None
    serial_no: str | None = None
    cust_code: str | None = None
    date_raw: str | None = None
    doc_date: str | None = None
    doc_time: str | None = None
    party_name: str | None = None
    firm_name: str | None = None
    city: str | None = None
    mobile: str | None = None
    silver_rate: float | None = None
    silver_rate_unit: Literal["per_g", "per_kg"] | None = None
    annotations: str | None = None


class VisionBillLine(BaseModel):
    """Compact line schema for Gemini vision output (avoids wasted null tokens)."""

    line_no: int = Field(..., ge=1)
    item_code: str | None = None
    item_name: str | None = None
    pcs: int | None = None
    unit: Literal["pcs", "g"] | None = None
    gross_wt: float | None = None
    less_wt: float | None = None
    net_wt: float | None = None
    touch_pct: float | None = None
    wastage_pct: float | None = None
    effective_touch_pct: float | None = None
    fine_wt: float | None = None
    metal_rate: float | None = None
    metal_rate_unit: Literal["per_g", "per_kg"] | None = None
    labour_rate: float | None = None
    labour_basis: Literal["per_pc", "per_g", "per_kg"] | None = None
    labour_amount: float | None = None
    amount: float | None = None
    remark: str | None = None
    wt_c: float | None = None
    bag_wt_expr: str | None = None
    us_code: str | None = None
    raw_row_text: str = Field(..., min_length=1)
    annotations: str | None = None
    has_handwritten_overwrite: bool = False
    confidence: float = Field(default=0.7, ge=0.0, le=0.99)
    needs_review: bool = False
    alt_reading: str | None = None


class VisionBillTotals(BaseModel):
    """Compact footer totals schema for Gemini vision output."""

    item_count: int | None = None
    total_pcs: int | None = None
    total_gross_wt: float | None = None
    total_less_wt: float | None = None
    total_net_wt: float | None = None
    total_fine_wt: float | None = None
    total_labour: float | None = None
    total_amount: float | None = None
    old_balance_fine: float | None = None
    old_balance_rs: float | None = None
    closing_balance_fine: float | None = None
    closing_balance_rs: float | None = None
    balance_side: Literal["Dr", "Cr"] | None = None
    fine_value_rs: float | None = None
    cash_received: float | None = None
    gst_amount: float | None = None
    discount: float | None = None
    plus_wt: float | None = None
    diff_wt: float | None = None
    efp_wt: float | None = None


class BillPageResponse(BaseModel):
    """JSON response schema enforced on Gemini for each supplier bill page."""

    header: VisionBillHeader = Field(default_factory=VisionBillHeader)
    rows: list[VisionBillLine] = Field(default_factory=list)
    totals: VisionBillTotals | None = None
    rows_detected: int = Field(default=0, ge=0)
    page_no: int = Field(default=1, ge=1)
    page_count: int = Field(default=1, ge=1)
    orientation_degrees: int = 0


class BillDocumentResult(BaseModel):
    """Grouped, validated document ready for persistence & Review UI."""

    header: BillHeader
    lines: list[BillLine] = Field(default_factory=list)
    totals: BillTotals = Field(default_factory=BillTotals)
    source_images: list[str] = Field(default_factory=list)
    duplicate_images_skipped: list[str] = Field(default_factory=list)


# Ordered bill line columns: (key, display_label)
BILL_COLUMN_SPECS: list[tuple[str, str]] = [
    ("line_no", "Line"),
    ("page_no", "Page"),
    ("item_code", "Code"),
    ("item_name", "Item Name"),
    ("remark", "Remark"),
    ("pcs", "Pcs"),
    ("unit", "Unit"),
    ("gross_wt", "Gross Wt (g)"),
    ("less_wt", "Less Wt (g)"),
    ("bag_wt_expr", "Bag Wt"),
    ("wt_c", "Wt C"),
    ("net_wt", "Net Wt (g)"),
    ("touch_pct", "Touch %"),
    ("wastage_pct", "Wstg %"),
    ("effective_touch_pct", "Eff Touch %"),
    ("fine_wt", "Fine Wt (g)"),
    ("metal_rate", "Metal Rate"),
    ("metal_rate_unit", "Rate Unit"),
    ("labour_rate", "Labour Rate"),
    ("labour_basis", "Labour Basis"),
    ("labour_amount", "Labour (INR)"),
    ("fine_value_rs", "Wt->INR"),
    ("amount", "Amount (INR)"),
    ("us_code", "US"),
    ("annotations", "Notes / Marks"),
    ("corrected", "Corrected"),
    ("alt_reading", "Alt Reading"),
    ("flags", "Flags"),
]


def get_populated_bill_columns(
    lines: list[BillLine | dict],
    include_empty: bool = False,
    include_corrected_if_empty: bool = True,
) -> list[tuple[str, str]]:
    """Return ordered (key, label) columns that contain data in this bill (never dropping printed fields)."""
    if include_empty:
        return list(BILL_COLUMN_SPECS)

    always_keep = {"line_no", "item_name"}
    if include_corrected_if_empty:
        always_keep.add("corrected")
    populated: list[tuple[str, str]] = []
    for key, label in BILL_COLUMN_SPECS:
        if key in always_keep:
            populated.append((key, label))
            continue
        has_val = False
        for row in lines:
            val = row.get(key) if isinstance(row, dict) else getattr(row, key, None)
            if key == "flags":
                if isinstance(val, list) and len(val) > 0:
                    has_val = True
                    break
                if isinstance(val, str) and val.strip():
                    has_val = True
                    break
            elif key == "page_no":
                if val is not None and int(val) > 1:
                    has_val = True
                    break
            elif val is not None and val != "":
                has_val = True
                break
        if has_val:
            populated.append((key, label))
    return populated
