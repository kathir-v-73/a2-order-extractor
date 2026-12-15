"""Token Usage & Cost Dashboard page (/usage)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ui.api_client import BackendUnavailableError, get_usage
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Token Usage", "Home > Orders > Token Usage", "pages/orders.py", back_label="Orders")

try:
    usage = get_usage()
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

m1, m2, m3, m4 = st.columns(4)
m1.metric("Tokens Today", f"{usage['today_tokens']:,}")
m2.metric("Cost Today", f"${usage['today_cost']:.4f}")
m3.metric("Tokens This Month", f"{usage['month_tokens']:,}")
m4.metric("Cache Hit Rate", f"{usage['cache_hit_rate']:.1%}")

st.subheader("Usage by model")
by_model = [
    {"model": m, **vals} for m, vals in usage.get("by_model", {}).items()
]
st.dataframe(pd.DataFrame(by_model), width="stretch")

st.subheader("Top expensive jobs")
st.dataframe(pd.DataFrame(usage.get("top_jobs", [])), width="stretch")

logs_df = pd.DataFrame(usage.get("recent_logs", []))
if not logs_df.empty:
    st.download_button(
        ":material/download: Export usage log CSV",
        data=logs_df.to_csv(index=False).encode("utf-8"),
        file_name="usage_log.csv",
        mime="text/csv",
        key="export_usage_csv_btn",
    )
