"""Shared UI helpers: page registry, breadcrumbs, Back buttons, and backend-down error panel."""

from __future__ import annotations

import streamlit as st

from ui.api_client import BackendUnavailableError


def render_page_chrome(title: str, breadcrumb: str, back_page: str, back_label: str = "Back") -> None:
    """Render consistent Back button and breadcrumb at the top of every page."""
    cols = st.columns([1, 6])
    with cols[0]:
        if st.button(f":material/arrow_back: {back_label}", key=f"back_btn_{title}"):
            st.switch_page(back_page)
    with cols[1]:
        st.caption(breadcrumb)
    st.title(title)

    flash = st.session_state.pop("flash_message", None)
    if flash:
        st.toast(flash)


def render_backend_error(exc: BackendUnavailableError) -> None:
    """Show a clean error panel with a Retry button, never a stack trace."""
    st.error(f"Backend service is currently unreachable. {exc}", title="Connection error")
    if st.button(":material/refresh: Retry", key="retry_backend_btn"):
        st.rerun()
