"""Bills Review & Export page (SMJ Supplier Bills / document mode)."""

from __future__ import annotations

import io
import math
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

from extraction_core.schemas_bills import get_populated_bill_columns
from ui.api_client import (
    BackendUnavailableError,
    confirm_bill,
    export_all_bills_excel,
    export_bill,
    export_bill_print_html,
    get_bill,
    get_job_image_bytes,
    list_bills,
    merge_bills,
    update_bill,
)
from ui.ui_helpers import render_backend_error, render_page_chrome

job_q = st.query_params.get("job")
doc_q = st.query_params.get("doc")
from_orders = st.query_params.get("from") == "orders" or (bool(doc_q) and not bool(job_q))

if from_orders:
    render_page_chrome("SMJ Supplier Bills — Review & Reconciliation", "Home > Orders > Supplier Bill", "pages/orders.py", back_label="Orders")
else:
    render_page_chrome("SMJ Supplier Bills — Review & Reconciliation", "Home > Upload > Supplier Bill", "pages/upload.py", back_label="Upload")

# Bulk filter bar
fc1, fc2, fc3 = st.columns([2, 2, 1], vertical_alignment="bottom")
with fc1:
    filter_party = st.text_input("Filter by customer / party", key="bills_filter_party")
with fc2:
    filter_date = st.text_input("Filter by date (YYYY-MM-DD)", key="bills_filter_date")
with fc3:
    if st.button("Clear filters", key="bills_clear_filters", width="stretch"):
        st.query_params.clear()
        st.rerun()

try:
    docs = list_bills(
        job_id=job_q,
        party_name=filter_party or None,
        doc_date=filter_date or None,
    )
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()
except Exception as exc:
    st.error(f"Could not load bills: {exc}")
    st.stop()

if not docs:
    st.info("No supplier bills found yet. Upload bill photos from Upload & Extract (Document type: Supplier bills).")
    st.stop()

doc_labels = [
    f"{d.get('doc_uid')} | {d.get('supplier_name') or 'Unknown'} | Bill #{d.get('doc_no') or '-'} | {d.get('party_name') or '-'} [{d.get('reconciliation_status', '').upper()}]"
    for d in docs
]
default_idx = 0
if doc_q:
    for i, d in enumerate(docs):
        if str(d["id"]) == str(doc_q) or d.get("doc_uid") == doc_q:
            default_idx = i
            break

sel_c1, sel_c2 = st.columns([4, 1], vertical_alignment="bottom")
with sel_c1:
    selected_label = st.selectbox("Select bill document", doc_labels, index=default_idx, key="bills_doc_select")
with sel_c2:
    st.download_button(
        ":material/table_view: Full Excel (All)",
        data=export_all_bills_excel(job_id=job_q),
        file_name=f"smj_bills_{job_q or 'all'}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bills_dl_all_excel",
        width="stretch",
    )
sel_summary = docs[doc_labels.index(selected_label)]

if len(docs) >= 2:
    if job_q:
        mc1, mc2 = st.columns([4, 1], vertical_alignment="center")
        with mc1:
            st.info(f"This upload currently has **{len(docs)} separate bill documents**. If these images are pages of the same bill, merge them into one.")
        with mc2:
            if st.button(":material/call_merge: Merge All Pages", type="primary", key="bills_merge_all_job_btn", width="stretch"):
                try:
                    merged = merge_bills([d["id"] for d in docs])
                    st.toast(f"Merged into {merged['doc_uid']} ({len(merged.get('lines', []))} lines).")
                    st.query_params["doc"] = str(merged["id"])
                    st.rerun()
                except BackendUnavailableError as exc:
                    render_backend_error(exc)
                except Exception as exc:
                    st.error(f"Could not merge bills: {exc}")
    with st.expander("Merge 2+ images / pages of the same supplier bill", expanded=False):
        st.caption("If pages of the same bill were split into separate documents, select them below and merge into one reconciled bill.")
        label_to_id = {lbl: d["id"] for lbl, d in zip(doc_labels, docs)}
        merge_choices = st.multiselect("Bills to merge", doc_labels, key="bills_merge_select")
        if st.button(":material/call_merge: Merge Selected Bills", key="bills_merge_btn", disabled=len(merge_choices) < 2):
            try:
                merged = merge_bills([label_to_id[lbl] for lbl in merge_choices])
                st.toast(f"Merged into {merged['doc_uid']} ({len(merged.get('lines', []))} lines).")
                st.query_params["doc"] = str(merged["id"])
                st.rerun()
            except BackendUnavailableError as exc:
                render_backend_error(exc)
            except Exception as exc:
                st.error(f"Could not merge bills: {exc}")

