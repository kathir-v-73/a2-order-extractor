"""Catalogue & Aliases management page (/catalogue)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ui.api_client import (
    BackendUnavailableError,
    create_alias,
    delete_alias,
    get_catalogue,
    get_profiles,
    patch_alias,
)
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Catalogue", "Home > Orders > Catalogue", "pages/orders.py", back_label="Orders")

try:
    order_profiles = [p["name"] for p in get_profiles() if p.get("mode", "order") == "order"] or ["jewellery"]
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

if len(order_profiles) > 1:
    profile_name = st.segmented_control("Profile", options=order_profiles, default=order_profiles[0], key="cat_profile") or order_profiles[0]
else:
    profile_name = order_profiles[0]

try:
    data = get_catalogue(profile_name)
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

items = data.get("items", [])
aliases = data.get("aliases", [])
unverified = [a for a in aliases if not a["verified"]]

st.caption(f"Items: {len(items)} · Total aliases: {len(aliases)} · Unverified: {len(unverified)}")

if unverified:
    st.subheader("Unverified aliases")
    for al in unverified[:15]:
        c1, c2, c3 = st.columns([4, 1, 1])
        with c1:
            st.text(f"{al['alias_text']} ({al['kind']})")
        with c2:
            if st.button("Verify", key=f"verify_al_{al['id']}"):
                try:
                    patch_alias(al["id"], verified=True)
                    st.rerun()
                except BackendUnavailableError as exc:
                    render_backend_error(exc)
        with c3:
            if st.button("Delete", key=f"del_al_{al['id']}"):
                try:
                    delete_alias(al["id"])
                    st.rerun()
                except BackendUnavailableError as exc:
                    render_backend_error(exc)

with st.form("add_alias_form"):
    st.subheader("Add learned alias")
    item_options = {f"{it['english_name']} ({it['tamil_name']})": it["id"] for it in items}
    chosen_label = st.selectbox("Catalogue item", list(item_options.keys()) or ["(none)"])
    new_alias = st.text_input("Alias text")
    submitted = st.form_submit_button("Save as alias")
    if submitted and new_alias.strip() and chosen_label in item_options:
        try:
            create_alias(item_options[chosen_label], new_alias.strip())
            st.toast("Alias saved.")
            st.rerun()
        except BackendUnavailableError as exc:
            render_backend_error(exc)

st.subheader("All catalogue items")
st.dataframe(pd.DataFrame(items), width="stretch")
