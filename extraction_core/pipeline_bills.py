"""Document-mode extraction pipeline for SMJ Bills (no merging, no catalogue matching)."""

from __future__ import annotations

import io
import logging
import uuid
from typing import Callable

from PIL import Image
from pydantic import BaseModel
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from extraction_core.gemini_client import GeminiClient
from extraction_core.jobs import is_cancel_requested, update_job_progress
from extraction_core.preprocess import (
    PreprocessOptions,
    preprocess_image,
    split_image_into_chunks,
)
from extraction_core.profile import ProjectProfile
from extraction_core.prompts import build_bill_extraction_prompt, get_bills_prompt_version
from extraction_core.schemas import ExtractionOptions
from extraction_core.schemas_bills import (
    BillDocumentResult,
    BillHeader,
    BillLine,
    BillPageResponse,
    BillTotals,
)
from extraction_core.tokens import lookup_extraction_cache, store_extraction_cache
from extraction_core.validators_bills import reconcile_bill_document

logger = logging.getLogger(__name__)


class _PcsOverwriteResponse(BaseModel):
    pcs: int = 0
    has_handwritten_overwrite: bool = False
    note: str | None = None


def _verify_zero_pcs_rows(
    parsed: BillPageResponse,
    image_bytes: bytes,
    *,
    client: GeminiClient,
    model: str,
    session: Session | None,
    job_id: str | None,
    client_id: int | None,
    image_hash: str,
    cancel_check: Callable[[], bool],
) -> tuple[int, float]:
    """Crop and re-read rows where Pcs == 0 to catch handwritten numbers written above/below printed 0."""
    n = len(parsed.rows)
    if n < 5:
        return 0, 0.0
    zero_indices = [i for i, r in enumerate(parsed.rows) if r.pcs == 0]
    if not zero_indices or len(zero_indices) > 6:
        return 0, 0.0

    added_tokens = 0
    added_cost = 0.0
    try:
        pil = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return 0, 0.0
    w, h = pil.size
    if w < 100 or h < 100:
        return 0, 0.0

    for idx in zero_indices:
        if cancel_check():
            break
        row = parsed.rows[idx]
        y_center = 0.16 + ((idx + 0.5) / max(1, n)) * 0.80
        y1 = max(0, int((y_center - 0.085) * h))
        y2 = min(h, int((y_center + 0.095) * h))
        x1 = 0
        x2 = int(0.45 * w)
        crop = pil.crop((x1, y1, x2, y2))
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=92)
        crop_prompt = (
            f"Zoomed crop of a jewellery bill table around row '{row.item_name or ''}' (code '{row.item_code or ''}').\n"
            "Look ONLY inside the Pcs column for this specific row (ignore circled numbers inside the Item Name column).\n"
            "If the printed '0' in the Pcs column has a handwritten number written directly ABOVE it, BELOW it, or OVER it "
            "(for example '14' above '0' or '57' below '0'), return that handwritten integer in `pcs` and set "
            "`has_handwritten_overwrite=true`. If there is only a printed '0' with no handwritten replacement, return pcs=0."
        )
        try:
            res, cmeta = client.generate_structured(
                model=model,
                prompt=crop_prompt,
                response_schema=_PcsOverwriteResponse,
                image_bytes=buf.getvalue(),
                expected_lines=4,
                session=session,
                job_id=job_id,
                client_id=client_id,
                image_hash=image_hash,
                chunk_no=100 + idx,
                cancel_check=cancel_check,
            )
            added_tokens += cmeta["prompt_tokens"] + cmeta["output_tokens"] + cmeta["thinking_tokens"]
            added_cost += cmeta["cost"]
            if res.has_handwritten_overwrite and res.pcs > 0:
                row.pcs = res.pcs
                row.has_handwritten_overwrite = True
                row.needs_review = True
                note_txt = res.note or f"printed 0 overwritten by handwritten {res.pcs}"
                row.annotations = f"{row.annotations}; {note_txt}" if row.annotations else note_txt
        except Exception:
            continue
    return added_tokens, added_cost