try:
    bill = get_bill(sel_summary["id"])
except BackendUnavailableError as exc:
    render_backend_error(exc)
    st.stop()
except Exception as exc:
    st.error(f"Could not load bill details: {exc}")
    st.stop()

hdr = bill.get("header", {})
totals = bill.get("totals", {})
lines = bill.get("lines", [])
is_confirmed = bill.get("status") == "confirmed"

# 1. Reconciliation status banner + Bill Header Card
rec_status = hdr.get("reconciliation_status", "warn")
if rec_status == "ok":
    st.success(f"Reconciliation: OK · Confidence: {hdr.get('overall_confidence', 0):.2f} · Status: {bill.get('status', 'draft').upper()}")
elif rec_status == "warn":
    st.warning(f"Reconciliation: WARN (check flagged rows) · Confidence: {hdr.get('overall_confidence', 0):.2f} · Status: {bill.get('status', 'draft').upper()}")
else:
    st.error(f"Reconciliation: FAIL (printed totals mismatch) · Confidence: {hdr.get('overall_confidence', 0):.2f} · Status: {bill.get('status', 'draft').upper()}")

with st.container(border=True):
    h1, h2, h3, h4 = st.columns(4)
    h1.metric("Supplier", hdr.get("supplier_name") or "-")
    h2.metric("Bill / Doc No", hdr.get("doc_no") or "-")
    h3.metric("Date", hdr.get("doc_date") or hdr.get("date_raw") or "-")
    bhav_str = f"{hdr['silver_rate']} ({hdr.get('silver_rate_unit') or ''})" if hdr.get("silver_rate") is not None else "-"
    h4.metric("Silver Rate (BHAV)", bhav_str)

    extra_meta = [
        ("Firm", hdr.get("firm_name")),
        ("City", hdr.get("city")),
        ("Mobile", hdr.get("mobile")),
        ("Doc Type", hdr.get("doc_type")),
        ("Serial No", hdr.get("serial_no")),
        ("Cust Code", hdr.get("cust_code")),
        ("Time", hdr.get("doc_time")),
        ("Header Notes", hdr.get("annotations")),
    ]
    present_extra = [(k, v) for k, v in extra_meta if v not in (None, "")]
    if present_extra:
        st.caption(" · ".join(f"**{k}:** {v}" for k, v in present_extra))

    party_edit = st.text_input(
        "Customer / Party Name",
        value=hdr.get("party_name") or "",
        disabled=is_confirmed,
        key=f"bill_party_{bill['id']}",
    )

# 2. View Mode & Per-Image Navigation (All Pages vs Per Image with Prev / Next / Jump)
src_imgs = bill.get("source_images") or []
view_mode = st.segmented_control(
    "View mode",
    ["All Pages (Merged)", "Per Image"],
    default="All Pages (Merged)",
    key=f"bills_view_mode_{bill['id']}",
) or "All Pages (Merged)"

active_img: str | None = None
display_lines = lines
if view_mode == "Per Image" and src_imgs:
    idx_key = f"bill_per_img_idx_{bill['id']}"
    if idx_key not in st.session_state:
        st.session_state[idx_key] = 0
    cur_idx = max(0, min(int(st.session_state[idx_key]), len(src_imgs) - 1))
    st.session_state[idx_key] = cur_idx

    # Image counts per source image
    counts_by_img = {im: sum(1 for r in lines if r.get("source_image") == im) for im in src_imgs}

    nav_prev, nav_mid, nav_next = st.columns([1, 5, 1], vertical_alignment="center")
    with nav_prev:
        if st.button("← Prev", key=f"bill_prev_img_{bill['id']}", disabled=cur_idx == 0, width="stretch"):
            st.session_state[idx_key] = cur_idx - 1
            st.rerun()
    with nav_next:
        if st.button("Next →", key=f"bill_next_img_{bill['id']}", disabled=cur_idx >= len(src_imgs) - 1, width="stretch"):
            st.session_state[idx_key] = cur_idx + 1
            st.rerun()
    with nav_mid:
        btn_cols = st.columns(len(src_imgs))
        for i, im in enumerate(src_imgs):
            is_cur = i == cur_idx
            if btn_cols[i].button(
                f"Img {i + 1} ({counts_by_img[im]})",
                key=f"bill_jump_img_{bill['id']}_{i}",
                type="primary" if is_cur else "secondary",
                width="stretch",
            ):
                st.session_state[idx_key] = i
                st.rerun()

    active_img = src_imgs[cur_idx]
    display_lines = [r for r in lines if r.get("source_image") == active_img]
    st.info(f"Image {cur_idx + 1} of {len(src_imgs)} (`{active_img}`) — **{len(display_lines)} lines** extracted from this image.")

