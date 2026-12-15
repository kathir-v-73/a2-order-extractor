"""Branded A² Excel export using openpyxl with live formulas, Tamil support, and 3 sheets."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.app.models import ExtractedLine, Job, JobImage, Order, OrderItem
from extraction_core.profile import ProjectProfile

logger = logging.getLogger(__name__)

# A² Brand Palette
NAVY = "1B1934"
ORANGE = "FF5F2E"
CREAM = "F6F3EC"
WHITE = "FFFFFF"
TAGLINE_GREY = "5F5C72"
LAVENDER = "C9C6D8"
AMBER = "FDE68A"

ASSETS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "assets"


def _active_columns(profile: ProjectProfile, output_language: str) -> list[dict[str, Any]]:
    cols: list[dict[str, Any]] = []
    for f in profile.fields:
        if output_language == "en" and f.key in {"name_ta", "tamil_name"}:
            continue
        if output_language == "ta" and f.key in {"name_en", "product_name", "name_tanglish"}:
            continue
        cols.append({"key": f.key, "label": f.label, "type": f.type, "formula": f.formula})
    if not any(c["key"] == "sno" for c in cols):
        cols.insert(0, {"key": "sno", "label": "S.No", "type": "integer", "formula": None})
    cols.append({"key": "review_status", "label": "Review Status", "type": "text", "formula": None})
    return cols


def _item_value(item: OrderItem, key: str, row_idx: int) -> Any:
    if key == "sno":
        return row_idx
    if key == "review_status":
        return "Needs review" if item.needs_review else "OK"
    if key == "tamil_name":
        return item.name_ta or ""
    if key == "product_name":
        return item.name_en or item.original_name or item.raw_line_text
    return getattr(item, key, None)


def generate_order_excel(
    *,
    order: Order,
    items: list[OrderItem],
    job: Job,
    extracted_lines: list[ExtractedLine],
    images_by_id: dict[int, JobImage],
    profile: ProjectProfile,
    output_language: str | None = None,
    include_token_cost: bool = False,
) -> bytes:
    """Build a 3-sheet branded Excel workbook and return its bytes."""
    lang = output_language or order.language or profile.default_output_language
    cols = _active_columns(profile, lang)
    num_cols = len(cols)
    last_col_letter = get_column_letter(num_cols)

    wb = Workbook()
    ws = wb.active
    ws.title = "Order"

    # Check logo presence (log warning if missing, render wordmark)
    logo_exists = ASSETS_DIR.exists() and any(ASSETS_DIR.glob("*.png"))
    if not logo_exists:
        logger.warning("No PNG logo found in assets/; rendering text wordmark 'A² Technologies'.")

    navy_fill = PatternFill("solid", fgColor=NAVY)
    cream_fill = PatternFill("solid", fgColor=CREAM)
    amber_fill = PatternFill("solid", fgColor=AMBER)
    white_fill = PatternFill("solid", fgColor=WHITE)

    thin_lav = Side(style="thin", color=LAVENDER)
    med_orange = Side(style="medium", color=ORANGE)
    thin_orange = Side(style="thin", color=ORANGE)

    cell_border = Border(left=thin_lav, right=thin_lav, top=thin_lav, bottom=thin_lav)
    total_border = Border(top=med_orange, bottom=med_orange, left=thin_lav, right=thin_lav)

    # Row 1: Title banner (32 px)
    ws.merge_cells(f"A1:{last_col_letter}1")
    title_cell = ws["A1"]
    title_cell.value = f"{profile.client_display_name} — Order Sheet (A² Technologies)"
    title_cell.font = Font(name="Arial", size=14, bold=True, color=CREAM)
    title_cell.fill = navy_fill
    title_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 32

    # Row 2: Thin orange accent rule
    ws.row_dimensions[2].height = 4
    for c_idx in range(1, num_cols + 1):
        c = ws.cell(row=2, column=c_idx)
        c.fill = PatternFill("solid", fgColor=ORANGE)

    # Rows 3-4: Meta block (wide enough column A so labels are never clipped)
    meta_pairs = [
        ("Order Number", order.order_number, "Customer", order.customer_name or "-", "Language", lang.upper()),
        (
            "Order Date",
            order.order_date.strftime("%Y-%m-%d") if order.order_date else "-",
            "Status",
            order.status.upper(),
            "Confidence",
            f"{order.overall_confidence:.0%}",
        ),
    ]
    for r_offset, (l1, v1, l2, v2, l3, v3) in enumerate(meta_pairs, start=3):
        ws.row_dimensions[r_offset].height = 20
        ws.cell(row=r_offset, column=1, value=l1).font = Font(name="Consolas", size=9, bold=True, color=TAGLINE_GREY)
        ws.cell(row=r_offset, column=2, value=v1).font = Font(name="Arial", size=10, bold=True, color=NAVY)
        if num_cols >= 4:
            ws.cell(row=r_offset, column=3, value=l2).font = Font(name="Consolas", size=9, bold=True, color=TAGLINE_GREY)
            ws.cell(row=r_offset, column=4, value=v2).font = Font(name="Arial", size=10, color=NAVY)
        if num_cols >= 6:
            ws.cell(row=r_offset, column=5, value=l3).font = Font(name="Consolas", size=9, bold=True, color=TAGLINE_GREY)
            ws.cell(row=r_offset, column=6, value=v3).font = Font(name="Arial", size=10, color=NAVY)

    # Row 6: Table Header (24 px)
    header_row = 6
    ws.row_dimensions[header_row].height = 24
    col_letter_by_key: dict[str, str] = {}
    for c_idx, col in enumerate(cols, start=1):
        col_letter_by_key[col["key"]] = get_column_letter(c_idx)
        cell = ws.cell(row=header_row, column=c_idx, value=col["label"])
        cell.font = Font(name="Arial", size=10, bold=True, color=CREAM)
        cell.fill = navy_fill
        cell.border = cell_border
        cell.alignment = Alignment(horizontal="center" if col["key"] in {"sno", "unit"} else "left", vertical="center")

    # Data rows
    data_start = header_row + 1
    for i, item in enumerate(items, start=1):
        r = data_start + i - 1
        ws.row_dimensions[r].height = 20
        row_fill = cream_fill if i % 2 == 0 else white_fill
        for c_idx, col in enumerate(cols, start=1):
            key = col["key"]
            cell = ws.cell(row=r, column=c_idx)
            cell.border = cell_border
            cell.fill = row_fill

            if col.get("formula") == "quantity*unit_price" and "quantity" in col_letter_by_key and "unit_price" in col_letter_by_key:
                q_col = col_letter_by_key["quantity"]
                p_col = col_letter_by_key["unit_price"]
                cell.value = f'=IF(AND({q_col}{r}<>"",{p_col}{r}<>""),ROUND({q_col}{r}*{p_col}{r},2),"")'
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col.get("formula") == "quantity*individual_weight" and "quantity" in col_letter_by_key and "individual_weight" in col_letter_by_key:
                q_col = col_letter_by_key["quantity"]
                w_col = col_letter_by_key["individual_weight"]
                cell.value = f'=IF(AND({q_col}{r}<>"",{w_col}{r}<>""),ROUND({q_col}{r}*{w_col}{r},2),"")'
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                val = _item_value(item, key, i)
                cell.value = val
                if col["type"] == "number":
                    cell.number_format = "#,##0.00"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif key in {"sno", "unit"}:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

            if key == "review_status" and item.needs_review:
                cell.fill = amber_fill
                cell.font = Font(name="Arial", size=10, bold=True, color=NAVY)
            elif key in {"name_ta", "tamil_name"}:
                cell.font = Font(name="Nirmala UI", size=10, color=NAVY)
            else:
                cell.font = Font(name="Arial", size=10, color=NAVY)

    data_end = data_start + max(0, len(items) - 1)
    total_row = data_end + 1 if items else data_start
    ws.row_dimensions[total_row].height = 22
    ws.cell(row=total_row, column=1, value="TOTAL").font = Font(name="Arial", size=10, bold=True, color=NAVY)
    for c_idx, col in enumerate(cols, start=1):
        cell = ws.cell(row=total_row, column=c_idx)
        cell.fill = cream_fill
        cell.border = total_border
        cell.font = Font(name="Arial", size=10, bold=True, color=NAVY)
        if col["key"] in {"quantity", "amount", "total_weight"} and items:
            col_let = get_column_letter(c_idx)
            cell.value = f"=SUM({col_let}{data_start}:{col_let}{data_end})"
            cell.number_format = "#,##0.00"
            cell.alignment = Alignment(horizontal="right", vertical="center")

    # Footer row
    footer_r = total_row + 2
    ws.merge_cells(f"A{footer_r}:{last_col_letter}{footer_r}")
    f_cell = ws.cell(
        row=footer_r,
        column=1,
        value="Artificial Augment Technologies · www.artificialaugmenttechnologies.com · +91 93443 52823 · admin@artificialaugmenttechnologies.com",
    )
    f_cell.font = Font(name="Arial", size=8, color=TAGLINE_GREY)

    # Column widths (ensure col A >= 18 so "Order Number" never clips)
    for c_idx, col in enumerate(cols, start=1):
        let = get_column_letter(c_idx)
        if c_idx == 1:
            ws.column_dimensions[let].width = 18
        elif col["key"] in {"name_en", "product_name", "name_ta", "tamil_name", "name_tanglish"}:
            ws.column_dimensions[let].width = 24
        elif col["type"] == "number":
            ws.column_dimensions[let].width = 14
        else:
            ws.column_dimensions[let].width = 16

    ws.freeze_panes = f"A{data_start}"
    ws.auto_filter.ref = f"A{header_row}:{last_col_letter}{max(header_row, data_end)}"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = f"1:{header_row}"
    ws.oddFooter.right.text = "Page &P of &N"

    # Sheet 2: Per-Image Detail
    ws2 = wb.create_sheet("Per-Image Detail")
    headers2 = ["Source Image", "Line No", "Raw Text", "English Name", "Tamil Name", "Unit", "Qty", "Price", "Confidence"]
    ws2.append(headers2)
    for c_idx in range(1, len(headers2) + 1):
        c = ws2.cell(row=1, column=c_idx)
        c.font = Font(name="Arial", size=10, bold=True, color=CREAM)
        c.fill = navy_fill
    for el in extracted_lines:
        img = images_by_id.get(el.image_id)
        ws2.append([
            img.original_name if img else str(el.image_id),
            el.line_no,
            el.raw_line_text,
            el.name_en or "",
            el.name_ta or "",
            el.unit or "",
            el.quantity,
            el.unit_price,
            el.confidence,
        ])
    for col_idx in range(1, len(headers2) + 1):
        ws2.column_dimensions[get_column_letter(col_idx)].width = 20

    # Sheet 3: Summary
    ws3 = wb.create_sheet("Summary")
    ws3.append(["Category", "Line Count", "Total Qty", "Total Amount"])
    for c_idx in range(1, 5):
        c = ws3.cell(row=1, column=c_idx)
        c.font = Font(name="Arial", size=10, bold=True, color=CREAM)
        c.fill = navy_fill
    by_cat: dict[str, list[OrderItem]] = {}
    for it in items:
        by_cat.setdefault(it.category or "Uncategorised", []).append(it)
    for cat, cat_items in sorted(by_cat.items()):
        ws3.append([
            cat,
            len(cat_items),
            round(sum(float(x.quantity or 0.0) for x in cat_items), 4),
            round(sum(float(x.amount or 0.0) for x in cat_items), 2),
        ])
    if include_token_cost:
        ws3.append([])
        ws3.append(["Job Total Tokens", job.total_tokens])
        ws3.append(["Job Total Cost (USD)", job.total_cost])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
