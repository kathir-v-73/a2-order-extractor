"""Review & Edit page (/review?job=ID)."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from ui.api_client import (
    BackendUnavailableError,
    confirm_job,
    discard_job,
    export_excel,
    export_print_html,
    get_job,
    get_job_items,
    update_job_items,
)
from ui.ui_helpers import render_backend_error, render_page_chrome

job_id = st.query_params.get("job")
if not job_id:
    st.session_state["flash_message"] = "Select or upload a job first."
    st.switch_page("pages/upload.py")


@st.dialog("Leave with unsaved changes?")
def confirm_leave_dialog() -> None:
    st.write("The last autosave failed. Leave anyway?")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Leave", key="leave_anyway_btn"):
            st.session_state["last_autosave_failed"] = False
            st.switch_page("pages/upload.py")
    with c2:
        if st.button("Stay", key="stay_here_btn"):
            st.rerun()


@st.dialog("Discard draft?")
def confirm_discard_dialog(jid: str) -> None:
    st.write("This permanently deletes the draft order and its uploaded images.")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Yes, discard", type="primary", key="confirm_discard_yes"):
            discard_job(jid)
            st.query_params.clear()
            st.session_state["flash_message"] = "Draft discarded."
            st.switch_page("pages/upload.py")
    with c2:
        if st.button("Cancel", key="confirm_discard_no"):
            st.rerun()


# Custom Back button with unsaved-change guard
top_c1, top_c2 = st.columns([1, 6])
with top_c1:
    if st.button(":material/arrow_back: Upload", key="back_btn_Review"):
        if st.session_state.get("last_autosave_failed"):
            confirm_leave_dialog()
        else:
            st.query_params.clear()
            st.switch_page("pages/upload.py")
with top_c2:
    st.caption(f"Home > Upload > Review ({job_id})")

st.title("Review & Edit")

try:
    job = get_job(job_id)
    data = get_job_items(job_id)
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

if job is None or data is None:
    st.query_params.clear()
    st.session_state["flash_message"] = "That item no longer exists."
    st.switch_page("pages/upload.py")

order = data.get("order")
images = data.get("images", [])
merged_items = data.get("merged_items", [])
per_image_items = data.get("per_image_items", [])

# Live line counter (150 / 300 rules)
line_count = len(per_image_items)
st.caption(f"Lines: **{line_count} / 300**")
if 151 <= line_count <= 300:
    st.info("Large order (151–300 lines). Processed in chunks with zero truncation.", title="Large order")
elif line_count > 300:
    st.warning(
        f"This order has {line_count} lines (limit 300).",
        title="Order exceeds 300 lines",
    )
    sc1, sc2 = st.columns(2)
    with sc1:
        if st.button("Split into two orders", key="split_orders_btn"):
            st.toast("Order marked for split into Part 1 of 2 and Part 2 of 2.")
    with sc2:
        if st.button("Keep as one order", key="keep_one_order_btn"):
            st.toast("Confirmed keeping as a single order.")

# Bare number banner
bare_rows = [it for it in merged_items if it.get("bare_number") is not None]
if bare_rows and order and order.get("bare_number_meaning") == "ask":
    st.warning(f"These {len(bare_rows)} lines have a number with no unit. What does it mean?", title="Bare numbers detected")
    b1, b2, b3 = st.columns(3)
    with b1:
        if st.button("Quantity (pieces)", key="bare_qty_btn"):
            update_job_items(job_id, {"bare_number_meaning": "quantity"})
            st.rerun()
    with b2:
        if st.button("Weight (grams)", key="bare_wt_btn"):
            update_job_items(job_id, {"bare_number_meaning": "weight"})
            st.rerun()
    with b3:
        st.caption("Or edit each row manually below.")

ctrl_c1, ctrl_c2 = st.columns(2)
with ctrl_c1:
    view_mode = st.segmented_control("View", options=["Merged", "Per-image"], default="Merged", key="review_view_mode") or "Merged"
with ctrl_c2:
    default_lang = (order or {}).get("language") or "both"
    if default_lang not in {"both", "en", "ta"}:
        default_lang = "both"
    display_lang = st.segmented_control("Language", options=["both", "en", "ta"], default=default_lang, key="review_display_lang") or default_lang

if view_mode == "Per-image":
    st.caption(f"Uploaded images: {len(images)}")
    image_ids = [im["id"] for im in images]
    if image_ids:
        if st.session_state.get("selected_per_image_id") not in image_ids:
            st.session_state["selected_per_image_id"] = image_ids[0]
        cols_per_row = min(len(images), 4)
        for row_start in range(0, len(images), cols_per_row):
            btn_cols = st.columns(cols_per_row)
            for offset, im in enumerate(images[row_start : row_start + cols_per_row]):
                img_idx = row_start + offset + 1
                img_name = im.get("original_name") or f"Image {img_idx}"
                is_selected = st.session_state.get("selected_per_image_id") == im["id"]
                with btn_cols[offset]:
                    if st.button(
                        f"Image {img_idx}: {img_name}",
                        key=f"per_image_btn_{im['id']}",
                        type="primary" if is_selected else "secondary",
                        use_container_width=True,
                    ):
                        st.session_state["selected_per_image_id"] = im["id"]
                        st.rerun()

search_q = st.text_input("Filter rows", placeholder="Search by name or raw text...", key="review_search")

if view_mode == "Merged":
    rows = merged_items
else:
    selected_image_id = st.session_state.get("selected_per_image_id")
    if images and selected_image_id is not None:
        rows = [r for r in per_image_items if r.get("image_id") == selected_image_id]
    else:
        rows = per_image_items
if search_q:
    q_low = search_q.lower()
    rows = [
        r for r in rows
        if q_low in str(r.get("name_en", "")).lower()
        or q_low in str(r.get("name_ta", "")).lower()
        or q_low in str(r.get("raw_line_text", "")).lower()
    ]

LANG_COLUMNS = {
    "both": [
        ("raw_line_text", "Raw Text"),
        ("extracted_number", "Extracted Number"),
        ("name_en", "English"),
        ("name_ta", "Tamil"),
        ("name_tanglish", "Tanglish"),
        ("category", "Type"),
        ("quantity", "Quantity"),
        ("unit_price", "Price"),
        ("amount", "Total Amount"),
    ],
    "en": [
        ("raw_line_text", "Raw Text"),
        ("extracted_number", "Extracted Number"),
        ("name_en", "English"),
        ("category", "Type"),
        ("quantity", "Quantity"),
        ("unit_price", "Price"),
        ("amount", "Total Amount"),
    ],
    "ta": [
        ("raw_line_text", "Raw Text"),
        ("extracted_number", "Extracted Number"),
        ("name_ta", "Tamil"),
        ("category", "Type"),
        ("quantity", "Quantity"),
        ("unit_price", "Price"),
        ("amount", "Total Amount"),
    ],
}

col_specs = LANG_COLUMNS.get(display_lang, LANG_COLUMNS["both"])
visible_keys = [k for k, _lbl in col_specs]
col_config = {
    k: st.column_config.NumberColumn(lbl, disabled=(k in {"amount", "extracted_number"})) if k in {"extracted_number", "quantity", "unit_price", "amount"} else st.column_config.TextColumn(lbl)
    for k, lbl in col_specs
}

row_ids = [r.get("id") for r in rows]
row_confs = [r.get("confidence", 0.0) for r in rows]
display_rows = []
for r in rows:
    row_dict = {k: r.get(k) for k in visible_keys}
    if row_dict.get("extracted_number") is None:
        if r.get("bare_number") is not None:
            row_dict["extracted_number"] = r.get("bare_number")
        elif r.get("quantity") is not None:
            row_dict["extracted_number"] = r.get("quantity")
        else:
            m = re.search(r"(\d+(?:\.\d+)?)\s*$", str(r.get("raw_line_text") or ""))
            row_dict["extracted_number"] = float(m.group(1)) if m else None
    if row_dict.get("amount") is None and row_dict.get("quantity") is not None and row_dict.get("unit_price") is not None:
        row_dict["amount"] = round(float(row_dict["quantity"]) * float(row_dict["unit_price"]), 2)
    display_rows.append(row_dict)
df = pd.DataFrame(display_rows) if display_rows else pd.DataFrame(columns=visible_keys)

if view_mode == "Merged":
    edited_df = st.data_editor(
        df,
        column_config=col_config,
        width="stretch",
        num_rows="fixed",
        key="review_editor",
    )
else:
    st.dataframe(df, column_config=col_config, width="stretch")
    edited_df = df

def _df_to_json_records(frame: pd.DataFrame, ids: list | None = None, confs: list | None = None) -> list[dict]:
    """Convert DataFrame to JSON-safe dicts with original DB id and replacing NaN/NA/inf with None."""
    import math

    records = frame.to_dict(orient="records")
    cleaned: list[dict] = []
    for idx, row in enumerate(records):
        out: dict = {}
        if ids is not None and idx < len(ids) and ids[idx] is not None:
            out["id"] = ids[idx]
        if confs is not None and idx < len(confs):
            out["confidence"] = confs[idx]
        for k, v in row.items():
            if k == "extracted_number":
                continue
            if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
                out[k] = None
            elif pd.isna(v) if not isinstance(v, (list, dict)) else False:
                out[k] = None
            else:
                out[k] = v
        cleaned.append(out)
    return cleaned


a1, a2, a3, a4 = st.columns(4)
with a1:
    if st.button(":material/save: Save draft", key="save_draft_btn"):
        try:
            update_job_items(job_id, {"items": _df_to_json_records(edited_df, row_ids, row_confs), "language": display_lang})
            st.session_state["last_autosave_failed"] = False
            st.toast("Draft saved.")
        except BackendUnavailableError as exc:
            st.session_state["last_autosave_failed"] = True
            render_backend_error(exc)

with a2:
    if st.button(":material/done_all: Accept all high-confidence", key="accept_high_conf_btn"):
        try:
            records = _df_to_json_records(edited_df, row_ids, row_confs)
            for r in records:
                if float(r.get("confidence", 0.0) or 0.0) >= 0.8:
                    r["needs_review"] = False
            update_job_items(job_id, {"items": records, "language": display_lang})
            st.rerun()
        except BackendUnavailableError as exc:
            render_backend_error(exc)

with a3:
    if st.button(":material/check_circle: Confirm order", type="primary", key="confirm_order_btn"):
        try:
            if view_mode == "Merged" and order and order.get("status") != "confirmed":
                update_job_items(job_id, {"items": _df_to_json_records(edited_df, row_ids, row_confs), "language": display_lang})
            res = confirm_job(job_id)
            st.switch_page("pages/order_detail.py", query_params={"order": str(res["order_id"])})
        except BackendUnavailableError as exc:
            render_backend_error(exc)

with a4:
    if st.button(":material/delete: Discard draft", key="discard_draft_btn"):
        confirm_discard_dialog(job_id)

# Export bar
lang_choice = (order or {}).get("language", "both")
ex1, ex2 = st.columns(2)
with ex1:
    if merged_items:
        xlsx_bytes = export_excel(job_id, language=lang_choice)
        st.download_button(
            ":material/table_view: Download Excel",
            data=xlsx_bytes,
            file_name=f"{(order or {}).get('order_number', job_id)}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="download_excel_review",
        )
with ex2:
    if st.button(":material/print: Open Print Preview", key="print_preview_review_btn"):
        html_str = export_print_html(job_id, language=lang_choice)
        st.html(html_str, unsafe_allow_javascript=True)