# 3. Source Page Image BEFORE the table (full width, never overlaps tables)
with st.expander("Source Page Image (before table)", expanded=True):
    if src_imgs:
        ic1, ic2, ic3 = st.columns([3, 1, 2], vertical_alignment="bottom")
        with ic1:
            if active_img is not None:
                img_choice = active_img
                st.text_input("Active page image", value=active_img, disabled=True, key=f"bills_active_img_lbl_{bill['id']}")
            else:
                img_choice = st.selectbox("Page image", src_imgs, key="bills_img_select")
        rot_key = f"bill_rot_{bill['id']}_{img_choice}"
        if rot_key not in st.session_state:
            st.session_state[rot_key] = 0
        with ic2:
            if st.button(":material/rotate_right: Rotate 90°", key="bills_rotate_btn", width="stretch"):
                st.session_state[rot_key] = (st.session_state[rot_key] + 90) % 360
        with ic3:
            fit_mode = st.segmented_control("Image size", ["Fit width", "Compact (500px)"], default="Fit width", key="bills_img_size") or "Fit width"
        try:
            raw_img = get_job_image_bytes(bill["job_id"], img_choice)
            pil_img = Image.open(io.BytesIO(raw_img))
            deg = st.session_state[rot_key]
            if deg:
                pil_img = pil_img.rotate(-deg, expand=True)
            if fit_mode == "Fit width":
                st.image(pil_img, width="stretch", caption=f"{img_choice} (rot {deg}°)")
            else:
                st.image(pil_img, width=500, caption=f"{img_choice} (rot {deg}°)")
        except Exception as exc:
            st.warning(f"Image preview unavailable: {exc}")
    else:
        st.info("No source image recorded for this document.")

    if bill.get("duplicate_images_skipped"):
        st.caption(f"Duplicate photos skipped: {', '.join(bill['duplicate_images_skipped'])}")

# 4. Line Items Table (Dynamic Non-Empty Columns — only show populated bill columns + Corrected)
tc1, tc2 = st.columns([3, 1], vertical_alignment="bottom")
with tc1:
    st.subheader(f"Extracted Line Items ({len(display_lines)} rows)")
with tc2:
    show_all_cols = st.toggle("Show all empty columns", value=False, key="bills_show_empty_cols")

col_specs = get_populated_bill_columns(display_lines, include_empty=show_all_cols)
st.caption(f"Showing {len(col_specs)} populated columns for this view (all non-empty extracted fields preserved).")

df = pd.DataFrame(display_lines)
if "id" not in df.columns:
    df["id"] = None
for key, _lbl in col_specs:
    if key not in df.columns:
        df[key] = None

if "flags" in df.columns:
    df["flags_str"] = df["flags"].apply(lambda x: ", ".join(x) if isinstance(x, list) else (x or ""))
else:
    df["flags_str"] = ""

show_keys = ["id"] + [("flags_str" if k == "flags" else k) for k, _lbl in col_specs]
weight_keys = {"gross_wt", "less_wt", "net_wt", "fine_wt", "wt_c"}
pct_keys = {"touch_pct", "wastage_pct", "effective_touch_pct"}
money_keys = {"metal_rate", "labour_rate", "labour_amount", "fine_value_rs", "amount"}

