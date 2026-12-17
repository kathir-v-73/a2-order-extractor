"""Excel, CSV, and JSON exporters for SMJ Supplier Bills (document mode)."""

from __future__ import annotations

import csv
import html
import io
import json
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from extraction_core.schemas_bills import BillDocumentResult, get_populated_bill_columns

NAVY = "1B1934"
ORANGE = "FF5F2E"
CREAM = "F6F3EC"
WHITE = "FFFFFF"
LAVENDER = "C9C6D8"
AMBER = "FEF3C7"
RED_FILL = "FEE2E2"
GREEN_FILL = "DCFCE7"

HEADER_FILL = PatternFill("solid", fgColor=NAVY)
ZEBRA_FILL = PatternFill("solid", fgColor=CREAM)
AMBER_FILL = PatternFill("solid", fgColor=AMBER)
RED_BG = PatternFill("solid", fgColor=RED_FILL)
GREEN_BG = PatternFill("solid", fgColor=GREEN_FILL)

HEADER_FONT = Font(name="Arial", size=10, bold=True, color=WHITE)
BODY_FONT = Font(name="Arial", size=10, color=NAVY)
BOLD_FONT = Font(name="Arial", size=10, bold=True, color=NAVY)
TITLE_FONT = Font(name="Arial", size=12, bold=True, color=WHITE)

THIN_BORDER = Border(
    left=Side(style="thin", color=LAVENDER),
    right=Side(style="thin", color=LAVENDER),
    top=Side(style="thin", color=LAVENDER),
    bottom=Side(style="thin", color=LAVENDER),
)
TOTAL_BORDER = Border(
    top=Side(style="medium", color=ORANGE),
    bottom=Side(style="medium", color=ORANGE),
)


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    ws.row_dimensions[row_idx].height = 24
    for c in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=c)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.border = THIN_BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _auto_fit_columns(ws, min_width: int = 10, max_width: int = 38) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = min_width
        for cell in col:
            val = str(cell.value or "")
            if val.startswith("="):
                continue
            longest = max(longest, min(max_width, len(val) + 3))
        ws.column_dimensions[col_letter].width = longest


