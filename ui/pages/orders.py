"""Orders list page (/orders?status=) combining Handwritten Orders and Supplier Bills."""

from __future__ import annotations

import streamlit as st

from ui.api_client import BackendUnavailableError, cancel_order, list_bills, list_orders
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Orders", "Home > Orders", "pages/upload.py", back_label="Upload")

fc1, fc2 = st.columns(2)
with fc1:
    type_filter = st.segmented_control(
        "Filter by type",
        options=["All", "Handwritten", "Supplier Bill"],
        default="All",
        key="orders_type_filter",
    ) or "All"
with fc2:
    status_param = st.query_params.get("status", "all")
    status_filter = st.segmented_control(
        "Filter by status",
        options=["all", "draft", "confirmed", "cancelled"],
        default=status_param if status_param in {"all", "draft", "confirmed", "cancelled"} else "all",
        key="orders_status_filter",
    ) or "all"

if status_filter != "all":
    st.query_params["status"] = status_filter
elif "status" in st.query_params:
    del st.query_params["status"]

try:
    orders = list_orders(None if status_filter == "all" else status_filter)
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

try:
    bills = list_bills()
except Exception:
    bills = []

combined: list[dict] = []
for o in orders:
    combined.append(
        {
            "kind": "Handwritten",
            "id": o["id"],
            "number": o["order_number"],
            "party": o.get("customer_name") or "-",
            "status": o["status"],
        }
    )

for b in bills:
    b_status = b.get("status") or "draft"
    if status_filter != "all" and b_status != status_filter:
        continue
    combined.append(
        {
            "kind": "Supplier Bill",
            "id": b["id"],
            "number": f"{b.get('doc_uid')} (Bill #{b.get('doc_no') or '-'})",
            "party": b.get("party_name") or b.get("supplier_name") or "-",
            "status": b_status,
        }
    )

if type_filter != "All":
    combined = [item for item in combined if item["kind"] == type_filter]

hw_count = sum(1 for item in combined if item["kind"] == "Handwritten")
bill_count = sum(1 for item in combined if item["kind"] == "Supplier Bill")

m1, m2, m3 = st.columns(3)
m1.metric("Total Orders Shown", len(combined))
m2.metric("Handwritten Orders", hw_count)
m3.metric("Supplier Bills", bill_count)

if not combined:
    st.info("No orders found.")
else:
    for item in combined:
        with st.container(border=True):
            c1, c2, c3, c4, c5, c6 = st.columns([2, 1.2, 2, 1, 1, 1])
            with c1:
                st.markdown(f"**{item['number']}**")
            with c2:
                st.caption(item["kind"])
            with c3:
                st.text(item["party"])
            with c4:
                st.caption(item["status"].upper())
            with c5:
                if item["kind"] == "Handwritten":
                    if st.button("Open", key=f"open_order_{item['id']}"):
                        st.switch_page("pages/order_detail.py", query_params={"order": str(item["id"])})
                else:
                    if st.button("Open", key=f"open_bill_{item['id']}"):
                        st.switch_page("pages/bills.py", query_params={"doc": str(item["id"]), "from": "orders"})
            with c6:
                if item["kind"] == "Handwritten" and item["status"] != "cancelled":
                    if st.button("Cancel", key=f"cancel_order_{item['id']}"):
                        cancel_order(item["id"])
                        st.toast(f"Order {item['number']} cancelled.")
                        st.rerun()