col_config: dict[str, Any] = {"id": None}
for key, lbl in col_specs:
    col_k = "flags_str" if key == "flags" else key
    if key in {"line_no", "page_no", "pcs"}:
        col_config[col_k] = st.column_config.NumberColumn(lbl, format="%d")
    elif key in weight_keys | pct_keys | money_keys:
        col_config[col_k] = st.column_config.NumberColumn(lbl)
    else:
        col_config[col_k] = st.column_config.TextColumn(lbl)

disabled_cols = show_keys if is_confirmed else [c for c in ("id", "line_no", "page_no", "fine_value_rs", "flags_str") if c in show_keys]

edited_df = st.data_editor(
    df[show_keys],
    width="stretch",
    hide_index=True,
    disabled=disabled_cols,
    column_config=col_config,
    key=f"bills_editor_{bill['id']}",
)

# 4. Flagged Rows & Alt Readings
flagged = [r for r in lines if r.get("needs_review") or r.get("flags") or r.get("alt_reading")]
if flagged:
    with st.expander(f"Flagged / Alt-Reading Rows ({len(flagged)})", expanded=True):
        for r in flagged:
            c_txt, c_btn = st.columns([4, 1], vertical_alignment="center")
            with c_txt:
                st.write(
                    f"Line {r['line_no']} ({r.get('item_name') or '-'}) — "
                    f"Flags: `{', '.join(r.get('flags') or []) or 'needs_review'}` | "
                    f"Alt: `{r.get('alt_reading') or '-'}`"
                )
            with c_btn:
                if r.get("alt_reading") and not is_confirmed:
                    if st.button("Accept alt", key=f"alt_{bill['id']}_{r['id']}", width="stretch"):
                        update_bill(bill["id"], {"lines": [{"id": r["id"], "corrected": r["alt_reading"], "needs_review": False}]})
                        st.rerun()

# 5. Totals Reconciliation & Printed Balances (only populated metrics)
st.subheader("Totals Reconciliation")
rec_rows = []
checks = [
    ("Item Count", "item_count", "item_count_computed", None, 0),
    ("Total Pcs", "total_pcs", "total_pcs_computed", "total_pcs_delta", 0),
    ("Total Gross Wt (g)", "total_gross_wt", "total_gross_wt_computed", "total_gross_wt_delta", 0.15),
    ("Total Less Wt (g)", "total_less_wt", "total_less_wt_computed", "total_less_wt_delta", 0.15),
    ("Total Net Wt (g)", "total_net_wt", "total_net_wt_computed", "total_net_wt_delta", 0.15),
    ("Total Fine Wt (g)", "total_fine_wt", "total_fine_wt_computed", "total_fine_wt_delta", 0.15),
    ("Total Labour (INR)", "total_labour", "total_labour_computed", "total_labour_delta", 2.0),
    ("Total Amount (INR)", "total_amount", "total_amount_computed", "total_amount_delta", 2.0),
]
for label, p_k, c_k, d_k, tol in checks:
    pv = totals.get(p_k)
    cv = totals.get(c_k)
    if pv is None and cv is None:
        continue
    dv = totals.get(d_k) if d_k else ((cv - pv) if (pv is not None and cv is not None) else None)
    status_mark = "—"
    if pv is not None and dv is not None:
        status_mark = "✓" if abs(dv) <= tol else "✗"
    rec_rows.append({"Metric": label, "Printed": pv, "Computed": cv, "Delta": dv, "Match": status_mark})

if rec_rows:
    st.dataframe(pd.DataFrame(rec_rows), width="stretch", hide_index=True)

balance_fields = [
    ("Old Balance Fine (g)", totals.get("old_balance_fine")),
    ("Old Balance (INR)", totals.get("old_balance_rs")),
    ("Closing Balance Fine (g)", totals.get("closing_balance_fine")),
    ("Closing Balance (INR)", totals.get("closing_balance_rs")),
    ("Balance Side", totals.get("balance_side")),
    ("Cash Received (INR)", totals.get("cash_received")),
    ("GST (INR)", totals.get("gst_amount")),
    ("Discount (INR)", totals.get("discount")),
    ("Plus Wt (g)", totals.get("plus_wt")),
    ("Diff Wt (g)", totals.get("diff_wt")),
    ("EFP Wt (g)", totals.get("efp_wt")),
]
populated_bals = [(k, v) for k, v in balance_fields if v is not None]
if populated_bals:
    with st.container(border=True):
        st.caption("Printed Footer Balances & Adjustments")
        bcols = st.columns(min(len(populated_bals), 4))
        for idx, (k, v) in enumerate(populated_bals):
            bcols[idx % len(bcols)].metric(k, str(v))