def _row_fingerprint(row: BillLine) -> tuple:
    name_key = (row.item_code or row.item_name or row.raw_row_text).strip().lower()
    return (name_key, round(row.net_wt or 0.0, 3), round(row.amount or 0.0, 2))


def _dedupe_bill_strip_rows(rows: list[BillLine]) -> list[BillLine]:
    """Dedupe overlapping strip rows by (item_code/item_name + net_wt + amount), never by name alone."""
    seen: set[tuple] = set()
    out: list[BillLine] = []
    for r in rows:
        fp = _row_fingerprint(r)
        if fp in seen:
            continue
        seen.add(fp)
        out.append(r)
    for idx, r in enumerate(out, start=1):
        r.line_no = idx
    return out


def _doc_group_key(header: BillHeader) -> tuple[str, str, str]:
    sup = (header.supplier_name or "").strip().lower()
    doc_no = (header.doc_no or "").strip().lower()
    dt = (header.doc_date or header.date_raw or "").strip().lower()
    return (sup, doc_no, dt)


def _page_fingerprint(rows: list[BillLine]) -> tuple:
    if not rows:
        return ()
    return tuple(_row_fingerprint(r) for r in rows[:5])


def execute_bills_pipeline(
    images: list[bytes],
    profile: ProjectProfile,
    options: ExtractionOptions | None = None,
    *,
    image_names: list[str] | None = None,
    session: Session | None = None,
    gemini_client: GeminiClient | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[BillDocumentResult], dict]:
    """Run SMJ Bills extraction: preprocess -> extract page -> dedupe photos -> group docs -> reconcile."""
    settings = get_settings()
    opts = options or ExtractionOptions()
    client = gemini_client or GeminiClient(settings=settings)
    names = image_names or [f"bill_{i + 1}.jpg" for i in range(len(images))]
    prompt = build_bill_extraction_prompt(profile)
    prompt_ver = get_bills_prompt_version()

    pp_opts = PreprocessOptions(
        max_image_side=opts.max_image_side or settings.max_image_side,
        max_image_bytes=settings.max_image_bytes,
        binarise=opts.binarise,
        deskew=opts.deskew,
        lines_per_chunk=60,
        overlap_ratio=0.15,
    )
    pp_hash = pp_opts.opts_hash()

    total_tokens = 0
    total_cost = 0.0
    cache_hits = 0
    page_results: list[tuple[str, int, BillPageResponse]] = []

    def _cancelled() -> bool:
        if cancel_check and cancel_check():
            return True
        if session is not None and opts.job_id:
            return is_cancel_requested(session, opts.job_id)
        return False

    update_job_progress(session, opts.job_id, status="running", progress_percent=10)

    for idx, (raw, fname) in enumerate(zip(images, names)):
        if _cancelled():
            break

        # Preprocess without 2-column splitting (bills are wide multi-column tables)
        img_res = preprocess_image(raw, original_name=fname, options=pp_opts)
        chunks = [img_res.compressed_bytes]

        cached = lookup_extraction_cache(
            session,
            image_hash=img_res.image_hash,
            profile_hash=profile.profile_hash,
            prompt_version=prompt_ver,
            model=settings.model_primary,
            preprocess_opts_hash=pp_hash,
        )
        if cached is not None:
            parsed = BillPageResponse.model_validate_json(cached.result_json)
            cache_hits += 1
        else:
            parsed, meta = client.generate_structured(
                model=settings.model_primary,
                prompt=prompt,
                response_schema=BillPageResponse,
                image_bytes=chunks[0],
                expected_lines=120,
                session=session,
                job_id=opts.job_id,
                client_id=opts.client_id,
                image_hash=img_res.image_hash,
                chunk_no=1,
                cancel_check=_cancelled,
            )
            total_tokens += meta["prompt_tokens"] + meta["output_tokens"] + meta["thinking_tokens"]
            total_cost += meta["cost"]

            # Only split into >=15% overlapping strips if >60 rows detected
            if parsed.rows_detected > 60:
                strips = split_image_into_chunks(img_res.compressed_bytes, num_strips=2, overlap_ratio=0.15)
                all_rows: list[BillLine] = []
                for s_idx, s_bytes in enumerate(strips, start=1):
                    sp, sm = client.generate_structured(
                        model=settings.model_primary,
                        prompt=prompt,
                        response_schema=BillPageResponse,
                        image_bytes=s_bytes,
                        expected_lines=40,
                        session=session,
                        job_id=opts.job_id,
                        client_id=opts.client_id,
                        image_hash=img_res.image_hash,
                        chunk_no=s_idx,
                        cancel_check=_cancelled,
                    )
                    total_tokens += sm["prompt_tokens"] + sm["output_tokens"] + sm["thinking_tokens"]
                    total_cost += sm["cost"]
                    for r in sp.rows:
                        all_rows.append(BillLine(**r.model_dump(), page_no=sp.page_no, source_image=fname))
                deduped = _dedupe_bill_strip_rows(all_rows)
                parsed.rows = [r for r in parsed.rows[:0]]  # keep header/totals from full page
                # Re-attach deduped rows
                from extraction_core.schemas_bills import VisionBillLine

                parsed.rows = [VisionBillLine(**{k: getattr(d, k) for k in VisionBillLine.model_fields}) for d in deduped]
                parsed.rows_detected = len(parsed.rows)
            else:
                vt, vc = _verify_zero_pcs_rows(
                    parsed,
                    chunks[0],
                    client=client,
                    model=settings.model_primary,
                    session=session,
                    job_id=opts.job_id,
                    client_id=opts.client_id,
                    image_hash=img_res.image_hash,
                    cancel_check=_cancelled,
                )
                total_tokens += vt
                total_cost += vc
                store_extraction_cache(
                    session,
                    image_hash=img_res.image_hash,
                    profile_hash=profile.profile_hash,
                    prompt_version=prompt_ver,
                    model=settings.model_primary,
                    preprocess_opts_hash=pp_hash,
                    result_json=parsed.model_dump_json(),
                    tokens=meta["prompt_tokens"] + meta["output_tokens"] + vt,
                )

        page_results.append((fname, img_res.after_bytes, parsed))
        pct = 15 + int(((idx + 1) / max(1, len(images))) * 75)
        update_job_progress(session, opts.job_id, progress_percent=pct)

    # Group pages into documents and deduplicate re-photographed pages
    grouped: list[tuple[BillHeader, list[tuple[str, int, BillPageResponse]]]] = []

    def _norm_key(val: str | None) -> str:
        return (val or "").strip().lower()

    def _same_bill_header(h1: BillHeader, h2: BillHeader) -> bool:
        d1, d2 = _norm_key(h1.doc_no), _norm_key(h2.doc_no)
        dt1, dt2 = _norm_key(h1.doc_date or h1.date_raw), _norm_key(h2.doc_date or h2.date_raw)
        s1, s2 = _norm_key(h1.supplier_name), _norm_key(h2.supplier_name)
        p1, p2 = _norm_key(h1.party_name), _norm_key(h2.party_name)
        m1, m2 = _norm_key(h1.mobile), _norm_key(h2.mobile)
        c1, c2 = _norm_key(h1.cust_code), _norm_key(h2.cust_code)

        # 1. Exact or OCR-fuzzy doc_no match (e.g. 012023510000 vs 0120253100031)
        if d1 and d2:
            if d1 == d2 and (not s1 or not s2 or s1 == s2 or fuzz.ratio(s1, s2) >= 75):
                return True
            if len(d1) >= 6 and len(d2) >= 6 and fuzz.ratio(d1, d2) >= 72:
                if (dt1 and dt1 == dt2) or (p1 and p1 == p2) or (m1 and m1 == m2) or (c1 and c1 == c2):
                    return True

        # 2. Same date + same party/mobile/cust_code/supplier (even if doc_no differs or is missing)
        if dt1 and dt2 and dt1 == dt2:
            if (p1 and p1 == p2) or (m1 and m1 == m2) or (c1 and c1 == c2) or (s1 and s1 == s2):
                return True

        # 3. Same cust_code or mobile across pages
        if (c1 and c2 and c1 == c2) or (m1 and m2 and m1 == m2):
            return True

        return False

    def _find_group_idx(hdr: BillHeader, page_no: int, row_count: int) -> int | None:
        sup = _norm_key(hdr.supplier_name)
        dno = _norm_key(hdr.doc_no)
        for i, (ghdr, _plist) in enumerate(grouped):
            if _same_bill_header(hdr, ghdr):
                return i
            if (not sup and not dno) and (page_no > 1 or len(grouped) == 1):
                return i
        # Summary/settlement-only page (0 line items, e.g. Rajesh Page 3) attaches to active multi-row doc
        if row_count == 0 and len(grouped) >= 1:
            return 0
        return None

    for item in page_results:
        fname, _size, page = item
        hdr = BillHeader(**page.header.model_dump())
        match_idx = _find_group_idx(hdr, page.page_no, len(page.rows))
        if match_idx is not None:
            grouped[match_idx][1].append(item)
        else:
            grouped.append((hdr, [item]))

    documents: list[BillDocumentResult] = []
    for _gkey, pages in grouped:
        kept_entries: list[tuple[str, int, BillPageResponse]] = []
        seen_row_fps: dict[tuple, tuple[int, int]] = {}  # rfp -> (kept_idx, size_bytes)
        skipped_dups: list[str] = []

        for fname, size_bytes, page in pages:
            lines_here = [BillLine(**r.model_dump(), page_no=page.page_no, source_image=fname) for r in page.rows]
            rfp = _page_fingerprint(lines_here)

            if rfp and rfp in seen_row_fps:
                prev_idx, prev_size = seen_row_fps[rfp]
                if size_bytes <= prev_size:
                    skipped_dups.append(fname)
                    continue
                # New photo has higher resolution/bytes -> replace previous duplicate
                skipped_dups.append(kept_entries[prev_idx][0])
                kept_entries[prev_idx] = (fname, size_bytes, page)
                seen_row_fps[rfp] = (prev_idx, size_bytes)
                continue

            if rfp:
                seen_row_fps[rfp] = (len(kept_entries), size_bytes)
            kept_entries.append((fname, size_bytes, page))

        kept_pages = sorted(kept_entries, key=lambda x: x[2].page_no)
        if not kept_pages:
            continue

        # Merge headers & totals across kept pages of the same document
        first_hdr = BillHeader(**kept_pages[0][2].header.model_dump())
        first_hdr.doc_id = f"doc-{uuid.uuid4().hex[:10]}"
        first_hdr.source_images = [p[0] for p in kept_pages]
        first_hdr.page_count = max(p[2].page_count for p in kept_pages)

        merged_totals = BillTotals()
        all_lines: list[BillLine] = []
        line_counter = 1
        for fname, _sz, page in kept_pages:
            # Fill missing header fields from subsequent pages (e.g. page 3 balance/bhav)
            for hf in ("supplier_name", "doc_type", "doc_no", "doc_date", "date_raw", "party_name", "firm_name", "city", "mobile", "silver_rate", "silver_rate_unit"):
                if getattr(first_hdr, hf) is None and getattr(page.header, hf) is not None:
                    setattr(first_hdr, hf, getattr(page.header, hf))
            if page.totals is not None:
                for tf in type(page.totals).model_fields:
                    val = getattr(page.totals, tf)
                    if val is not None:
                        setattr(merged_totals, tf, val)
            for r in page.rows:
                bl = BillLine(**r.model_dump(), page_no=page.page_no, source_image=fname)
                bl.line_no = line_counter
                line_counter += 1
                all_lines.append(bl)

        doc = BillDocumentResult(
            header=first_hdr,
            lines=all_lines,
            totals=merged_totals,
            source_images=[p[0] for p in kept_pages],
            duplicate_images_skipped=skipped_dups,
        )
        doc = reconcile_bill_document(doc)
        documents.append(doc)

    update_job_progress(session, opts.job_id, progress_percent=100)
    return documents, {
        "total_tokens": total_tokens,
        "total_cost": round(total_cost, 6),
        "cache_hits": cache_hits,
    }
