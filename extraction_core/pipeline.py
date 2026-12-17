"""LangGraph state machine for preprocess -> extract_chunk -> validate -> [repair] -> normalise -> merge -> done."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, TypedDict

from langgraph.graph import END, StateGraph
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from extraction_core.gemini_client import (
    CircuitBreakerOpenError,
    GeminiCancelledError,
    GeminiClient,
)
from extraction_core.jobs import is_cancel_requested, update_job_progress
from extraction_core.matcher import apply_catalogue_matching
from extraction_core.merger import MergedOrderRow, SourceLineRef, merge_order_lines
from extraction_core.nlp import normalize_alias_key
from extraction_core.preprocess import (
    CompressedImageResult,
    PreprocessOptions,
    crop_vertical_slice,
    preprocess_image,
    split_image_into_chunks,
)
from extraction_core.profile import ProjectProfile
from extraction_core.prompts import (
    build_extraction_prompt,
    build_glossary,
    build_repair_prompt,
    get_prompt_version,
)
from extraction_core.retrieval import CatalogueRetriever, get_similar_past_corrections
from extraction_core.schemas import (
    ChunkExtractionResponse,
    ExtractedLineSchema,
    ExtractionOptions,
    ExtractionResult,
    ImagePreprocessStats,
    VisionChunkResponse,
)
from extraction_core.tokens import (
    BudgetExceededError,
    lookup_extraction_cache,
    store_extraction_cache,
)
from extraction_core.validators import calibrate_confidence, merge_orphan_arrow_quantities, validate_chunk

logger = logging.getLogger(__name__)


def _dedupe_overlap_lines(lines: list[ExtractedLineSchema]) -> list[ExtractedLineSchema]:
    """De-duplicate lines across overlapping 10% vertical strips by text similarity."""
    if not lines:
        return []
    deduped: list[ExtractedLineSchema] = []
    for ln in lines:
        key = normalize_alias_key(ln.raw_line_text)
        # Only check the tail window (overlap region between adjacent strips)
        tail = deduped[-5:]
        is_dup = any(fuzz.ratio(key, normalize_alias_key(prev.raw_line_text)) >= 92 for prev in tail)
        if not is_dup:
            deduped.append(ln)
    for idx, ln in enumerate(deduped, start=1):
        ln.line_no = idx
    return deduped


class PipelineState(TypedDict, total=False):
    images: list[bytes]
    image_names: list[str]
    profile: ProjectProfile
    options: ExtractionOptions
    settings: Settings
    session: Session | None
    gemini_client: GeminiClient
    cancel_check: Callable[[], bool]

    preprocessed: list[CompressedImageResult]
    image_stats: list[ImagePreprocessStats]
    glossary: list[str]
    prompt: str

    current_image_idx: int
    repair_attempts: int
    needs_repair: bool
    chunk_responses: list[tuple[int, int, ChunkExtractionResponse]]
    extracted_lines: list[ExtractedLineSchema]
    line_sources: list[SourceLineRef]
    merged_rows: list[MergedOrderRow]
    suggestions: list[dict[str, Any]]

    total_tokens: int
    total_cost: float
    cache_hits: int
    repairs_made: int
    status: str
    error_message: str | None


def _check_cancelled(state: PipelineState) -> bool:
    fn = state.get("cancel_check")
    if fn and fn():
        return True
    session = state.get("session")
    options = state.get("options")
    if session is not None and options and options.job_id:
        return is_cancel_requested(session, options.job_id)
    return False


def _node_preprocess(state: PipelineState) -> dict[str, Any]:
    if _check_cancelled(state):
        return {"status": "cancelled", "error_message": "Cancelled before preprocessing"}

    opts = state["options"]
    settings = state["settings"]
    pp_opts = PreprocessOptions(
        max_image_side=opts.max_image_side or settings.max_image_side,
        max_image_bytes=settings.max_image_bytes,
        binarise=opts.binarise,
        deskew=opts.deskew,
        lines_per_chunk=opts.lines_per_chunk or settings.lines_per_chunk,
    )
    images = state["images"]
    names = state.get("image_names") or [f"image_{i+1}.jpg" for i in range(len(images))]

    preprocessed: list[CompressedImageResult] = []
    stats: list[ImagePreprocessStats] = []
    for raw, name in zip(images, names):
        res = preprocess_image(raw, original_name=name, options=pp_opts)
        preprocessed.append(res)
        stats.append(
            ImagePreprocessStats(
                original_name=name,
                image_hash=res.image_hash,
                before_bytes=res.before_bytes,
                after_bytes=res.after_bytes,
                savings_percent=res.savings_percent,
                estimated_tokens=res.estimated_tokens,
                chunk_count=len(res.chunks),
            )
        )

    glossary = build_glossary(state["profile"], session=state.get("session"))
    prompt = build_extraction_prompt(
        state["profile"],
        glossary_lines=glossary,
        output_language=opts.output_language,
    )
    update_job_progress(state.get("session"), opts.job_id, status="running", progress_percent=15)
    return {
        "preprocessed": preprocessed,
        "image_stats": stats,
        "glossary": glossary,
        "prompt": prompt,
        "current_image_idx": 0,
        "repair_attempts": 0,
        "needs_repair": False,
        "chunk_responses": [],
        "total_tokens": 0,
        "total_cost": 0.0,
        "cache_hits": 0,
        "repairs_made": 0,
        "status": "running",
    }


def _node_extract_chunk(state: PipelineState) -> dict[str, Any]:
    if state.get("status") in {"cancelled", "failed", "partial"} or _check_cancelled(state):
        return {"status": "cancelled", "error_message": "Extraction cancelled"}

    preprocessed = state["preprocessed"]
    idx = state.get("current_image_idx", 0)
    if idx >= len(preprocessed):
        return {"needs_repair": False}

    img_res = preprocessed[idx]
    settings = state["settings"]
    options = state["options"]
    profile = state["profile"]
    session = state.get("session")
    client = state["gemini_client"]
    prompt_version = get_prompt_version()
    pp_hash = PreprocessOptions(
        max_image_side=options.max_image_side,
        binarise=options.binarise,
        deskew=options.deskew,
        lines_per_chunk=options.lines_per_chunk,
    ).opts_hash()

    total_tokens = state.get("total_tokens", 0)
    total_cost = state.get("total_cost", 0.0)
    cache_hits = state.get("cache_hits", 0)
    responses = list(state.get("chunk_responses", []))

    # Check whole-image cache if single-chunk and not in repair
    if len(img_res.chunks) == 1 and state.get("repair_attempts", 0) == 0:
        cached = lookup_extraction_cache(
            session,
            image_hash=img_res.image_hash,
            profile_hash=profile.profile_hash,
            prompt_version=prompt_version,
            model=settings.model_primary,
            preprocess_opts_hash=pp_hash,
        )
        if cached is not None:
            parsed = ChunkExtractionResponse.model_validate_json(cached.result_json)
            responses.append((idx, 1, parsed))
            cache_hits += 1
            pct = 15 + int(((idx + 1) / max(1, len(preprocessed))) * 60)
            update_job_progress(session, options.job_id, progress_percent=pct)
            return {
                "chunk_responses": responses,
                "cache_hits": cache_hits,
                "total_tokens": total_tokens,
                "total_cost": total_cost,
            }

    image_items_all: list[ExtractedLineSchema] = []
    try:
        for c_idx, chunk_bytes in enumerate(img_res.chunks, start=1):
            if _check_cancelled(state):
                return {"status": "cancelled", "chunk_responses": responses, "error_message": "Cancelled during extraction"}
            v_parsed, meta = client.generate_structured(
                model=settings.model_primary,
                prompt=state["prompt"],
                response_schema=VisionChunkResponse,
                image_bytes=chunk_bytes,
                expected_lines=options.lines_per_chunk,
                session=session,
                job_id=options.job_id,
                client_id=options.client_id,
                image_hash=img_res.image_hash,
                chunk_no=c_idx,
                cancel_check=lambda: _check_cancelled(state),
            )
            parsed = ChunkExtractionResponse(
                lines_detected=v_parsed.lines_detected,
                items=[ExtractedLineSchema(**it.model_dump()) for it in v_parsed.items],
            )
            total_tokens += meta["prompt_tokens"] + meta["output_tokens"] + meta["thinking_tokens"]
            total_cost += meta["cost"]
            image_items_all.extend(parsed.items)
            if len(img_res.chunks) == 1:
                store_extraction_cache(
                    session,
                    image_hash=img_res.image_hash,
                    profile_hash=profile.profile_hash,
                    prompt_version=prompt_version,
                    model=settings.model_primary,
                    preprocess_opts_hash=pp_hash,
                    result_json=meta["raw_json"],
                    tokens=meta["prompt_tokens"] + meta["output_tokens"],
                )
    except (BudgetExceededError, CircuitBreakerOpenError) as exc:
        return {
            "status": "partial",
            "error_message": str(exc),
            "chunk_responses": responses,
            "total_tokens": total_tokens,
            "total_cost": total_cost,
        }
    except GeminiCancelledError:
        return {
            "status": "cancelled",
            "error_message": "Cancelled during Gemini call",
            "chunk_responses": responses,
            "total_tokens": total_tokens,
            "total_cost": total_cost,
        }

    deduped = _dedupe_overlap_lines(image_items_all) if len(img_res.chunks) > 1 else image_items_all
    deduped = merge_orphan_arrow_quantities(deduped)
    combined = ChunkExtractionResponse(lines_detected=len(deduped), items=deduped)
    # Replace any previous attempt for this image_idx
    responses = [r for r in responses if r[0] != idx]
    responses.append((idx, 1, combined))

    pct = 15 + int(((idx + 1) / max(1, len(preprocessed))) * 60)
    update_job_progress(session, options.job_id, progress_percent=pct)

    return {
        "chunk_responses": responses,
        "total_tokens": total_tokens,
        "total_cost": total_cost,
        "cache_hits": cache_hits,
    }


def _node_validate(state: PipelineState) -> dict[str, Any]:
    if state.get("status") in {"cancelled", "partial", "failed"}:
        return {"needs_repair": False}

    idx = state.get("current_image_idx", 0)
    responses = state.get("chunk_responses", [])
    current = [r for r in responses if r[0] == idx]
    if not current:
        return {"needs_repair": False, "current_image_idx": idx + 1, "repair_attempts": 0}

    _i, _c, chunk_resp = current[-1]
    report = validate_chunk(chunk_resp, state["profile"])
    attempts = state.get("repair_attempts", 0)

    if not report.ok and attempts < 2:
        return {"needs_repair": True}

    return {
        "needs_repair": False,
        "current_image_idx": idx + 1,
        "repair_attempts": 0,
    }


def _node_repair(state: PipelineState) -> dict[str, Any]:
    if _check_cancelled(state):
        return {"status": "cancelled", "needs_repair": False}

    idx = state.get("current_image_idx", 0)
    attempts = state.get("repair_attempts", 0) + 1
    repairs_made = state.get("repairs_made", 0) + 1
    preprocessed = list(state["preprocessed"])
    img_res = preprocessed[idx]
    responses = list(state.get("chunk_responses", []))
    current = [r for r in responses if r[0] == idx]
    options = state["options"]
    settings = state["settings"]
    session = state.get("session")
    client = state["gemini_client"]
    profile = state["profile"]

    total_tokens = state.get("total_tokens", 0)
    total_cost = state.get("total_cost", 0.0)

    if current:
        _i, _c, chunk_resp = current[-1]
        report = validate_chunk(chunk_resp, profile)

        # (a) If line count mismatch and single chunk, split into 2 overlapping strips and re-extract
        if report.line_count_mismatch and len(img_res.chunks) == 1:
            img_res.chunks = split_image_into_chunks(img_res.compressed_bytes, num_strips=2, overlap_ratio=0.10)
            preprocessed[idx] = img_res
            return {
                "preprocessed": preprocessed,
                "repair_attempts": attempts,
                "repairs_made": repairs_made,
                "needs_repair": False,
            }

        # (b) Crop low-confidence lines and re-read ONCE with primary (or escalate if enabled on attempt 2)
        if report.low_confidence_indices and client._client is not None:
            retriever = (
                CatalogueRetriever(session=session, client_id=options.client_id, profile=profile)
                if session is not None and options.client_id is not None
                else None
            )
            n_lines = max(1, len(chunk_resp.items))
            model_to_use = (
                settings.model_escalate
                if (attempts >= 2 and (options.enable_escalation or settings.enable_escalation))
                else settings.model_primary
            )
            for l_idx in report.low_confidence_indices[:5]:
                if _check_cancelled(state):
                    return {"status": "cancelled", "needs_repair": False}
                ln = chunk_resp.items[l_idx]
                y0 = max(0.0, (l_idx / n_lines) - 0.05)
                y1 = min(1.0, ((l_idx + 1) / n_lines) + 0.05)
                crop_bytes = crop_vertical_slice(img_res.compressed_bytes, y0, y1)

                top_cands: list[dict[str, str]] = []
                if retriever is not None:
                    _out, cands = retriever.retrieve_candidates(ln.name_en or ln.raw_line_text, top_k=5)
                    top_cands = [
                        {
                            "id": str(c.catalogue_item_id),
                            "english_name": c.english_name,
                            "tamil_name": c.tamil_name,
                            "tanglish_name": c.tanglish_name,
                        }
                        for c in cands
                    ]
                past_corr = get_similar_past_corrections(session, ln.raw_line_text) if session else []
                r_prompt = build_repair_prompt(profile, ln.raw_line_text, top_cands, past_corr)
                try:
                    r_resp, meta = client.generate_structured(
                        model=model_to_use,
                        prompt=r_prompt,
                        response_schema=ChunkExtractionResponse,
                        image_bytes=crop_bytes,
                        expected_lines=2,
                        session=session,
                        job_id=options.job_id,
                        client_id=options.client_id,
                        image_hash=img_res.image_hash,
                        chunk_no=99,
                        cancel_check=lambda: _check_cancelled(state),
                    )
                    total_tokens += meta["prompt_tokens"] + meta["output_tokens"] + meta["thinking_tokens"]
                    total_cost += meta["cost"]
                    if r_resp.items:
                        fixed = r_resp.items[0]
                        fixed.line_no = ln.line_no
                        chunk_resp.items[l_idx] = fixed
                except (BudgetExceededError, CircuitBreakerOpenError):
                    break
                except GeminiCancelledError:
                    return {"status": "cancelled", "needs_repair": False}
                except Exception as exc:
                    logger.warning("Line crop repair failed: %s", exc)

    return {
        "preprocessed": preprocessed,
        "repair_attempts": attempts,
        "repairs_made": repairs_made,
        "total_tokens": total_tokens,
        "total_cost": total_cost,
        "needs_repair": False,
    }


def _node_normalise_and_merge(state: PipelineState) -> dict[str, Any]:
    responses = sorted(state.get("chunk_responses", []), key=lambda r: r[0])
    all_lines: list[ExtractedLineSchema] = []
    line_to_img: list[tuple[int, str, ExtractedLineSchema]] = []
    preprocessed = state.get("preprocessed", [])

    global_line_no = 1
    for img_idx, _chunk_no, resp in responses:
        img_name = preprocessed[img_idx].original_name if img_idx < len(preprocessed) else f"image_{img_idx+1}.jpg"
        for ln in resp.items:
            ln_copy = ln.model_copy(deep=True)
            ln_copy.line_no = global_line_no
            global_line_no += 1
            all_lines.append(ln_copy)
            line_to_img.append((img_idx, img_name, ln_copy))

    session = state.get("session")
    options = state["options"]
    profile = state["profile"]
    client = state["gemini_client"]

    if session is not None and options.client_id is not None:
        matched = apply_catalogue_matching(
            all_lines,
            session=session,
            client_id=options.client_id,
            profile=profile,
            gemini_client=client,
            job_id=options.job_id,
        )
    else:
        matched = []

    sources: list[SourceLineRef] = []
    for idx, (img_idx, img_name, ln) in enumerate(line_to_img):
        if options.bare_number_meaning == "quantity" and ln.bare_number is not None and ln.quantity is None:
            ln.quantity = ln.bare_number
            ln.unit = ln.unit or "pcs"
            ln.bare_number = None
            if ln.review_reason == "Bare number without unit":
                ln.review_reason = None
                ln.needs_review = False
        m = matched[idx] if idx < len(matched) else None
        ln.confidence = calibrate_confidence(
            ln,
            matched_catalogue=(m.catalogue_item_id is not None) if m else True,
        )
        sources.append(
            SourceLineRef(
                extracted_line_id=None,
                image_id=img_idx + 1,
                image_name=img_name,
                line_no=ln.line_no,
                line=ln,
                catalogue_item_id=m.catalogue_item_id if m else None,
                suggested_catalogue_item_id=m.suggested_catalogue_item_id if m else None,
                match_method=m.match_method if m else "none",
                match_score=m.match_score if m else 0.0,
            )
        )

    merged_rows, suggestions = merge_order_lines(
        sources,
        profile=profile,
        bare_number_meaning=options.bare_number_meaning,
    )

    final_status = state.get("status", "running")
    if final_status == "running":
        final_status = "completed"

    update_job_progress(session, options.job_id, progress_percent=100)
    return {
        "extracted_lines": all_lines,
        "line_sources": sources,
        "merged_rows": merged_rows,
        "suggestions": suggestions,
        "status": final_status,
    }


def _route_after_validate(state: PipelineState) -> str:
    if state.get("status") in {"cancelled", "partial", "failed"}:
        return "normalise"
    if state.get("needs_repair"):
        return "repair"
    if state.get("current_image_idx", 0) < len(state.get("preprocessed", [])):
        return "extract_chunk"
    return "normalise"


def _route_after_repair(state: PipelineState) -> str:
    if state.get("status") in {"cancelled", "partial", "failed"}:
        return "normalise"
    # If repair split a single chunk into 2 strips, re-run extract_chunk; otherwise advance
    return "extract_chunk" if state.get("repair_attempts", 0) == 1 else "validate"


def build_extraction_graph():
    """Compile the LangGraph state machine for order extraction."""
    graph = StateGraph(PipelineState)
    graph.add_node("preprocess", _node_preprocess)
    graph.add_node("extract_chunk", _node_extract_chunk)
    graph.add_node("validate", _node_validate)
    graph.add_node("repair", _node_repair)
    graph.add_node("normalise", _node_normalise_and_merge)

    graph.set_entry_point("preprocess")
    graph.add_edge("preprocess", "extract_chunk")
    graph.add_edge("extract_chunk", "validate")
    graph.add_conditional_edges(
        "validate",
        _route_after_validate,
        {
            "repair": "repair",
            "extract_chunk": "extract_chunk",
            "normalise": "normalise",
        },
    )
    graph.add_conditional_edges(
        "repair",
        _route_after_repair,
        {
            "extract_chunk": "extract_chunk",
            "validate": "validate",
            "normalise": "normalise",
        },
    )
    graph.add_edge("normalise", END)
    return graph.compile()


def execute_extraction_pipeline(
    images: list[bytes],
    profile: ProjectProfile,
    options: ExtractionOptions | None = None,
    *,
    image_names: list[str] | None = None,
    session: Session | None = None,
    gemini_client: GeminiClient | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> ExtractionResult:
    """Execute the full LangGraph extraction pipeline and return ExtractionResult."""
    if getattr(profile, "mode", "order") == "document":
        from extraction_core.pipeline_bills import execute_bills_pipeline
        from extraction_core.prompts import get_bills_prompt_version

        _docs, meta = execute_bills_pipeline(
            images=images,
            profile=profile,
            options=options,
            image_names=image_names,
            session=session,
            gemini_client=gemini_client,
            cancel_check=cancel_check,
        )
        return ExtractionResult(
            profile_name=profile.name,
            profile_hash=profile.profile_hash,
            prompt_version=get_bills_prompt_version(),
            status="completed",
            total_tokens=meta.get("total_tokens", 0),
            total_cost=meta.get("total_cost", 0.0),
            cache_hits=meta.get("cache_hits", 0),
        )

    settings = get_settings()
    opts = options or ExtractionOptions()
    client = gemini_client or GeminiClient(settings=settings)
    app = build_extraction_graph()

    init_state: PipelineState = {
        "images": images,
        "image_names": image_names or [f"image_{i+1}.jpg" for i in range(len(images))],
        "profile": profile,
        "options": opts,
        "settings": settings,
        "session": session,
        "gemini_client": client,
        "cancel_check": cancel_check or (lambda: False),
    }

    final_state = app.invoke(init_state)
    return ExtractionResult(
        profile_name=profile.name,
        profile_hash=profile.profile_hash,
        prompt_version=get_prompt_version(),
        status=final_state.get("status", "completed"),
        lines=final_state.get("extracted_lines", []),
        image_stats=final_state.get("image_stats", []),
        total_tokens=final_state.get("total_tokens", 0),
        total_cost=round(float(final_state.get("total_cost", 0.0)), 6),
        cache_hits=final_state.get("cache_hits", 0),
        repairs_made=final_state.get("repairs_made", 0),
        error_message=final_state.get("error_message"),
    )
