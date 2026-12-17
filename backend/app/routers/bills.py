"""API router for SMJ Supplier Bills (document mode)."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import require_api_key
from backend.app.db import get_db
from backend.app.models import (
    BillAuditLog,
    BillCorrection,
    BillDocument,
    BillLineRow,
    BillTotalRow,
    JobImage,
    utcnow,
)
from backend.app.services.export_bills import (
    generate_bills_csv,
    generate_bills_excel,
    generate_bills_json,
    generate_bills_print_html,
)
from extraction_core.schemas_bills import BillDocumentResult, BillHeader, BillLine, BillTotals
from extraction_core.validators_bills import reconcile_bill_document

router = APIRouter(prefix="/api/v1", tags=["bills"], dependencies=[Depends(require_api_key)])


class BillUpdatePayload(BaseModel):
    party_name: str | None = None
    lines: list[dict[str, Any]] | None = None


class BillMergePayload(BaseModel):
    doc_ids: list[int]


def _get_doc_by_id_or_uid(db: Session, doc_id: str) -> BillDocument:
    doc: BillDocument | None = None
    if doc_id.isdigit():
        doc = db.get(BillDocument, int(doc_id))
    if doc is None:
        doc = db.scalar(select(BillDocument).where(BillDocument.doc_uid == doc_id))
    if doc is None:
        raise HTTPException(status_code=404, detail="Bill document not found.")
    return doc


def _parse_json_field(val: Any, default: Any) -> Any:
    if val is None:
        return default
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return default
    return val


def _to_bill_result(db: Session, doc: BillDocument) -> BillDocumentResult:
    rows = db.scalars(
        select(BillLineRow).where(BillLineRow.document_id == doc.id).order_by(BillLineRow.line_no, BillLineRow.id)
    ).all()
    tot_row = db.scalar(select(BillTotalRow).where(BillTotalRow.document_id == doc.id))
    totals = BillTotals(**_parse_json_field(tot_row.totals_json if tot_row else None, {}))

    src_imgs = list(_parse_json_field(doc.source_images_json, []))
    dup_imgs = list(_parse_json_field(doc.duplicate_images_json, []))
    header = BillHeader(
        doc_id=doc.doc_uid,
        source_images=src_imgs,
        supplier_name=doc.supplier_name,
        doc_type=doc.doc_type,
        doc_no=doc.doc_no,
        serial_no=doc.serial_no,
        cust_code=doc.cust_code,
        doc_date=doc.doc_date,
        date_raw=doc.date_raw,
        doc_time=doc.doc_time,
        party_name=doc.party_name,
        firm_name=doc.firm_name,
        city=doc.city,
        mobile=doc.mobile,
        page_count=doc.page_count,
        silver_rate=float(doc.silver_rate) if doc.silver_rate is not None else None,
        silver_rate_unit=doc.silver_rate_unit,
        rate_basis_note=doc.rate_basis_note,
        annotations=doc.annotations,
        overall_confidence=float(doc.overall_confidence or 0.5),
        reconciliation_status=doc.reconciliation_status or "warn",
    )
    lines: list[BillLine] = []
    for r in rows:
        lines.append(
            BillLine(
                line_no=r.line_no,
                page_no=r.page_no,
                item_code=r.item_code,
                item_name=r.item_name,
                pcs=r.pcs,
                unit=r.unit,
                gross_wt=float(r.gross_wt) if r.gross_wt is not None else None,
                less_wt=float(r.less_wt) if r.less_wt is not None else None,
                net_wt=float(r.net_wt) if r.net_wt is not None else None,
                touch_pct=float(r.touch_pct) if r.touch_pct is not None else None,
                wastage_pct=float(r.wastage_pct) if r.wastage_pct is not None else None,
                effective_touch_pct=float(r.effective_touch_pct) if r.effective_touch_pct is not None else None,
                fine_wt=float(r.fine_wt) if r.fine_wt is not None else None,
                metal_rate=float(r.metal_rate) if r.metal_rate is not None else None,
                metal_rate_unit=r.metal_rate_unit,
                labour_rate=float(r.labour_rate) if r.labour_rate is not None else None,
                labour_basis=r.labour_basis,
                labour_amount=float(r.labour_amount) if r.labour_amount is not None else None,
                amount=float(r.amount) if r.amount is not None else None,
                fine_value_rs=float(r.fine_value_rs) if r.fine_value_rs is not None else None,
                remark=r.remark,
                wt_c=float(r.wt_c) if r.wt_c is not None else None,
                bag_wt_expr=r.bag_wt_expr,
                us_code=r.us_code,
                raw_row_text=r.raw_row_text,
                annotations=r.annotations,
                has_handwritten_overwrite=bool(r.has_handwritten_overwrite),
                corrected=r.corrected,
                confidence=float(r.confidence or 0.5),
                needs_review=bool(r.needs_review),
                review_reason=r.review_reason,
                alt_reading=r.alt_reading,
                source_image=r.source_image,
                flags=list(_parse_json_field(r.flags_json, [])),
            )
        )
    return BillDocumentResult(
        header=header,
        lines=lines,
        totals=totals,
        source_images=src_imgs,
        duplicate_images_skipped=dup_imgs,
    )


def _serialize_doc_detail(db: Session, doc: BillDocument) -> dict[str, Any]:
    res = _to_bill_result(db, doc)
    rows = db.scalars(
        select(BillLineRow).where(BillLineRow.document_id == doc.id).order_by(BillLineRow.line_no, BillLineRow.id)
    ).all()
    lines_out: list[dict[str, Any]] = []
    for db_r, schema_r in zip(rows, res.lines):
        d = schema_r.model_dump()
        d["id"] = db_r.id
        lines_out.append(d)
    return {
        "id": doc.id,
        "doc_uid": doc.doc_uid,
        "job_id": doc.job_id,
        "status": doc.status,
        "confirmed_at": doc.confirmed_at.isoformat() if doc.confirmed_at else None,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "header": res.header.model_dump(),
        "lines": lines_out,
        "totals": res.totals.model_dump(),
        "source_images": res.source_images,
        "duplicate_images_skipped": res.duplicate_images_skipped,
    }


@router.get("/bills")
def list_bills(
    job_id: str | None = None,
    party_name: str | None = None,
    doc_date: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(BillDocument).order_by(BillDocument.created_at.desc(), BillDocument.id.desc())
    if job_id:
        stmt = stmt.where(BillDocument.job_id == job_id)
    if status:
        stmt = stmt.where(BillDocument.status == status)
    if doc_date:
        stmt = stmt.where(BillDocument.doc_date == doc_date)
    docs = db.scalars(stmt).all()
    if party_name:
        needle = party_name.strip().lower()
        docs = [d for d in docs if needle in (d.party_name or "").lower() or needle in (d.firm_name or "").lower()]

    return [
        {
            "id": d.id,
            "doc_uid": d.doc_uid,
            "job_id": d.job_id,
            "supplier_name": d.supplier_name,
            "doc_type": d.doc_type,
            "doc_no": d.doc_no,
            "doc_date": d.doc_date,
            "party_name": d.party_name,
            "firm_name": d.firm_name,
            "reconciliation_status": d.reconciliation_status,
            "overall_confidence": float(d.overall_confidence or 0.5),
            "status": d.status,
            "page_count": d.page_count,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@router.post("/bills/merge")
def merge_bills(payload: BillMergePayload, db: Session = Depends(get_db)):
    """Merge 2+ separate bill documents (e.g. multi-page photos) into one reconciled bill."""
    unique_ids = list(dict.fromkeys(payload.doc_ids))
    if len(unique_ids) < 2:
        raise HTTPException(status_code=400, detail="Select at least 2 bill documents to merge.")
    docs = [db.get(BillDocument, did) for did in unique_ids]
    if any(d is None for d in docs):
        raise HTTPException(status_code=404, detail="One or more selected bill documents not found.")
    docs_clean: list[BillDocument] = [d for d in docs if d is not None]
    if any(d.status == "confirmed" for d in docs_clean):
        raise HTTPException(status_code=409, detail="Cannot merge confirmed/locked bills.")

    target = docs_clean[0]
    merged_sources: list[str] = list(_parse_json_field(target.source_images_json, []))
    merged_dups: list[str] = list(_parse_json_field(target.duplicate_images_json, []))
    merged_totals_dict: dict[str, Any] = dict(_parse_json_field(
        (db.scalar(select(BillTotalRow).where(BillTotalRow.document_id == target.id)) or BillTotalRow(totals_json="{}")).totals_json,
        {},
    ))

    header_fields = (
        "supplier_name", "doc_type", "doc_no", "serial_no", "cust_code",
        "doc_date", "date_raw", "doc_time", "party_name", "firm_name",
        "city", "mobile", "silver_rate", "silver_rate_unit", "rate_basis_note", "annotations",
    )

    for other in docs_clean[1:]:
        for hf in header_fields:
            if getattr(target, hf) in (None, "") and getattr(other, hf) not in (None, ""):
                setattr(target, hf, getattr(other, hf))
        for img_name in _parse_json_field(other.source_images_json, []):
            if img_name not in merged_sources:
                merged_sources.append(img_name)
        for dup_name in _parse_json_field(other.duplicate_images_json, []):
            if dup_name not in merged_dups:
                merged_dups.append(dup_name)
        other_tot = db.scalar(select(BillTotalRow).where(BillTotalRow.document_id == other.id))
        if other_tot:
            for tk, tv in _parse_json_field(other_tot.totals_json, {}).items():
                if not tk.endswith("_computed") and not tk.endswith("_delta") and tv is not None:
                    merged_totals_dict[tk] = tv

        # Move all lines from other -> target (never drop or merge lines)
        other_lines = db.scalars(
            select(BillLineRow).where(BillLineRow.document_id == other.id).order_by(BillLineRow.line_no, BillLineRow.id)
        ).all()
        for ol in other_lines:
            ol.document_id = target.id

    db.flush()
    target.source_images_json = json.dumps(merged_sources)
    target.duplicate_images_json = json.dumps(merged_dups)
    target.page_count = max(len(merged_sources), sum(d.page_count or 1 for d in docs_clean))

    # Re-number line_no 1..N across combined pages
    all_lines = db.scalars(
        select(BillLineRow).where(BillLineRow.document_id == target.id).order_by(BillLineRow.page_no, BillLineRow.line_no, BillLineRow.id)
    ).all()
    for idx, ln in enumerate(all_lines, start=1):
        ln.line_no = idx

    tot_row = db.scalar(select(BillTotalRow).where(BillTotalRow.document_id == target.id))
    if tot_row:
        tot_row.totals_json = json.dumps(merged_totals_dict)
    else:
        db.add(BillTotalRow(document_id=target.id, totals_json=json.dumps(merged_totals_dict)))

    for other in docs_clean[1:]:
        db.delete(other)
    db.flush()

    reconciled = reconcile_bill_document(_to_bill_result(db, target))
    target.reconciliation_status = reconciled.header.reconciliation_status
    target.overall_confidence = reconciled.header.overall_confidence
    for db_r, rec_r in zip(all_lines, reconciled.lines):
        db_r.fine_value_rs = rec_r.fine_value_rs
        db_r.flags_json = json.dumps(rec_r.flags)
        db_r.needs_review = rec_r.needs_review
        db_r.review_reason = rec_r.review_reason
        db_r.confidence = rec_r.confidence
    if tot_row:
        tot_row.totals_json = json.dumps(reconciled.totals.model_dump())

    db.add(BillAuditLog(document_id=target.id, field="merged_documents", new_value=json.dumps(unique_ids)))
    db.commit()
    return _serialize_doc_detail(db, target)


@router.get("/bills/export/excel")
def export_all_bills_excel(job_id: str | None = None, db: Session = Depends(get_db)):
    """Export all (or job-filtered) bill documents into one full 5-sheet Excel workbook."""
    stmt = select(BillDocument).order_by(BillDocument.created_at.desc(), BillDocument.id.desc())
    if job_id:
        stmt = stmt.where(BillDocument.job_id == job_id)
    docs = db.scalars(stmt).all()
    if not docs:
        raise HTTPException(status_code=404, detail="No bill documents found to export.")
    results = [_to_bill_result(db, d) for d in docs]
    data = generate_bills_excel(results)
    fname = f"smj_bills_{job_id or 'all'}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/bills/{doc_id}")
def get_bill(doc_id: str, db: Session = Depends(get_db)):
    doc = _get_doc_by_id_or_uid(db, doc_id)
    return _serialize_doc_detail(db, doc)


@router.put("/bills/{doc_id}")
def update_bill(doc_id: str, payload: BillUpdatePayload, db: Session = Depends(get_db)):
    doc = _get_doc_by_id_or_uid(db, doc_id)
    if doc.status == "confirmed":
        raise HTTPException(status_code=409, detail="Confirmed bill is locked and cannot be edited.")

    if payload.party_name is not None:
        old_party = doc.party_name
        doc.party_name = payload.party_name.strip() or None
        if old_party != doc.party_name:
            db.add(BillAuditLog(document_id=doc.id, field="party_name", old_value=str(old_party), new_value=str(doc.party_name)))

    editable_fields = (
        "item_code", "item_name", "pcs", "unit", "gross_wt", "less_wt", "net_wt",
        "touch_pct", "wastage_pct", "effective_touch_pct", "fine_wt", "metal_rate",
        "labour_rate", "labour_basis", "labour_amount", "amount", "corrected", "needs_review",
    )
    if payload.lines is not None:
        existing_rows = {
            r.id: r
            for r in db.scalars(select(BillLineRow).where(BillLineRow.document_id == doc.id)).all()
        }
        for item in payload.lines:
            row_id = item.get("id")
            if not row_id or row_id not in existing_rows:
                continue
            row = existing_rows[row_id]
            for fld in editable_fields:
                if fld not in item:
                    continue
                new_val = item[fld]
                if isinstance(new_val, str) and new_val == "":
                    new_val = None
                old_val = getattr(row, fld)
                changed = False
                if old_val is None and new_val is None:
                    changed = False
                elif old_val is None or new_val is None:
                    changed = True
                elif isinstance(old_val, (int, float)) or hasattr(old_val, "as_tuple"):
                    try:
                        changed = abs(float(old_val) - float(new_val)) > 1e-6
                    except (TypeError, ValueError):
                        changed = str(old_val) != str(new_val)
                else:
                    changed = str(old_val) != str(new_val)
                if changed:
                    db.add(
                        BillAuditLog(
                            document_id=doc.id,
                            bill_line_id=row.id,
                            field=fld,
                            old_value=None if old_val is None else str(old_val),
                            new_value=None if new_val is None else str(new_val),
                        )
                    )
                    db.add(
                        BillCorrection(
                            bill_line_id=row.id,
                            field_name=fld,
                            old_value=None if old_val is None else str(old_val),
                            new_value=None if new_val is None else str(new_val),
                        )
                    )
                    setattr(row, fld, new_val)

    db.flush()
    reconciled = reconcile_bill_document(_to_bill_result(db, doc))
    doc.reconciliation_status = reconciled.header.reconciliation_status
    doc.overall_confidence = reconciled.header.overall_confidence

    # Sync updated fine_value_rs, flags, needs_review back to rows
    db_rows = db.scalars(
        select(BillLineRow).where(BillLineRow.document_id == doc.id).order_by(BillLineRow.line_no, BillLineRow.id)
    ).all()
    for db_r, rec_r in zip(db_rows, reconciled.lines):
        db_r.fine_value_rs = rec_r.fine_value_rs
        db_r.flags_json = json.dumps(rec_r.flags)
        db_r.needs_review = rec_r.needs_review
        db_r.review_reason = rec_r.review_reason
        db_r.confidence = rec_r.confidence

    tot_row = db.scalar(select(BillTotalRow).where(BillTotalRow.document_id == doc.id))
    if tot_row:
        tot_row.totals_json = json.dumps(reconciled.totals.model_dump())
    else:
        db.add(BillTotalRow(document_id=doc.id, totals_json=json.dumps(reconciled.totals.model_dump())))

    db.commit()
    return _serialize_doc_detail(db, doc)


@router.post("/bills/{doc_id}/confirm")
def confirm_bill(doc_id: str, db: Session = Depends(get_db)):
    doc = _get_doc_by_id_or_uid(db, doc_id)
    doc.status = "confirmed"
    doc.confirmed_at = utcnow()
    db.commit()
    return {"id": doc.id, "doc_uid": doc.doc_uid, "status": doc.status, "confirmed_at": doc.confirmed_at.isoformat()}


@router.get("/bills/{doc_id}/export/{fmt}")
def export_bill(
    doc_id: str,
    fmt: str,
    bw_mode: bool = False,
    columns: str | None = None,
    include_header: bool = True,
    include_totals: bool = True,
    include_signatures: bool = True,
    include_footer: bool = True,
    db: Session = Depends(get_db),
):
    doc = _get_doc_by_id_or_uid(db, doc_id)
    res = _to_bill_result(db, doc)
    base_name = doc.doc_uid or f"bill_{doc.id}"
    fmt_l = fmt.lower()
    if fmt_l == "excel":
        data = generate_bills_excel([res])
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.xlsx"'},
        )
    if fmt_l == "csv":
        data = generate_bills_csv([res])
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.csv"'},
        )
    if fmt_l == "json":
        data = generate_bills_json([res])
        return Response(
            content=data,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.json"'},
        )
    if fmt_l == "print":
        col_list = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
        html_str = generate_bills_print_html(
            res,
            bw_mode=bw_mode,
            columns=col_list,
            include_header=include_header,
            include_totals=include_totals,
            include_signatures=include_signatures,
            include_footer=include_footer,
        )
        return Response(content=html_str, media_type="text/html; charset=utf-8")
    raise HTTPException(status_code=400, detail="Unsupported export format. Use excel, csv, json, or print.")


@router.get("/jobs/{job_id}/images/{image_name}")
def get_job_image(job_id: str, image_name: str, db: Session = Depends(get_db)):
    ji = db.scalar(
        select(JobImage).where(JobImage.job_id == job_id, JobImage.original_name == image_name)
    )
    if ji is None or not ji.stored_path:
        raise HTTPException(status_code=404, detail="Source image not found.")
    p = Path(ji.stored_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Source image file missing on disk.")
    mime, _ = mimetypes.guess_type(str(p))
    return Response(content=p.read_bytes(), media_type=mime or "image/jpeg")
