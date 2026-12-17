"""Streamlit multipage entrypoint using st.navigation with explicit url_path for every page."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st

st.set_page_config(page_title="A² Order Extractor", layout="wide")

upload_page = st.Page("pages/upload.py", title="Upload & Extract", icon=":material/upload_file:", url_path="upload", default=True)
review_page = st.Page("pages/review.py", title="Review & Edit", icon=":material/edit_note:", url_path="review")
bills_page = st.Page("pages/bills.py", title="Supplier Bills", icon=":material/receipt:", url_path="bills", visibility="hidden")
orders_page = st.Page("pages/orders.py", title="Orders", icon=":material/receipt_long:", url_path="orders")
order_detail_page = st.Page("pages/order_detail.py", title="Order Detail", icon=":material/description:", url_path="order", visibility="hidden")
catalogue_page = st.Page("pages/catalogue.py", title="Catalogue", icon=":material/menu_book:", url_path="catalogue")
usage_page = st.Page("pages/usage.py", title="Token Usage", icon=":material/monitoring:", url_path="usage")
settings_page = st.Page("pages/settings.py", title="Settings", icon=":material/settings:", url_path="settings")

pg = st.navigation(
    [
        upload_page,
        review_page,
        bills_page,
        orders_page,
        order_detail_page,
        catalogue_page,
        usage_page,
        settings_page,
    ]
)
pg.run()
