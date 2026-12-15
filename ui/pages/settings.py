"""Settings & System Health page (/settings)."""

from __future__ import annotations

import streamlit as st

from ui.api_client import BackendUnavailableError, get_profiles, health_check
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Settings", "Home > Upload > Settings", "pages/upload.py", back_label="Upload")

try:
    health = health_check()
    profiles = get_profiles()
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

st.success(f"Backend status: {health['status']} · Database: {health['database']}", title="System health")
st.subheader("Loaded business profiles")
for p in profiles:
    with st.expander(f"{p['client_display_name']} ({p['name']})", expanded=False):
        st.json({"order_prefix": p["order_prefix"], "currency": p["currency"], "merge_key": p["merge_key"]})
