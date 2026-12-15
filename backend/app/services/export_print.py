"""A4 HTML Print export with @media print, repeating headers, B&W mode, and A² branding."""

from __future__ import annotations

import html
from typing import Any

from backend.app.models import Order, OrderItem
from extraction_core.profile import ProjectProfile


def generate_order_print_html(
    *,
    order: Order,
    items: list[OrderItem],
    profile: ProjectProfile,
    output_language: str | None = None,
    bw_mode: bool = False,
    columns: list[str] | None = None,
) -> str:
    """Render a print-ready A4 portrait HTML document with a Print button."""
    lang = output_language or order.language or profile.default_output_language
    selected_keys = set(columns) if columns else None

    active_fields = []
    for f in profile.fields:
        if lang == "en" and f.key in {"name_ta", "tamil_name"}:
            continue
        if lang == "ta" and f.key in {"name_en", "product_name", "name_tanglish"}:
            continue
        if selected_keys is not None and f.key not in selected_keys and f.key != "sno":
            continue
        active_fields.append(f)

    header_bg = "#222222" if bw_mode else "#1B1934"
    accent = "#000000" if bw_mode else "#FF5F2E"
    zebra = "#F5F5F5" if bw_mode else "#F6F3EC"

    th_cells = "".join(f"<th>{html.escape(f.label)}</th>" for f in active_fields)
    body_rows: list[str] = []
    total_qty = 0.0
    total_amt = 0.0

    for idx, it in enumerate(items, start=1):
        if it.quantity is not None:
            total_qty += float(it.quantity)
        if it.amount is not None:
            total_amt += float(it.amount)
        tds: list[str] = []
        for f in active_fields:
            k = f.key
            if k == "sno":
                val: Any = idx
            elif k == "tamil_name":
                val = it.name_ta or ""
            elif k == "product_name":
                val = it.name_en or it.original_name or it.raw_line_text
            else:
                val = getattr(it, k, "")
            if val is None:
                val = ""
            elif isinstance(val, float):
                val = f"{val:,.2f}"
            align = " style='text-align:right;'" if f.type == "number" else ""
            tds.append(f"<td{align}>{html.escape(str(val))}</td>")
        body_rows.append(f"<tr>{''.join(tds)}</tr>")

    order_date = order.order_date.strftime("%Y-%m-%d") if order.order_date else "-"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html.escape(order.order_number)} - Print Preview</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:wght@600;700&family=IBM+Plex+Mono:wght@500&family=Noto+Sans+Tamil:wght@400;600&display=swap" rel="stylesheet" />
<style>
  @page {{ size: A4 portrait; margin: 14mm; }}
  body {{ font-family: 'Noto Sans Tamil', Arial, sans-serif; color: #1B1934; background: #FFFFFF; margin: 0; padding: 16px; }}
  .toolbar {{ margin-bottom: 12px; display: flex; gap: 8px; }}
  .print-btn {{ background: {header_bg}; color: #fff; border: none; padding: 8px 16px; cursor: pointer; font-weight: 600; border-radius: 4px; }}
  .header-band {{ background: {header_bg}; color: #F6F3EC; padding: 14px 18px; border-bottom: 3px solid {accent}; display: flex; justify-content: space-between; align-items: center; }}
  .header-band h1 {{ font-family: 'Bricolage Grotesque', Arial, sans-serif; margin: 0; font-size: 20px; }}
  .mono {{ font-family: 'IBM Plex Mono', Consolas, monospace; font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase; }}
  .meta-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 12px 0; padding: 10px; background: {zebra}; border: 1px solid #C9C6D8; font-size: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 8px; }}
  thead {{ display: table-header-group; }}
  tr {{ page-break-inside: avoid; }}
  th {{ background: {header_bg}; color: #F6F3EC; padding: 7px 8px; text-align: left; border: 1px solid #C9C6D8; }}
  td {{ padding: 6px 8px; border: 1px solid #C9C6D8; }}
  tbody tr:nth-child(even) {{ background: {zebra}; }}
  .totals {{ margin-top: 12px; border-top: 2px solid {accent}; border-bottom: 2px solid {accent}; padding: 8px 4px; display: flex; justify-content: flex-end; gap: 24px; font-weight: 700; }}
  .signatures {{ margin-top: 36px; display: flex; justify-content: space-between; font-size: 12px; }}
  .sig-box {{ width: 200px; border-top: 1px solid #1B1934; padding-top: 6px; text-align: center; }}
  .footer {{ margin-top: 24px; font-size: 10px; color: #5F5C72; text-align: center; border-top: 1px solid #C9C6D8; padding-top: 6px; }}
  @media print {{
    .toolbar {{ display: none; }}
    body {{ padding: 0; }}
  }}
</style>
</head>
<body>
  <div class="toolbar">
    <button class="print-btn" onclick="window.print()">Print A4</button>
  </div>
  <div class="header-band">
    <div>
      <h1>{html.escape(profile.client_display_name)}</h1>
      <div class="mono">A² Technologies · Order Slip</div>
    </div>
    <div style="text-align:right;">
      <div class="mono">Order No</div>
      <strong>{html.escape(order.order_number)}</strong>
    </div>
  </div>
  <div class="meta-grid">
    <div><span class="mono">Customer:</span> {html.escape(order.customer_name or '-')}</div>
    <div><span class="mono">Date:</span> {html.escape(order_date)}</div>
    <div><span class="mono">Status:</span> {html.escape(order.status.upper())}</div>
    <div><span class="mono">Language:</span> {html.escape(lang.upper())}</div>
    <div><span class="mono">Items:</span> {len(items)}</div>
    <div><span class="mono">Confidence:</span> {order.overall_confidence:.0%}</div>
  </div>
  <table>
    <thead><tr>{th_cells}</tr></thead>
    <tbody>{''.join(body_rows)}</tbody>
  </table>
  <div class="totals">
    <span>Total Qty: {total_qty:,.2f}</span>
    <span>Grand Total: {html.escape(profile.currency)} {total_amt:,.2f}</span>
  </div>
  <div style="margin-top:10px; font-size:12px;"><strong>Notes:</strong> {html.escape(order.notes or '-')}</div>
  <div class="signatures">
    <div class="sig-box">Customer Signature</div>
    <div class="sig-box">Authorised Signatory</div>
  </div>
  <div class="footer">
    Artificial Augment Technologies · www.artificialaugmenttechnologies.com · +91 93443 52823 · admin@artificialaugmenttechnologies.com
  </div>
</body>
</html>
"""
