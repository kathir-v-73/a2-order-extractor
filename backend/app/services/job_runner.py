"""Background extraction job runner and transactional persistence."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_session_factory
from backend.app.models import (
    ExtractedLine,
    Job,
    JobImage,
    Order,
    OrderItem,
    OrderItemSource,
    utcnow,
)
from extraction_core.gemini_client import GeminiClient
from extraction_core.merger import merge_order_lines, SourceLineRef
from extraction_core.pipeline import execute_extraction_pipeline
from extraction_core.profile import load_profile
from extraction_core.schemas import ExtractionOptions

logger = logging.getLogger(__name__)


def generate_next_order_number(session: Session, prefix: str) -> str:
    """Generate unique order number PREFIX-YYYYMMDD-NNN (max+1 per day inside a transaction)."""
    today_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    pattern = f"{prefix}-{today_str}-%"
    existing = session.scalars(select(Order.order_number).where(Order.order_number.like(pattern))).all()
    max_seq = 0
    for num in existing:
        try:
            seq = int(num.rsplit("-", 1)[-1])
            if seq > max_seq:
                max_seq = seq
        except ValueError:
            continue
    return f"{prefix}-{today_str}-{max_seq + 1:03d}"


def run_job_in_background(
    job_id: str,
    image_bytes_list: list[bytes],
    image_names: list[str],
    options: ExtractionOptions,
    customer_name: str | None = None,
    gemini_client: GeminiClient | None = None,
) -> None:
    """Run extraction pipeline in a worker thread and persist results in one transaction."""
    factory = get_session_factory()
    session = factory()
    try:
        job = session.get(Job, job_id)
        if job is None:
            return
        if job.cancel_requested:
            job.status = "cancelled"
            job.finished_at = utcnow()
            session.commit()
            return

        job.status = "running"
        session.commit()

        profile = load_profile(job.profile_name)
        result = execute_extraction_pipeline(
            images=image_bytes_list,
            profile=profile,
            options=options,
            image_names=image_names,
            session=session,
            gemini_client=gemini_client,
        )

        job = session.get(Job, job_id)
        if job is None:
            return

        job.total_tokens = result.total_tokens
        job.total_cost = result.total_cost
        job.cache_hits = result.cache_hits
        job.repairs_made = result.repairs_made
        job.error_message = result.error_message
        job.progress_percent = 100
        job.finished_at = utcnow()

        if result.status == "cancelled" or job.cancel_requested:
            job.status = "cancelled"
        elif result.status == "partial":
            job.status = "partial"
        elif result.status == "failed":
            job.status = "failed"
        else:
            job.status = "review"

        job_images = session.scalars(
            select(JobImage).where(JobImage.job_id == job_id).order_by(JobImage.id)
        ).all()
        first_img_id = job_images[0].id if job_images else None

        # Persist immutable extracted_lines
        sources: list[SourceLineRef] = []
        for idx, ln in enumerate(result.lines):
            img_row = job_images[min(idx, len(job_images) - 1)] if job_images else None
            el = ExtractedLine(
                job_id=job_id,
                image_id=img_row.id if img_row else (first_img_id or 0),
                chunk_no=1,
                line_no=ln.line_no,
                raw_line_text=ln.raw_line_text,
                name_en=ln.name_en,
                name_ta=ln.name_ta,
                name_tanglish=ln.name_tanglish,
                original_name=ln.original_name,
                qualifier=ln.qualifier,
                category=ln.category,
                brand=ln.brand,
                size_spec=ln.size_spec,
                grade=ln.grade,
                purity=ln.purity,
                unit=ln.unit,
                quantity=ln.quantity,
                individual_weight=ln.individual_weight,
                total_weight=ln.total_weight,
                unit_price=ln.unit_price,
                amount=ln.amount,
                bare_number=ln.bare_number,
                confidence=ln.confidence,
                needs_review=ln.needs_review,
                review_reason=ln.review_reason,
                alt_reading=ln.alt_reading,
            )
            session.add(el)
            session.flush()
            sources.append(
                SourceLineRef(
                    extracted_line_id=el.id,
                    image_id=el.image_id,
                    image_name=img_row.original_name if img_row else "upload.jpg",
                    line_no=el.line_no,
                    line=ln,
                )
            )

        # Create draft Order + merged OrderItems + OrderItemSource audit trail
        if sources:
            merged_rows, _sugg = merge_order_lines(
                sources, profile=profile, bare_number_meaning=options.bare_number_meaning
            )
            avg_conf = sum(r.line.confidence for r in merged_rows) / max(1, len(merged_rows))
            order_num = generate_next_order_number(session, profile.order_prefix)
            order = Order(
                job_id=job_id,
                order_number=order_num,
                customer_name=customer_name,
                language=job.output_language,
                status="draft",
                bare_number_meaning=options.bare_number_meaning,
                overall_confidence=round(avg_conf, 3),
            )
            session.add(order)
            session.flush()

            for mr in merged_rows:
                oi = OrderItem(
                    order_id=order.id,
                    row_order=mr.row_order,
                    raw_line_text=mr.line.raw_line_text,
                    name_en=mr.line.name_en,
                    name_ta=mr.line.name_ta,
                    name_tanglish=mr.line.name_tanglish,
                    original_name=mr.line.original_name,
                    qualifier=mr.line.qualifier,
                    category=mr.line.category,
                    brand=mr.line.brand,
                    size_spec=mr.line.size_spec,
                    grade=mr.line.grade,
                    purity=mr.line.purity,
                    unit=mr.line.unit,
                    quantity=mr.line.quantity,
                    individual_weight=mr.line.individual_weight,
                    total_weight=mr.line.total_weight,
                    unit_price=mr.line.unit_price,
                    amount=mr.line.amount,
                    bare_number=mr.line.bare_number,
                    catalogue_item_id=mr.catalogue_item_id,
                    match_method=mr.match_method,
                    match_score=mr.match_score,
                    suggested_catalogue_item_id=mr.suggested_catalogue_item_id,
                    confidence=mr.line.confidence,
                    needs_review=mr.line.needs_review,
                    review_reason=mr.line.review_reason,
                    alt_reading=mr.line.alt_reading,
                    group_id=mr.group_id,
                    merged_from=mr.merged_from,
                )
                session.add(oi)
                session.flush()
                for src in mr.sources:
                    if src.extracted_line_id and src.image_id:
                        session.add(
                            OrderItemSource(
                                order_item_id=oi.id,
                                extracted_line_id=src.extracted_line_id,
                                image_id=src.image_id,
                                line_no=src.line_no,
                            )
                        )

        session.commit()
    except Exception as exc:
        logger.exception("Background job %s failed", job_id)
        session.rollback()
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "failed"
            job.error_message = str(exc)
            job.finished_at = utcnow()
            session.commit()
    finally:
        session.close()


def start_job_thread(
    job_id: str,
    image_bytes_list: list[bytes],
    image_names: list[str],
    options: ExtractionOptions,
    customer_name: str | None = None,
    gemini_client: GeminiClient | None = None,
) -> threading.Thread:
    """Spawn a daemon thread for non-blocking extraction."""
    t = threading.Thread(
        target=run_job_in_background,
        args=(job_id, image_bytes_list, image_names, options, customer_name, gemini_client),
        daemon=True,
    )
    t.start()
    return t
