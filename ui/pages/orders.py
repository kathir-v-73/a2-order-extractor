"""Orders list page (/orders?status=)."""

from __future__ import annotations

import streamlit as st

from ui.api_client import BackendUnavailableError, cancel_order, list_orders
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Orders", "Home > Orders", "pages/upload.py", back_label="Upload")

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

if not orders:
    st.info("No orders found.")
else:
    for o in orders:
        with st.container(border=True):
            c1, c2, c3, c4, c5 = st.columns([2, 2, 1, 1, 1])
            with c1:
                st.markdown(f"**{o['order_number']}**")
            with c2:
                st.text(o.get("customer_name") or "-")
            with c3:
                st.caption(o["status"].upper())
            with c4:
                if st.button("Open", key=f"open_order_{o['id']}"):
                    st.switch_page("pages/order_detail.py", query_params={"order": str(o["id"])})
            with c5:
                if o["status"] != "cancelled":
                    if st.button("Cancel", key=f"cancel_order_{o['id']}"):
                        cancel_order(o["id"])
                        st.toast(f"Order {o['order_number']} cancelled.")
                        st.rerun()
