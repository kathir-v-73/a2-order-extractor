"""Upload & Extract page (/upload)."""

from __future__ import annotations

import hashlib

import streamlit as st

from ui.api_client import (
    BackendUnavailableError,
    cancel_job,
    create_job,
    discard_job,
    format_api_error,
    get_job,
    get_profiles,
)
from ui.ui_helpers import render_backend_error, render_page_chrome

render_page_chrome("Upload & Extract", "Home > Upload & Extract", "pages/orders.py", back_label="Orders")

if "staged_files" not in st.session_state:
    st.session_state["staged_files"] = []  # list of {"name": str, "bytes": bytes, "hash": str}

try:
    profiles = get_profiles()
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()

doc_mode = st.radio(
    "Document type",
    ["Handwritten orders", "Supplier bills"],
    index=0,
    horizontal=True,
    key="upload_doc_mode",
)

profile_names = [p["name"] for p in profiles if p.get("mode", "order") == "order"] or ["jewellery"]
if doc_mode == "Supplier bills":
    selected_profile = "smj_bills"
    st.info("Mode: **SMJ Supplier Bills** (`smj_bills`) — extracts multi-column bill headers, weights, rates, totals & reconciliation.")
else:
    default_idx = profile_names.index("jewellery") if "jewellery" in profile_names else 0
    selected_profile = st.selectbox("Business profile", profile_names, index=default_idx, key="upload_profile")
prof_obj = next((p for p in profiles if p["name"] == selected_profile), {})

col_a, col_b = st.columns(2)
with col_a:
    out_lang = st.segmented_control(
        "Output language",
        options=["en", "ta", "both"],
        default=prof_obj.get("default_output_language", "both"),
        key="upload_lang",
    ) or "both"
with col_b:
    cust_label = "Customer name override (optional)" if doc_mode == "Supplier bills" else "Customer name (optional)"
    customer_name = st.text_input(cust_label, key="upload_customer")

with st.expander("Preprocessing & merge rules", expanded=False):
    st.caption(f"Merge key: {', '.join(prof_obj.get('merge_key', []))}")
    binarise = st.checkbox("Binarise image (off by default)", value=False, key="upload_binarise")
    deskew = st.checkbox("Deskew tilted pages", value=True, key="upload_deskew")
    bare_meaning = st.selectbox(
        "Bare numbers without unit",
        options=["ask", "quantity", "weight"],
        index=0,
        key="upload_bare_meaning",
    )

st.session_state.setdefault("uploader_nonce", 0)
with st.container(border=True):
    st.caption("Drag & drop multiple photos anywhere inside the box below, or click **Browse files**.")
    uploaded = st.file_uploader(
        "Drag and drop order / bill photos",
        type=["jpg", "jpeg", "png", "webp", "heic"],
        accept_multiple_files=True,
        key=f"upload_files_widget_{st.session_state['uploader_nonce']}",
    )
if uploaded:
    existing_keys = {(f["name"], f["hash"]) for f in st.session_state["staged_files"]}
    for uf in uploaded:
        raw = uf.getvalue()
        h = hashlib.sha256(raw).hexdigest()
        if (uf.name, h) not in existing_keys:
            st.session_state["staged_files"].append({"name": uf.name, "bytes": raw, "hash": h})
            existing_keys.add((uf.name, h))

