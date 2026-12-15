"""Order Detail page (/order?order=ID)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ui.api_client import (
    BackendUnavailableError,
    cancel_order,
    export_excel,
    export_print_html,
    get_order_detail,
)
from ui.ui_helpers import render_backend_error, render_page_chrome

order_id = st.query_params.get("order")
if not order_id:
    st.query_params.clear()
    st.session_state["flash_message"] = "That item no longer exists."
    st.switch_page("pages/orders.py")

render_page_chrome("Order Detail", f"Home > Orders > {order_id}", "pages/orders.py", back_label="Orders")

try:
    detail = get_order_detail(order_id)
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

if detail is None:
    st.query_params.clear()
    st.session_state["flash_message"] = "That item no longer exists."
    st.switch_page("pages/orders.py")

order = detail["order"]
items = detail["items"]

m1, m2, m3, m4 = st.columns(4)
m1.metric("Order Number", order["order_number"])
m2.metric("Status", order["status"].upper())
m3.metric("Customer", order.get("customer_name") or "-")
m4.metric("Confidence", f"{order['overall_confidence']:.0%}")

default_lang = order.get("language") or "both"
if default_lang not in {"both", "en", "ta"}:
    default_lang = "both"
display_lang = st.segmented_control("Language", options=["both", "en", "ta"], default=default_lang, key="order_display_lang") or default_lang

LANG_COLUMNS = {
    "both": [("raw_line_text", "Raw Text"), ("name_en", "English"), ("name_ta", "Tamil"), ("name_tanglish", "Tanglish"), ("category", "Type"), ("quantity", "Quantity"), ("unit_price", "Price"), ("amount", "Total Amount")],
    "en": [("raw_line_text", "Raw Text"), ("name_en", "English"), ("category", "Type"), ("quantity", "Quantity"), ("unit_price", "Price"), ("amount", "Total Amount")],
    "ta": [("raw_line_text", "Raw Text"), ("name_ta", "Tamil"), ("category", "Type"), ("quantity", "Quantity"), ("unit_price", "Price"), ("amount", "Total Amount")],
}
specs = LANG_COLUMNS.get(display_lang, LANG_COLUMNS["both"])
visible_keys = [k for k, _ in specs]
col_config = {
    k: st.column_config.NumberColumn(lbl) if k in {"quantity", "unit_price", "amount"} else st.column_config.TextColumn(lbl)
    for k, lbl in specs
}
display_rows = []
for it in items:
    d = {k: it.get(k) for k in visible_keys}
    if d.get("amount") is None and d.get("quantity") is not None and d.get("unit_price") is not None:
        d["amount"] = round(float(d["quantity"]) * float(d["unit_price"]), 2)
    display_rows.append(d)
st.dataframe(pd.DataFrame(display_rows) if display_rows else pd.DataFrame(columns=visible_keys), column_config=col_config, width="stretch")

c1, c2, c3 = st.columns(3)
with c1:
    xlsx_bytes = export_excel(order["job_id"], language=order["language"])
    st.download_button(
        ":material/table_view: Download Excel",
        data=xlsx_bytes,
        file_name=f"{order['order_number']}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="order_download_excel",
    )
with c2:
    if st.button(":material/print: Print Preview", key="order_print_preview"):
        html_str = export_print_html(order["job_id"], language=order["language"])
        st.html(html_str, unsafe_allow_javascript=True)
with c3:
    if order["status"] != "cancelled":
        if st.button(":material/cancel: Cancel order", key="order_cancel_btn"):
            cancel_order(order["id"])
            st.rerun()
