"""Standalone Image Compressor Tool page (/compressor)."""

from __future__ import annotations

import base64

import streamlit as st

from ui.api_client import BackendUnavailableError, compress_file
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Compressor Tool", "Home > Upload > Compressor Tool", "pages/upload.py", back_label="Upload")

col_a, col_b, col_c = st.columns(3)
max_side = col_a.slider("Max longest side (px)", 800, 3000, 2000, step=100, key="comp_max_side")
deskew = col_b.checkbox("Deskew", value=True, key="comp_deskew")
binarise = col_c.checkbox("Binarise", value=False, key="comp_binarise")

up = st.file_uploader("Upload image to inspect compression", type=["jpg", "jpeg", "png", "webp", "heic"], key="comp_uploader")
if up is not None:
    raw = up.getvalue()
    try:
        res = compress_file(up.name, raw, max_image_side=max_side, binarise=binarise, deskew=deskew)
    except BackendUnavailableError as exc:
        render_backend_error(exc)
        st.stop()

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Before", f"{res['before_bytes'] / 1024:.1f} KB")
    m2.metric("After", f"{res['after_bytes'] / 1024:.1f} KB")
    m3.metric("Savings", f"{res['savings_percent']}%")
    m4.metric("Est. Tokens", str(res["estimated_tokens"]))

    view = st.segmented_control("Quality A/B comparison", options=["Side by side", "Original", "Compressed"], default="Side by side", key="comp_ab") or "Side by side"
    comp_bytes = base64.b64decode(res["compressed_b64"])

    if view == "Side by side":
        left, right = st.columns(2)
        left.image(raw, caption="Original")
        right.image(comp_bytes, caption="Compressed")
    elif view == "Original":
        st.image(raw, caption="Original")
    else:
        st.image(comp_bytes, caption="Compressed")