# 6. Print Options & Action Bar
pop_print_cols = get_populated_bill_columns(lines, include_empty=False, include_corrected_if_empty=False)
label_by_key = {k: lbl for k, lbl in pop_print_cols}
key_by_label = {lbl: k for k, lbl in pop_print_cols}

with st.expander("Print Options (choose columns & sections to print)", expanded=False):
    selected_print_labels = st.multiselect(
        "Columns to print",
        options=[lbl for _k, lbl in pop_print_cols],
        default=[lbl for _k, lbl in pop_print_cols],
        key=f"bills_print_cols_{bill['id']}",
    )
    po1, po2, po3, po4, po5 = st.columns(5)
    with po1:
        inc_header = st.checkbox("Bill Metadata", value=True, key=f"bills_pr_hdr_{bill['id']}")
    with po2:
        inc_totals = st.checkbox("Totals & Balances", value=True, key=f"bills_pr_tot_{bill['id']}")
    with po3:
        inc_sigs = st.checkbox("Signatures", value=True, key=f"bills_pr_sig_{bill['id']}")
    with po4:
        inc_footer = st.checkbox("A² Footer", value=True, key=f"bills_pr_ftr_{bill['id']}")
    with po5:
        bw_print = st.checkbox("Black & white", value=False, key="bills_bw_print")

selected_print_keys = [key_by_label[lbl] for lbl in selected_print_labels if lbl in key_by_label]

b1, b2, b3, b4, b5, b6 = st.columns(6)
with b1:
    if not is_confirmed and st.button(":material/save: Save Edits", type="primary", key="bills_save_btn", width="stretch"):
        try:
            clean_records: list[dict[str, Any]] = []
            for rec in edited_df.to_dict(orient="records"):
                cleaned: dict[str, Any] = {}
                for k, v in rec.items():
                    if k == "flags_str":
                        continue
                    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                        cleaned[k] = None
                    else:
                        cleaned[k] = v
                clean_records.append(cleaned)
            update_bill(bill["id"], {"party_name": party_edit, "lines": clean_records})
            st.toast("Bill edits saved & re-reconciled.")
            st.rerun()
        except BackendUnavailableError as exc:
            render_backend_error(exc)
        except Exception as exc:
            st.error(f"Could not save edits: {exc}")
with b2:
    if not is_confirmed and st.button(":material/check_circle: Confirm & Lock", key="bills_confirm_btn", width="stretch"):
        try:
            confirm_bill(bill["id"])
            st.query_params.clear()
            st.session_state["flash_message"] = f"Bill {bill['doc_uid']} confirmed and locked."
            st.switch_page("pages/orders.py" if from_orders else "pages/upload.py")
        except BackendUnavailableError as exc:
            render_backend_error(exc)
with b3:
    if st.button(":material/print: Print Preview", key="bills_print_btn", width="stretch"):
        st.session_state[f"show_bill_print_{bill['id']}"] = True
with b4:
    st.download_button(
        ":material/table_view: Excel",
        data=export_bill(bill["id"], "excel"),
        file_name=f"{bill['doc_uid']}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="bills_dl_excel",
        width="stretch",
    )
with b5:
    st.download_button(
        ":material/csv: CSV",
        data=export_bill(bill["id"], "csv"),
        file_name=f"{bill['doc_uid']}.csv",
        mime="text/csv",
        key="bills_dl_csv",
        width="stretch",
    )
with b6:
    st.download_button(
        ":material/data_object: JSON",
        data=export_bill(bill["id"], "json"),
        file_name=f"{bill['doc_uid']}.json",
        mime="application/json",
        key="bills_dl_json",
        width="stretch",
    )

if st.session_state.get(f"show_bill_print_{bill['id']}"):
    try:
        print_html = export_bill_print_html(
            bill["id"],
            bw_mode=bw_print,
            columns=selected_print_keys or None,
            include_header=inc_header,
            include_totals=inc_totals,
            include_signatures=inc_sigs,
            include_footer=inc_footer,
        )
        components.html(print_html, height=780, scrolling=True)
    except BackendUnavailableError as exc:
        render_backend_error(exc)