def generate_bills_excel(docs: list[BillDocumentResult], title: str = "SMJ Jewellery — Supplier Bills") -> bytes:
    """Build a 5-sheet workbook: Documents, Lines, Totals_Reconciliation, Needs_Review, Source_Images."""
    wb = Workbook()

    # 1. Documents sheet
    ws_docs = wb.active
    ws_docs.title = "Documents"
    doc_headers = [
        "Doc ID",
        "Supplier Name",
        "Doc Type",
        "Bill / Doc No",
        "Doc Date",
        "Date Raw",
        "Party Name",
        "Firm Name",
        "City",
        "Mobile",
        "Page Count",
        "Silver Rate",
        "Rate Unit",
        "Reconciliation",
        "Confidence",
        "Source Images",
        "Duplicate Photos Skipped",
    ]
    ws_docs.append(doc_headers)
    _style_header_row(ws_docs, 1, len(doc_headers))
    ws_docs.freeze_panes = "A2"

    for r_idx, doc in enumerate(docs, start=2):
        h = doc.header
        row_vals = [
            h.doc_id,
            h.supplier_name,
            h.doc_type,
            h.doc_no,
            h.doc_date,
            h.date_raw,
            h.party_name,
            h.firm_name,
            h.city,
            h.mobile,
            h.page_count,
            h.silver_rate,
            h.silver_rate_unit,
            h.reconciliation_status.upper(),
            h.overall_confidence,
            ", ".join(doc.source_images),
            ", ".join(doc.duplicate_images_skipped),
        ]
        ws_docs.append(row_vals)
        for c_idx in range(1, len(doc_headers) + 1):
            cell = ws_docs.cell(row=r_idx, column=c_idx)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if r_idx % 2 == 1:
                cell.fill = ZEBRA_FILL
        ws_docs.cell(row=r_idx, column=12).number_format = "#,##0.00"
        ws_docs.cell(row=r_idx, column=15).number_format = "0.00"
        rec_cell = ws_docs.cell(row=r_idx, column=14)
        if h.reconciliation_status == "ok":
            rec_cell.fill = GREEN_BG
        elif h.reconciliation_status == "warn":
            rec_cell.fill = AMBER_FILL
        else:
            rec_cell.fill = RED_BG
    _auto_fit_columns(ws_docs)

    # 2. Lines sheet (dynamic populated columns so empty columns never clutter the export)
    ws_lines = wb.create_sheet("Lines")
    all_lines = [ln for d in docs for ln in d.lines]
    dyn_cols = get_populated_bill_columns(all_lines, include_empty=False, include_corrected_if_empty=False)
    line_specs: list[tuple[str, str]] = [("doc_id", "Doc ID")] + dyn_cols + [
        ("needs_review", "Needs Review"),
        ("source_image", "Source Image"),
        ("raw_row_text", "Raw Row Text"),
    ]
    line_headers = [lbl for _k, lbl in line_specs]
    ws_lines.append(line_headers)
    _style_header_row(ws_lines, 1, len(line_headers))
    ws_lines.freeze_panes = "A2"
    ws_lines.auto_filter.ref = f"A1:{get_column_letter(len(line_headers))}1"

    weight_keys = {"gross_wt", "less_wt", "net_wt", "fine_wt", "wt_c"}
    pct_keys = {"touch_pct", "wastage_pct", "effective_touch_pct"}
    money_keys = {"metal_rate", "labour_rate", "labour_amount", "fine_value_rs", "amount"}
    sum_keys = {"pcs", "gross_wt", "less_wt", "net_wt", "fine_wt", "labour_amount", "fine_value_rs", "amount"}

    cur_row = 2
    for doc in docs:
        doc_id = doc.header.doc_id or doc.header.doc_no or ""
        for ln in doc.lines:
            vals: list[Any] = []
            for key, _lbl in line_specs:
                if key == "doc_id":
                    vals.append(doc_id)
                elif key == "flags":
                    vals.append(", ".join(ln.flags))
                elif key == "needs_review":
                    vals.append("Yes" if ln.needs_review else "No")
                elif key == "corrected":
                    vals.append(ln.corrected or "")
                else:
                    vals.append(getattr(ln, key, None))
            ws_lines.append(vals)
            for c_idx, (key, _lbl) in enumerate(line_specs, start=1):
                cell = ws_lines.cell(row=cur_row, column=c_idx)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
                if ln.needs_review:
                    cell.fill = AMBER_FILL
                elif cur_row % 2 == 1:
                    cell.fill = ZEBRA_FILL
                if key in weight_keys:
                    cell.number_format = "0.###"
                    cell.alignment = Alignment(horizontal="right")
                elif key in pct_keys:
                    cell.number_format = "0.##"
                    cell.alignment = Alignment(horizontal="right")
                elif key in money_keys:
                    cell.number_format = "#,##0.##"
                    cell.alignment = Alignment(horizontal="right")
            cur_row += 1

    # Totals row with live SUM formulas
    if cur_row > 2:
        last_data_row = cur_row - 1
        ws_lines.cell(row=cur_row, column=1, value="TOTAL (Computed)").font = BOLD_FONT
        for c_idx, (key, _lbl) in enumerate(line_specs, start=1):
            cell = ws_lines.cell(row=cur_row, column=c_idx)
            cell.border = TOTAL_BORDER
            cell.fill = ZEBRA_FILL
            cell.font = BOLD_FONT
            if key in sum_keys:
                col_ltr = get_column_letter(c_idx)
                cell.value = f"=SUM({col_ltr}2:{col_ltr}{last_data_row})"
                if key == "pcs":
                    cell.number_format = "#,##0"
                elif key in weight_keys:
                    cell.number_format = "0.###"
                else:
                    cell.number_format = "#,##0.##"
    _auto_fit_columns(ws_lines)

    # 3. Totals_Reconciliation sheet
    ws_rec = wb.create_sheet("Totals_Reconciliation")
    rec_headers = ["Doc ID", "Supplier", "Metric", "Printed", "Computed", "Delta", "Status"]
    ws_rec.append(rec_headers)
    _style_header_row(ws_rec, 1, len(rec_headers))
    ws_rec.freeze_panes = "A2"

    rec_metrics = [
        ("Item Count", "item_count", "item_count_computed", None, 0),
        ("Total Pcs", "total_pcs", "total_pcs_computed", "total_pcs_delta", 0),
        ("Total Gross Wt (g)", "total_gross_wt", "total_gross_wt_computed", "total_gross_wt_delta", 0.15),
        ("Total Less Wt (g)", "total_less_wt", "total_less_wt_computed", "total_less_wt_delta", 0.15),
        ("Total Net Wt (g)", "total_net_wt", "total_net_wt_computed", "total_net_wt_delta", 0.15),
        ("Total Fine Wt (g)", "total_fine_wt", "total_fine_wt_computed", "total_fine_wt_delta", 0.15),
        ("Total Labour (INR)", "total_labour", "total_labour_computed", "total_labour_delta", 2.0),
        ("Total Amount (INR)", "total_amount", "total_amount_computed", "total_amount_delta", 2.0),
    ]
    r_rec = 2
    for doc in docs:
        t = doc.totals
        doc_id = doc.header.doc_id or doc.header.doc_no or ""
        for label, p_attr, c_attr, d_attr, tol in rec_metrics:
            printed = getattr(t, p_attr, None)
            computed = getattr(t, c_attr, None)
            if printed is None and computed is None:
                continue
            delta = getattr(t, d_attr, None) if d_attr else (
                (computed - printed) if (printed is not None and computed is not None) else None
            )
            status_str = "N/A"
            if printed is not None and delta is not None:
                status_str = "OK" if abs(delta) <= tol else "MISMATCH"
            ws_rec.append([doc_id, doc.header.supplier_name, label, printed, computed, delta, status_str])
            for c_idx in range(1, len(rec_headers) + 1):
                cell = ws_rec.cell(row=r_rec, column=c_idx)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
            if "Wt" in label:
                for ci in (4, 5, 6):
                    ws_rec.cell(row=r_rec, column=ci).number_format = "0.###"
            elif "INR" in label:
                for ci in (4, 5, 6):
                    ws_rec.cell(row=r_rec, column=ci).number_format = "#,##0.##"
            st_cell = ws_rec.cell(row=r_rec, column=7)
            if status_str == "OK":
                st_cell.fill = GREEN_BG
            elif status_str == "MISMATCH":
                st_cell.fill = RED_BG
            r_rec += 1
        for blabel, battr in [
            ("Old Balance Fine (g)", "old_balance_fine"),
            ("Old Balance (INR)", "old_balance_rs"),
            ("Closing Balance Fine (g)", "closing_balance_fine"),
            ("Closing Balance (INR)", "closing_balance_rs"),
            ("Balance Side", "balance_side"),
            ("Cash Received (INR)", "cash_received"),
            ("GST (INR)", "gst_amount"),
            ("Discount (INR)", "discount"),
            ("Plus Wt (g)", "plus_wt"),
            ("Diff Wt (g)", "diff_wt"),
            ("EFP Wt (g)", "efp_wt"),
        ]:
            bval = getattr(t, battr, None)
            if bval is None:
                continue
            ws_rec.append([doc_id, doc.header.supplier_name, blabel, bval, None, None, "PRINTED"])
            for c_idx in range(1, len(rec_headers) + 1):
                cell = ws_rec.cell(row=r_rec, column=c_idx)
                cell.font = BODY_FONT
                cell.border = THIN_BORDER
            if "Wt" in blabel or "Fine" in blabel:
                ws_rec.cell(row=r_rec, column=4).number_format = "0.###"
            elif "INR" in blabel:
                ws_rec.cell(row=r_rec, column=4).number_format = "#,##0.##"
            r_rec += 1
    _auto_fit_columns(ws_rec)

    # 4. Needs_Review sheet
    ws_rev = wb.create_sheet("Needs_Review")
    rev_headers = ["Doc ID", "Page", "Line No", "Item Name", "Net Wt", "Fine Wt", "Amount", "Confidence", "Flags", "Review Reason", "Alt Reading"]
    ws_rev.append(rev_headers)
    _style_header_row(ws_rev, 1, len(rev_headers))
    ws_rev.freeze_panes = "A2"
    for doc in docs:
        doc_id = doc.header.doc_id or doc.header.doc_no or ""
        for ln in doc.lines:
            if not ln.needs_review and not ln.flags:
                continue
            ws_rev.append([
                doc_id,
                ln.page_no,
                ln.line_no,
                ln.item_name,
                ln.net_wt,
                ln.fine_wt,
                ln.amount,
                ln.confidence,
                ", ".join(ln.flags),
                ln.review_reason,
                ln.alt_reading,
            ])
    _auto_fit_columns(ws_rev)

    # 5. Source_Images sheet
    ws_img = wb.create_sheet("Source_Images")
    img_headers = ["Doc ID", "Image Name", "Role"]
    ws_img.append(img_headers)
    _style_header_row(ws_img, 1, len(img_headers))
    for doc in docs:
        doc_id = doc.header.doc_id or doc.header.doc_no or ""
        for img in doc.source_images:
            ws_img.append([doc_id, img, "kept"])
        for dup in doc.duplicate_images_skipped:
            ws_img.append([doc_id, dup, "duplicate_skipped"])
    _auto_fit_columns(ws_img)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def generate_bills_csv(docs: list[BillDocumentResult]) -> bytes:
    """Export all bill line items as UTF-8 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "doc_id", "supplier_name", "doc_no", "party_name", "page_no", "line_no",
        "item_code", "item_name", "pcs", "unit", "gross_wt", "less_wt", "net_wt",
        "touch_pct", "wastage_pct", "effective_touch_pct", "fine_wt",
        "metal_rate", "labour_rate", "labour_basis", "labour_amount",
        "fine_value_rs", "amount", "corrected", "wt_c", "us_code",
        "needs_review", "flags", "alt_reading", "source_image", "raw_row_text",
    ])
    for doc in docs:
        h = doc.header
        for ln in doc.lines:
            writer.writerow([
                h.doc_id, h.supplier_name, h.doc_no, h.party_name, ln.page_no, ln.line_no,
                ln.item_code, ln.item_name, ln.pcs, ln.unit, ln.gross_wt, ln.less_wt, ln.net_wt,
                ln.touch_pct, ln.wastage_pct, ln.effective_touch_pct, ln.fine_wt,
                ln.metal_rate, ln.labour_rate, ln.labour_basis, ln.labour_amount,
                ln.fine_value_rs, ln.amount, ln.corrected or "", ln.wt_c, ln.us_code,
                ln.needs_review, ";".join(ln.flags), ln.alt_reading, ln.source_image, ln.raw_row_text,
            ])
    return buf.getvalue().encode("utf-8-sig")


def generate_bills_json(docs: list[BillDocumentResult]) -> bytes:
    """Export documents as pretty-printed UTF-8 JSON."""
    payload: list[dict[str, Any]] = [d.model_dump() for d in docs]
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def _fmt_num(val: Any, max_decimals: int = 3, grouping: bool = False) -> str:
    """Format numbers naturally without forcing trailing zeros (e.g., 5.6 stays '5.6', 0.0 stays '0')."""
    if val is None:
        return ""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    rounded = round(num, max_decimals)
    if abs(rounded - round(rounded)) < 1e-9:
        return f"{int(round(rounded)):,}" if grouping else str(int(round(rounded)))
    txt = f"{rounded:.{max_decimals}f}".rstrip("0").rstrip(".")
    if grouping and "." in txt:
        whole, frac = txt.split(".", 1)
        return f"{int(whole):,}.{frac}"
    if grouping:
        return f"{int(txt):,}"
    return txt


def generate_bills_print_html(
    doc: BillDocumentResult,
    bw_mode: bool = False,
    columns: list[str] | None = None,
    include_header: bool = True,
    include_totals: bool = True,
    include_signatures: bool = True,
    include_footer: bool = True,
) -> str:
    """Render an A²-branded printable HTML bill with only populated columns and natural number formatting."""
    h = doc.header
    t = doc.totals
    cols = get_populated_bill_columns(doc.lines, include_empty=False, include_corrected_if_empty=False)
    if columns is not None:
        sel = set(columns)
        filtered = [(k, lbl) for k, lbl in cols if k in sel or lbl in sel]
        if filtered:
            cols = filtered

    navy = "#222222" if bw_mode else "#1B1934"
    orange = "#000000" if bw_mode else "#FF5F2E"
    cream = "#F5F5F5" if bw_mode else "#F6F3EC"
    grey = "#444444" if bw_mode else "#5F5C72"
    border_c = "#999999" if bw_mode else "#C9C6D8"

    weight_keys = {"gross_wt", "less_wt", "net_wt", "fine_wt", "wt_c"}
    pct_keys = {"touch_pct", "wastage_pct", "effective_touch_pct"}
    money_keys = {"metal_rate", "labour_rate", "labour_amount", "fine_value_rs", "amount"}
    num_keys = weight_keys | pct_keys | money_keys | {"pcs", "line_no", "page_no"}

    th_html = "".join(
        f'<th class="{"num" if k in num_keys else ""}">{html.escape(lbl)}</th>'
        for k, lbl in cols
    )

    rows_html: list[str] = []
    for ln in doc.lines:
        tds: list[str] = []
        for k, _lbl in cols:
            val = getattr(ln, k, None)
            if k == "flags":
                txt = ", ".join(val) if isinstance(val, list) else str(val or "")
            elif val is None:
                txt = ""
            elif k in weight_keys:
                txt = _fmt_num(val, max_decimals=3, grouping=False)
            elif k in pct_keys:
                txt = _fmt_num(val, max_decimals=2, grouping=False)
            elif k in money_keys:
                txt = _fmt_num(val, max_decimals=2, grouping=True)
            else:
                txt = str(val)
            cls = "num" if k in num_keys else ""
            tds.append(f'<td class="{cls}">{html.escape(txt)}</td>')
        row_cls = "flagged" if ln.needs_review else ""
        rows_html.append(f'<tr class="{row_cls}">{"".join(tds)}</tr>')

    # Footer totals row for populated numeric sum columns
    sum_keys = {"pcs", "gross_wt", "less_wt", "net_wt", "fine_wt", "labour_amount", "fine_value_rs", "amount"}
    tfoot_tds: list[str] = []
    for idx, (k, _lbl) in enumerate(cols):
        if idx == 0:
            tfoot_tds.append("<td><strong>TOTAL</strong></td>")
        elif k in sum_keys:
            total_val = sum(float(getattr(ln, k, 0) or 0) for ln in doc.lines)
            if k == "pcs":
                tfoot_tds.append(f'<td class="num"><strong>{int(total_val):,}</strong></td>')
            elif k in weight_keys:
                tfoot_tds.append(f'<td class="num"><strong>{_fmt_num(total_val, max_decimals=3, grouping=True)}</strong></td>')
            else:
                tfoot_tds.append(f'<td class="num"><strong>{_fmt_num(total_val, max_decimals=2, grouping=True)}</strong></td>')
        else:
            tfoot_tds.append("<td></td>")

    # Meta cards (only show populated metadata)
    meta_items = [
        ("Supplier", h.supplier_name),
        ("Doc Type", h.doc_type),
        ("Bill / Doc No", h.doc_no),
        ("Serial No", h.serial_no),
        ("Cust Code", h.cust_code),
        ("Date", h.doc_date or h.date_raw),
        ("Time", h.doc_time),
        ("Party / Customer", h.party_name),
        ("Firm", h.firm_name),
        ("City", h.city),
        ("Mobile", h.mobile),
        ("Silver Rate (BHAV)", f"{_fmt_num(h.silver_rate, 2)} ({h.silver_rate_unit or ''})" if h.silver_rate is not None else None),
        ("Reconciliation", (h.reconciliation_status or "warn").upper()),
    ]
    meta_html = "".join(
        f'<div><span class="lbl">{html.escape(k)}</span><div class="val">{html.escape(str(v))}</div></div>'
        for k, v in meta_items
        if v not in (None, "")
    )

    # Printed totals & balances summary (only show populated fields)
    bal_pairs = [
        ("Printed Item Count", t.item_count),
        ("Printed Pcs", t.total_pcs),
        ("Printed Gross Wt (g)", _fmt_num(t.total_gross_wt, 3) if t.total_gross_wt is not None else None),
        ("Printed Less Wt (g)", _fmt_num(t.total_less_wt, 3) if t.total_less_wt is not None else None),
        ("Printed Net Wt (g)", _fmt_num(t.total_net_wt, 3) if t.total_net_wt is not None else None),
        ("Printed Fine Wt (g)", _fmt_num(t.total_fine_wt, 3) if t.total_fine_wt is not None else None),
        ("Printed Labour (INR)", _fmt_num(t.total_labour, 2, True) if t.total_labour is not None else None),
        ("Printed Amount (INR)", _fmt_num(t.total_amount, 2, True) if t.total_amount is not None else None),
        ("Old Balance Fine (g)", _fmt_num(t.old_balance_fine, 3) if t.old_balance_fine is not None else None),
        ("Old Balance (INR)", _fmt_num(t.old_balance_rs, 2, True) if t.old_balance_rs is not None else None),
        ("Closing Balance Fine (g)", _fmt_num(t.closing_balance_fine, 3) if t.closing_balance_fine is not None else None),
        ("Closing Balance (INR)", _fmt_num(t.closing_balance_rs, 2, True) if t.closing_balance_rs is not None else None),
        ("Balance Side", t.balance_side),
        ("Cash Received (INR)", _fmt_num(t.cash_received, 2, True) if t.cash_received is not None else None),
        ("GST (INR)", _fmt_num(t.gst_amount, 2, True) if t.gst_amount is not None else None),
        ("Discount (INR)", _fmt_num(t.discount, 2, True) if t.discount is not None else None),
        ("Plus Wt (g)", _fmt_num(t.plus_wt, 3) if t.plus_wt is not None else None),
        ("Diff Wt (g)", _fmt_num(t.diff_wt, 3) if t.diff_wt is not None else None),
        ("EFP Wt (g)", _fmt_num(t.efp_wt, 3) if t.efp_wt is not None else None),
    ]
    bal_html = "".join(
        f'<div class="bal-item"><span class="lbl">{html.escape(k)}</span><span class="val">{html.escape(str(v))}</span></div>'
        for k, v in bal_pairs
        if v not in (None, "")
    )
    bal_section = f'<div class="bal-grid">{bal_html}</div>' if bal_html else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>SMJ Supplier Bill — {html.escape(h.doc_no or h.doc_id or 'Bill')}</title>
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:wght@400;600;800&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  @page {{ margin: 10mm; }}
  body {{
    font-family: 'Bricolage Grotesque', Arial, 'Noto Sans Tamil', sans-serif;
    color: {navy};
    background: #ffffff;
    margin: 0;
    padding: 16px;
    font-size: 11px;
  }}
  .no-print {{ margin-bottom: 12px; display: flex; justify-content: flex-end; }}
  .print-btn {{
    background: {orange}; color: #fff; border: none; padding: 8px 16px;
    border-radius: 6px; font-weight: 600; cursor: pointer; font-family: inherit;
  }}
  .header-band {{
    background: {navy}; color: #fff; padding: 14px 18px; border-radius: 6px;
    display: flex; justify-content: space-between; align-items: center;
    border-bottom: 3px solid {orange};
  }}
  .brand {{ font-size: 18px; font-weight: 800; letter-spacing: -0.02em; }}
  .brand sup {{ color: {orange}; }}
  .tagline {{ font-family: 'IBM Plex Mono', Consolas, monospace; font-size: 9px; letter-spacing: 0.25em; color: {border_c}; text-transform: uppercase; }}
  .doc-title {{ text-align: right; }}
  .doc-title h2 {{ margin: 0; font-size: 15px; }}
  .meta-grid {{
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px 14px;
    background: {cream}; border: 1px solid {border_c}; border-radius: 6px;
    padding: 10px 14px; margin: 12px 0;
  }}
  .lbl {{
    font-family: 'IBM Plex Mono', Consolas, monospace; font-size: 9px;
    letter-spacing: 0.12em; text-transform: uppercase; color: {grey}; display: block;
  }}
  .val {{ font-weight: 600; font-size: 11px; color: {navy}; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 10px; }}
  thead {{ display: table-header-group; }}
  tr {{ page-break-inside: avoid; }}
  th {{
    background: {navy}; color: #fff; padding: 6px 6px; text-align: left;
    border: 1px solid {navy}; font-family: 'IBM Plex Mono', Consolas, monospace;
    font-size: 9px; letter-spacing: 0.04em; text-transform: uppercase;
  }}
  td {{ padding: 5px 6px; border: 1px solid {border_c}; }}
  tbody tr:nth-child(even) {{ background: {cream}; }}
  tbody tr.flagged {{ background: #FEF3C7; }}
  tfoot td {{ background: {cream}; border-top: 2px solid {orange}; border-bottom: 2px solid {orange}; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .bal-grid {{
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px 12px;
    margin-top: 12px; padding: 10px 12px; border: 1px solid {border_c}; border-radius: 6px;
  }}
  .bal-item {{ display: flex; flex-direction: column; }}
  .sigs {{ display: flex; justify-content: space-between; margin-top: 28px; font-size: 10px; color: {grey}; }}
  .sig-box {{ width: 180px; border-top: 1px solid {navy}; padding-top: 4px; text-align: center; }}
  .footer {{
    margin-top: 18px; padding-top: 8px; border-top: 1px solid {border_c};
    font-size: 9px; color: {grey}; text-align: center;
    font-family: 'IBM Plex Mono', Consolas, monospace;
  }}
  @media print {{
    body {{ padding: 0; }}
    .no-print {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="bill-print-root">
  <div class="no-print">
    <button type="button" class="print-btn" onclick="window.print()">Print</button>
  </div>
  <div class="header-band">
    <div>
      <div class="brand">A<sup>2</sup> Technologies</div>
      <div class="tagline">Artificial Augment · SMJ Supplier Bills</div>
    </div>
    <div class="doc-title">
      <h2>{html.escape(h.supplier_name or 'Supplier Bill')}</h2>
      <div class="tagline">{html.escape(h.doc_id or '')}</div>
    </div>
  </div>
  {f'<div class="meta-grid">{meta_html}</div>' if include_header else ''}
  <table>
    <thead><tr>{th_html}</tr></thead>
    <tbody>{''.join(rows_html)}</tbody>
    {f'<tfoot><tr>{"".join(tfoot_tds)}</tr></tfoot>' if include_totals else ''}
  </table>
  {bal_section if include_totals else ''}
  {'''<div class="sigs"><div class="sig-box">Prepared / Checked By</div><div class="sig-box">Authorised Signatory</div></div>''' if include_signatures else ''}
  {'''<div class="footer">Artificial Augment Technologies · www.artificialaugmenttechnologies.com · +91 93443 52823 · admin@artificialaugmenttechnologies.com</div>''' if include_footer else ''}
</div>
</body>
</html>"""
