"""Catalogue matching (suggest-only / qualifier-preserving) built on CatalogueRetriever."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from extraction_core.gemini_client import GeminiClient
from extraction_core.nlp import (
    normalize_purity,
    normalize_tamil,
    normalize_unit,
    split_head_and_qualifiers,
)
from extraction_core.profile import ProjectProfile
from extraction_core.retrieval import CatalogueRetriever, MatchOutcome
from extraction_core.schemas import ExtractedLineSchema


@dataclass
class MatchedLine:
    line: ExtractedLineSchema
    catalogue_item_id: int | None
    suggested_catalogue_item_id: int | None
    match_method: str
    match_score: float


def _preserve_qualifier_in_name(matched_en: str, qualifier: str | None) -> str:
    if not qualifier:
        return matched_en
    if qualifier.lower() in matched_en.lower():
        return matched_en
    return f"{qualifier} {matched_en}".strip()


def apply_catalogue_matching(
    lines: list[ExtractedLineSchema],
    *,
    session: Session,
    client_id: int,
    profile: ProjectProfile,
    gemini_client: GeminiClient | None = None,
    job_id: str | None = None,
) -> list[MatchedLine]:
    """Normalise units/purity/qualifiers and resolve lines against the catalogue without dropping qualifiers."""
    retriever = CatalogueRetriever(
        session=session,
        client_id=client_id,
        profile=profile,
        gemini_client=gemini_client,
    )

    # Normalise fields first
    for ln in lines:
        ln.raw_line_text = normalize_tamil(ln.raw_line_text)
        raw_name = ln.name_en or ln.product_name or ln.original_name or ln.raw_line_text
        if not ln.original_name:
            ln.original_name = raw_name
        _head, qual, spec = split_head_and_qualifiers(raw_name, profile)
        if qual and not ln.qualifier:
            ln.qualifier = qual
        if spec and not ln.size_spec and not ln.purity:
            if spec.upper() in {"22K", "24K", "18K", "925", "999", "916"}:
                ln.purity = spec
            else:
                ln.size_spec = spec
        if ln.purity:
            ln.purity = normalize_purity(ln.purity, profile)
        if ln.unit:
            ln.unit = normalize_unit(ln.unit, profile)

    resolved = retriever.resolve_lines(lines, job_id=job_id)
    output: list[MatchedLine] = []

    for ln, outcome in resolved:
        if outcome.catalogue_item_id is not None and outcome.english_name:
            preserved_en = _preserve_qualifier_in_name(outcome.english_name, ln.qualifier)
            ln.name_en = preserved_en
            ln.product_name = preserved_en
            if outcome.tamil_name and not ln.name_ta:
                ln.name_ta = outcome.tamil_name
            if outcome.tanglish_name and not ln.name_tanglish:
                ln.name_tanglish = outcome.tanglish_name
            if outcome.category and not ln.category:
                ln.category = outcome.category
        else:
            # Unmatched: keep model reading, flag needs_review
            ln.needs_review = True
            if not ln.review_reason:
                ln.review_reason = "Unmatched catalogue item"
            if not ln.name_en and ln.product_name:
                ln.name_en = ln.product_name

        output.append(
            MatchedLine(
                line=ln,
                catalogue_item_id=outcome.catalogue_item_id,
                suggested_catalogue_item_id=outcome.suggested_catalogue_item_id,
                match_method=outcome.match_method,
                match_score=outcome.match_score,
            )
        )

    return output