staged: list[dict] = st.session_state["staged_files"]
if staged:
    # Duplicate image hash warning
    seen_hashes: dict[str, int] = {}
    dup_indices: list[int] = []
    for idx, f in enumerate(staged):
        if f["hash"] in seen_hashes:
            dup_indices.append(idx)
        else:
            seen_hashes[f["hash"]] = idx

    if dup_indices:
        st.warning(f"Detected {len(dup_indices)} duplicate image(s) with identical content.", title="Duplicate image")
        d_col1, d_col2 = st.columns(2)
        with d_col1:
            if st.button("Remove duplicate", key="remove_dup_btn"):
                st.session_state["staged_files"] = [f for i, f in enumerate(staged) if i not in dup_indices]
                st.rerun()
        with d_col2:
            st.caption("Or keep both and continue.")

    hdr_l, hdr_r = st.columns([4, 1])
    with hdr_l:
        st.subheader(f"Staged images ({len(staged)})")
    with hdr_r:
        if st.button("Clear all", key="clear_all_btn"):
            st.session_state["staged_files"] = []
            st.session_state["uploader_nonce"] += 1
            st.rerun()

    for idx, f in enumerate(staged):
        c1, c2, c3 = st.columns([4, 2, 1])
        with c1:
            st.text(f["name"])
        with c2:
            st.caption(f"{len(f['bytes']) / 1024:.1f} KB")
        with c3:
            if st.button("✕", key=f"rm_img_{idx}_{f['hash'][:8]}"):
                st.session_state["staged_files"].pop(idx)
                st.rerun()

    if st.button(":material/play_arrow: Start extraction", type="primary", key="start_extract_btn"):
        try:
            resp = create_job(
                files=[(f["name"], f["bytes"]) for f in staged],
                profile_name=selected_profile,
                output_language=out_lang,
                binarise=binarise,
                deskew=deskew,
                bare_number_meaning=bare_meaning,
                customer_name=customer_name,
            )
            st.session_state["active_job_id"] = resp["job_id"]
            st.session_state["staged_files"] = []
            st.session_state["uploader_nonce"] += 1
            st.info(
                f"Estimated tokens: {resp['estimated_tokens']} · Estimated cost: ${resp['estimated_cost']:.4f}",
                title="Extraction started",
            )
            st.rerun()
        except BackendUnavailableError as exc:
            render_backend_error(exc)
        except Exception as exc:
            st.error(format_api_error(exc), title="Could not start extraction")


@st.dialog("Cancel extraction?")
def confirm_cancel_dialog(job_id: str) -> None:
    st.write("No new paid Gemini calls will start after cancelling.")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Yes, cancel", type="primary", key="confirm_cancel_yes"):
            cancel_job(job_id)
            st.rerun()
    with c2:
        if st.button("Keep running", key="confirm_cancel_no"):
            st.rerun()


active_job_id = st.session_state.get("active_job_id") or st.query_params.get("job")
if active_job_id:
    @st.fragment(run_every=2)
    def _poll_job() -> None:
        try:
            job = get_job(active_job_id)
        except BackendUnavailableError as exc:
            render_backend_error(exc)
        except Exception as exc:
            st.error(format_api_error(exc), title="Could not start extraction")
            return

        if job is None:
            st.warning("That item no longer exists.")
            st.session_state.pop("active_job_id", None)
            return

        status = job["status"]
        pct = job.get("progress_percent", 0)
        st.progress(pct / 100.0, text=f"Status: {status.upper()} ({pct}%) · {job.get('lines_count', 0)} lines")

        if status in {"queued", "running", "cancelling"}:
            if st.button(":material/cancel: Cancel extraction", key="cancel_extract_btn"):
                confirm_cancel_dialog(active_job_id)
        elif status == "cancelled":
            st.warning(
                f"Cancelled. Pages: {job['image_count']} · Lines read: {job['lines_count']} · Tokens: {job['total_tokens']}",
                title="Job cancelled",
            )
            k1, k2 = st.columns(2)
            with k1:
                if st.button("Keep partial results", key="keep_partial_btn"):
                    st.session_state.pop("active_job_id", None)
                    st.switch_page("pages/review.py", query_params={"job": active_job_id})
            with k2:
                if st.button("Discard everything", key="discard_cancelled_btn"):
                    discard_job(active_job_id)
                    st.session_state.pop("active_job_id", None)
                    st.session_state["flash_message"] = "Job discarded."
                    st.rerun()
        elif status in {"review", "partial", "confirmed"}:
            st.session_state.pop("active_job_id", None)
            st.session_state["staged_files"] = []
            st.session_state["uploader_nonce"] += 1
            if job.get("profile_name") == "smj_bills" or selected_profile == "smj_bills":
                st.switch_page("pages/bills.py", query_params={"job": active_job_id})
            else:
                st.switch_page("pages/review.py", query_params={"job": active_job_id})
        elif status == "failed":
            st.error(job.get("error_message") or "Extraction could not be completed. Please try again later.", title="Extraction failed")
            if st.button("Clear & try again", key="clear_failed_job_btn"):
                st.session_state.pop("active_job_id", None)
                st.rerun()

    _poll_job()
