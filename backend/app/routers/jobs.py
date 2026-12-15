"""Job upload, status polling, cancel, discard, item editing, confirm, and export endpoints."""

from __future__ import annotations

import base64
import hashlib
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.auth import require_api_key
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import (
    AuditLog,
    Client,
    ExtractedLine,
    ExtractionCache,
    Job,
    JobImage,
    Order,
    OrderItem,
    OrderItemSource,
    utcnow,
)
from backend.app.services.export_excel import generate_order_excel
from backend.app.services.export_print import generate_order_print_html
from backend.app.services.job_runner import generate_next_order_number, start_job_thread
from extraction_core.preprocess import (
    ImageValidationError,
    PreprocessOptions,
    compress_image,
    estimate_image_tokens,
    validate_image_bytes,
)
from extraction_core.profile import load_profile
from extraction_core.schemas import ExtractionOptions
from extraction_core.tokens import estimate_cost

router = APIRouter(prefix="/api/v1", tags=["jobs"], dependencies=[Depends(require_api_key)])


class ItemUpdatePayload(BaseModel):
    items: list[dict[str, Any]] | None = None
    bare_number_meaning: str | None = None
    customer_name: str | None = None
    notes: str | None = None
    language: str | None = None


@router.post("/compress")
async def compress_endpoint(
    file: UploadFile = File(...),
    max_image_side: int = Form(2000),
    binarise: bool = Form(False),
    deskew: bool = Form(True),
):
    raw = await file.read()
    try:
        res = compress_image(raw, max_image_side=max_image_side, binarise=binarise, deskew=deskew)
    except ImageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "original_name": file.filename or "upload.jpg",
        "image_hash": res.image_hash,
        "before_bytes": res.before_bytes,
        "after_bytes": res.after_bytes,
        "savings_percent": res.savings_percent,
        "estimated_tokens": res.estimated_tokens,
        "width": res.width,
        "height": res.height,
        "compressed_b64": base64.b64encode(res.compressed_bytes).decode("ascii"),
    }


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def create_job(
    files: list[UploadFile] = File(...),
    profile_name: str = Form("jewellery"),
    output_language: str = Form("both"),
    binarise: bool = Form(False),
    deskew: bool = Form(True),
    bare_number_meaning: str = Form("ask"),
    customer_name: str = Form(""),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if not files:
        raise HTTPException(status_code=400, detail="At least one image file is required.")
    if len(files) > settings.max_images_per_job:
        raise HTTPException(
            status_code=400,
            detail=f"Too many images ({len(files)}). Max allowed per job is {settings.max_images_per_job}.",
        )

    try:
        profile = load_profile(profile_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    client = db.scalar(select(Client).where(Client.profile_name == profile.name))
    if client is None:
        client = Client(name=profile.client_display_name, profile_name=profile.name)
        db.add(client)
        db.flush()

    # Validate ALL images in memory BEFORE writing anything to disk or DB
    raw_images: list[tuple[str, bytes, str, int, int]] = []
    for f in files:
        data = await f.read()
        try:
            pil_img = validate_image_bytes(data, max_bytes=settings.max_image_bytes)
        except ImageValidationError as exc:
            raise HTTPException(status_code=400, detail=f"{f.filename}: {exc}") from exc
        img_hash = hashlib.sha256(data).hexdigest()
        raw_images.append((f.filename or "upload.jpg", data, img_hash, pil_img.width, pil_img.height))

    job_id = uuid.uuid4().hex[:16]
    job_dir = settings.uploads_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    job = Job(
        id=job_id,
        client_id=client.id,
        profile_name=profile.name,
        profile_hash=profile.profile_hash,
        prompt_version=settings.prompt_version,
        output_language=output_language,
        status="queued",
        image_count=len(raw_images),
    )
    db.add(job)
    db.flush()

    est_tokens = 0
    for idx, (fname, data, img_hash, w, h) in enumerate(raw_images):
        safe_name = f"{idx + 1}_{Path(fname).name}"
        dest = job_dir / safe_name
        dest.write_bytes(data)
        est_tokens += estimate_image_tokens(min(w, settings.max_image_side), min(h, settings.max_image_side)) + 400
        db.add(
            JobImage(
                job_id=job_id,
                original_name=fname,
                image_hash=img_hash,
                stored_path=str(dest),
                before_bytes=len(data),
                after_bytes=len(data),
            )
        )

    db.commit()
    est_cost = estimate_cost(settings.model_primary, prompt_tokens=est_tokens, output_tokens=800)

    opts = ExtractionOptions(
        output_language=output_language,
        binarise=binarise,
        deskew=deskew,
        max_image_side=settings.max_image_side,
        lines_per_chunk=settings.lines_per_chunk,
        bare_number_meaning=bare_number_meaning,
        job_id=job_id,
        client_id=client.id,
    )
    start_job_thread(
        job_id=job_id,
        image_bytes_list=[r[1] for r in raw_images],
        image_names=[r[0] for r in raw_images],
        options=opts,
        customer_name=customer_name.strip() or None,
    )

    return {
        "job_id": job_id,
        "status": "queued",
        "estimated_tokens": est_tokens,
        "estimated_cost": est_cost,
    }


@router.get("/jobs/{job_id}")
def get_job_status(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    images = db.scalars(select(JobImage).where(JobImage.job_id == job_id).order_by(JobImage.id)).all()
    lines_count = len(db.scalars(select(ExtractedLine.id).where(ExtractedLine.job_id == job_id)).all())
    return {
        "job_id": job.id,
        "profile_name": job.profile_name,
        "output_language": job.output_language,
        "status": job.status,
        "cancel_requested": job.cancel_requested,
        "progress_percent": job.progress_percent,
        "image_count": job.image_count,
        "lines_count": lines_count,
        "total_tokens": job.total_tokens,
        "total_cost": job.total_cost,
        "cache_hits": job.cache_hits,
        "repairs_made": job.repairs_made,
        "error_message": job.error_message,
        "order_id": order.id if order else None,
        "order_number": order.order_number if order else None,
        "images": [
            {
                "id": im.id,
                "original_name": im.original_name,
                "image_hash": im.image_hash,
                "before_bytes": im.before_bytes,
                "after_bytes": im.after_bytes,
                "from_cache": im.from_cache,
            }
            for im in images
        ],
    }


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = utcnow()
    elif job.status == "running":
        job.status = "cancelling"
    db.commit()
    return {"job_id": job.id, "status": job.status, "cancel_requested": job.cancel_requested}


@router.delete("/jobs/{job_id}")
def discard_job(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    if order is not None and order.status == "confirmed":
        raise HTTPException(status_code=400, detail="Confirmed orders cannot be deleted.")

    images = db.scalars(select(JobImage).where(JobImage.job_id == job_id)).all()
    img_hashes = [im.image_hash for im in images]
    for im in images:
        p = Path(im.stored_path)
        if p.exists():
            p.unlink(missing_ok=True)
    if img_hashes:
        db.execute(delete(ExtractionCache).where(ExtractionCache.image_hash.in_(img_hashes)))
    db.delete(job)
    db.commit()
    return {"deleted": True, "job_id": job_id}


def _serialize_order_item(it: OrderItem) -> dict[str, Any]:
    return {
        "id": it.id,
        "row_order": it.row_order,
        "raw_line_text": it.raw_line_text,
        "name_en": it.name_en,
        "name_ta": it.name_ta,
        "name_tanglish": it.name_tanglish,
        "original_name": it.original_name,
        "qualifier": it.qualifier,
        "category": it.category,
        "brand": it.brand,
        "size_spec": it.size_spec,
        "grade": it.grade,
        "purity": it.purity,
        "unit": it.unit,
        "quantity": it.quantity,
        "individual_weight": it.individual_weight,
        "total_weight": it.total_weight,
        "unit_price": it.unit_price,
        "amount": it.amount,
        "bare_number": it.bare_number,
        "catalogue_item_id": it.catalogue_item_id,
        "match_method": it.match_method,
        "match_score": it.match_score,
        "confidence": it.confidence,
        "needs_review": it.needs_review,
        "review_reason": it.review_reason,
        "alt_reading": it.alt_reading,
        "group_id": it.group_id,
        "merged_from": it.merged_from,
    }


@router.get("/jobs/{job_id}/items")
def get_job_items(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    merged_items = (
        db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.row_order)).all()
        if order
        else []
    )
    per_image = db.scalars(select(ExtractedLine).where(ExtractedLine.job_id == job_id).order_by(ExtractedLine.line_no)).all()
    images = db.scalars(select(JobImage).where(JobImage.job_id == job_id).order_by(JobImage.id)).all()
    return {
        "job_id": job.id,
        "profile_name": job.profile_name,
        "images": [{"id": im.id, "original_name": im.original_name} for im in images],
        "order": {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "customer_name": order.customer_name,
            "language": order.language,
            "bare_number_meaning": order.bare_number_meaning,
            "notes": order.notes,
        }
        if order
        else None,
        "merged_items": [_serialize_order_item(it) for it in merged_items],
        "per_image_items": [
            {
                "id": el.id,
                "image_id": el.image_id,
                "line_no": el.line_no,
                "raw_line_text": el.raw_line_text,
                "name_en": el.name_en,
                "name_ta": el.name_ta,
                "name_tanglish": el.name_tanglish,
                "category": el.category,
                "unit": el.unit,
                "quantity": el.quantity,
                "unit_price": el.unit_price,
                "bare_number": el.bare_number,
                "confidence": el.confidence,
                "needs_review": el.needs_review,
                "review_reason": el.review_reason,
            }
            for el in per_image
        ],
    }


@router.put("/jobs/{job_id}/items")
def update_job_items(job_id: str, payload: ItemUpdatePayload, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    if order is None:
        raise HTTPException(status_code=404, detail="Order draft not found")
    if order.status == "confirmed":
        raise HTTPException(status_code=400, detail="Order is confirmed and frozen.")

    if payload.customer_name is not None:
        order.customer_name = payload.customer_name
    if payload.notes is not None:
        order.notes = payload.notes
    if payload.language is not None:
        order.language = payload.language

    if payload.bare_number_meaning in {"quantity", "weight"}:
        order.bare_number_meaning = payload.bare_number_meaning
        items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
        for it in items:
            if it.bare_number is not None:
                if payload.bare_number_meaning == "quantity":
                    it.quantity = it.bare_number
                    it.unit = it.unit or "pcs"
                else:
                    it.individual_weight = it.bare_number
                    it.unit = it.unit or "g"
                it.bare_number = None
                it.needs_review = False
                it.review_reason = None

    if payload.items is not None:
        existing_map = {
            it.id: it for it in db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
        }
        editable_fields = (
            "name_en", "name_ta", "name_tanglish", "qualifier", "category", "brand",
            "size_spec", "grade", "purity", "unit", "quantity", "individual_weight",
            "total_weight", "unit_price", "amount", "needs_review", "review_reason",
        )
        for row_data in payload.items:
            item_id = row_data.get("id")
            if item_id and item_id in existing_map:
                it = existing_map[item_id]
                for f in editable_fields:
                    if f in row_data:
                        old_v = getattr(it, f)
                        new_v = row_data[f]
                        if old_v != new_v:
                            db.add(
                                AuditLog(
                                    order_id=order.id,
                                    item_id=it.id,
                                    field=f,
                                    old_value=str(old_v) if old_v is not None else None,
                                    new_value=str(new_v) if new_v is not None else None,
                                )
                            )
                            setattr(it, f, new_v)
                it.edited_by_user = True
                if it.quantity is not None and it.unit_price is not None:
                    it.amount = round(float(it.quantity) * float(it.unit_price), 2)
                if it.quantity is not None and it.individual_weight is not None:
                    it.total_weight = round(float(it.quantity) * float(it.individual_weight), 4)

    db.commit()
    return {"updated": True, "order_id": order.id}


@router.post("/jobs/{job_id}/confirm")
def confirm_job_order(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "confirmed":
        return {"order_id": order.id, "order_number": order.order_number, "status": order.status}

    profile = load_profile(job.profile_name)
    order.order_number = generate_next_order_number(db, profile.order_prefix)
    order.status = "confirmed"
    order.confirmed_at = utcnow()
    job.status = "confirmed"
    db.commit()
    return {"order_id": order.id, "order_number": order.order_number, "status": order.status}


@router.get("/jobs/{job_id}/export/excel")
def export_job_excel(
    job_id: str,
    language: str | None = None,
    include_token_cost: bool = False,
    db: Session = Depends(get_db),
):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")

    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.row_order)).all()
    extracted = db.scalars(select(ExtractedLine).where(ExtractedLine.job_id == job_id).order_by(ExtractedLine.line_no)).all()
    images = {im.id: im for im in db.scalars(select(JobImage).where(JobImage.job_id == job_id)).all()}
    profile = load_profile(job.profile_name)

    xlsx_bytes = generate_order_excel(
        order=order,
        items=list(items),
        job=job,
        extracted_lines=list(extracted),
        images_by_id=images,
        profile=profile,
        output_language=language,
        include_token_cost=include_token_cost,
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{order.order_number}.xlsx"'},
    )


@router.get("/jobs/{job_id}/export/print")
def export_job_print(
    job_id: str,
    language: str | None = None,
    bw_mode: bool = False,
    db: Session = Depends(get_db),
):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    order = db.scalar(select(Order).where(Order.job_id == job_id))
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.row_order)).all()
    profile = load_profile(job.profile_name)

    html_str = generate_order_print_html(
        order=order,
        items=list(items),
        profile=profile,
        output_language=language,
        bw_mode=bw_mode,
    )
    return Response(content=html_str, media_type="text/html; charset=utf-8")
