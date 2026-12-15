"""4-stage RAG retrieval: exact -> lexical (rapidfuzz + 3-gram) -> embedding -> constrained LLM verify + learning loop."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from pydantic import BaseModel
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import CatalogueAlias, CatalogueItem, Correction
from extraction_core.embeddings import EmbeddingIndex, get_or_embed_queries, sync_catalogue_embeddings
from extraction_core.gemini_client import GeminiClient
from extraction_core.nlp import normalize_alias_key, normalize_tamil, split_head_and_qualifiers
from extraction_core.profile import ProjectProfile
from extraction_core.prompts import build_constrained_verify_prompt
from extraction_core.schemas import ExtractedLineSchema

logger = logging.getLogger(__name__)


def _char_trigrams(text: str) -> set[str]:
    padded = f"  {text}  "
    if len(padded) < 3:
        return {padded}
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def _trigram_sim(a: str, b: str) -> float:
    ta = _char_trigrams(a)
    tb = _char_trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass
class RetrievalCandidate:
    catalogue_item_id: int
    english_name: str
    tamil_name: str
    tanglish_name: str
    category: str
    lexical_score: float
    embedding_score: float
    fused_score: float


@dataclass
class MatchOutcome:
    catalogue_item_id: int | None = None
    suggested_catalogue_item_id: int | None = None
    match_method: str = "none"
    match_score: float = 0.0
    english_name: str | None = None
    tamil_name: str | None = None
    tanglish_name: str | None = None
    category: str | None = None
    candidates: list[RetrievalCandidate] = field(default_factory=list)


class VerifyChoice(BaseModel):
    line_key: str
    chosen_id: str


class BatchedVerifyResponse(BaseModel):
    decisions: list[VerifyChoice] = []


class CatalogueRetriever:
    """Loads catalogue items/aliases + EmbeddingIndex and runs 4-stage retrieval."""

    def __init__(
        self,
        session: Session,
        client_id: int,
        profile: ProjectProfile,
        gemini_client: GeminiClient | None = None,
        embedding_index: EmbeddingIndex | None = None,
    ):
        self.session = session
        self.client_id = client_id
        self.profile = profile
        self.gemini_client = gemini_client

        items = session.scalars(
            select(CatalogueItem).where(CatalogueItem.client_id == client_id, CatalogueItem.active.is_(True))
        ).all()
        self.items_by_id: dict[int, CatalogueItem] = {it.id: it for it in items}

        aliases = session.scalars(
            select(CatalogueAlias)
            .join(CatalogueItem, CatalogueItem.id == CatalogueAlias.catalogue_item_id)
            .where(CatalogueItem.client_id == client_id, CatalogueItem.active.is_(True))
        ).all()
        self.aliases: list[CatalogueAlias] = list(aliases)
        self.exact_map: dict[str, list[CatalogueAlias]] = {}
        for al in self.aliases:
            self.exact_map.setdefault(al.alias_key, []).append(al)

        if embedding_index is not None:
            self.embedding_index = embedding_index
        else:
            emb_model = gemini_client.settings.embedding_model if gemini_client else "gemini-embedding-001"
            self.embedding_index = EmbeddingIndex.from_db(session, client_id=client_id, model=emb_model)

    def _lexical_scores_per_item(self, head_key: str) -> dict[int, float]:
        if not head_key:
            return {}
        best: dict[int, float] = {}
        for al in self.aliases:
            r_exactish = fuzz.ratio(head_key, al.alias_key) / 100.0
            rf = fuzz.token_set_ratio(head_key, al.alias_key) / 100.0
            tg = _trigram_sim(head_key, al.alias_key)
            score = 0.4 * r_exactish + 0.3 * rf + 0.3 * tg
            iid = al.catalogue_item_id
            if iid not in best or score > best[iid]:
                best[iid] = score
        return best

    def retrieve_candidates(
        self,
        query_text: str,
        query_vec: np.ndarray | None = None,
        top_k: int = 5,
    ) -> tuple[MatchOutcome, list[RetrievalCandidate]]:
        """Run Stage 1 (exact), Stage 2 (lexical), Stage 3 (embedding) and fuse."""
        head, _qual, _spec = split_head_and_qualifiers(query_text, self.profile)
        head_key = normalize_alias_key(head)
        full_key = normalize_alias_key(query_text)

        # Stage 1: Exact match (check full_key first so "Gold Ring" matches "Gold Ring" before "Ring", then head_key)
        for key in (full_key, head_key):
            if key and key in self.exact_map:
                hit_alias = self.exact_map[key][0]
                item = self.items_by_id[hit_alias.catalogue_item_id]
                cand = RetrievalCandidate(
                    catalogue_item_id=item.id,
                    english_name=item.english_name,
                    tamil_name=item.tamil_name,
                    tanglish_name=item.tanglish_name,
                    category=item.category,
                    lexical_score=1.0,
                    embedding_score=1.0,
                    fused_score=1.0,
                )
                return (
                    MatchOutcome(
                        catalogue_item_id=item.id,
                        suggested_catalogue_item_id=item.id,
                        match_method="exact",
                        match_score=1.0,
                        english_name=item.english_name,
                        tamil_name=item.tamil_name,
                        tanglish_name=item.tanglish_name,
                        category=item.category,
                        candidates=[cand],
                    ),
                    [cand],
                )

        # Stage 2: Lexical
        lex_scores = self._lexical_scores_per_item(head_key or full_key)

        # Stage 3: Embedding
        emb_scores: dict[int, float] = {}
        if query_vec is not None and len(self.embedding_index.entries) > 0:
            emb_scores = self.embedding_index.search(query_vec, top_k=max(10, top_k * 2))

        all_item_ids = set(lex_scores.keys()) | set(emb_scores.keys())
        has_emb = len(emb_scores) > 0

        candidates: list[RetrievalCandidate] = []
        for iid in all_item_ids:
            item = self.items_by_id.get(iid)
            if item is None:
                continue
            l_s = lex_scores.get(iid, 0.0)
            e_s = emb_scores.get(iid, 0.0)
            fused = (0.5 * l_s + 0.5 * e_s) if has_emb else l_s
            candidates.append(
                RetrievalCandidate(
                    catalogue_item_id=iid,
                    english_name=item.english_name,
                    tamil_name=item.tamil_name,
                    tanglish_name=item.tanglish_name,
                    category=item.category,
                    lexical_score=round(l_s, 4),
                    embedding_score=round(e_s, 4),
                    fused_score=round(fused, 4),
                )
            )

        candidates.sort(key=lambda c: c.fused_score, reverse=True)
        top_cands = candidates[:top_k]

        if not top_cands:
            return MatchOutcome(match_method="none", match_score=0.0), []

        best = top_cands[0]
        second_score = top_cands[1].fused_score if len(top_cands) > 1 else 0.0
        margin = best.fused_score - second_score

        # Auto-accept threshold from section 10B
        if best.fused_score >= 0.92 and margin >= 0.08:
            method = "embedding" if best.embedding_score >= best.lexical_score else "lexical"
            return (
                MatchOutcome(
                    catalogue_item_id=best.catalogue_item_id,
                    suggested_catalogue_item_id=best.catalogue_item_id,
                    match_method=method,
                    match_score=best.fused_score,
                    english_name=best.english_name,
                    tamil_name=best.tamil_name,
                    tanglish_name=best.tanglish_name,
                    category=best.category,
                    candidates=top_cands,
                ),
                top_cands,
            )

        return (
            MatchOutcome(
                catalogue_item_id=None,
                suggested_catalogue_item_id=best.catalogue_item_id,
                match_method="none",
                match_score=best.fused_score,
                candidates=top_cands,
            ),
            top_cands,
        )

    def resolve_lines(
        self,
        lines: list[ExtractedLineSchema],
        job_id: str | None = None,
    ) -> list[tuple[ExtractedLineSchema, MatchOutcome]]:
        """Resolve a batch of extracted lines through Stages 1-4."""
        queries: list[str] = []
        full_queries: list[str] = []
        for ln in lines:
            base_name = ln.name_en or ln.product_name or ln.original_name or ln.raw_line_text
            if ln.qualifier and ln.qualifier.lower() not in base_name.lower():
                raw_name = f"{ln.qualifier} {base_name}".strip()
            else:
                raw_name = base_name
            full_queries.append(raw_name)
            head, _q, _s = split_head_and_qualifiers(raw_name, self.profile)
            queries.append(head or raw_name)

        query_vecs: dict[str, np.ndarray] = {}
        if self.gemini_client is not None and len(self.embedding_index.entries) > 0:
            query_vecs = get_or_embed_queries(
                self.session,
                queries=queries,
                gemini_client=self.gemini_client,
                model=self.gemini_client.settings.embedding_model,
                dims=self.gemini_client.settings.embedding_dims,
                client_id=self.client_id,
                job_id=job_id,
            )

        results: list[tuple[ExtractedLineSchema, MatchOutcome]] = []
        unresolved_indices: list[int] = []

        for idx, (ln, q_head, raw_name) in enumerate(zip(lines, queries, full_queries)):
            outcome, _cands = self.retrieve_candidates(raw_name, query_vec=query_vecs.get(q_head))
            results.append((ln, outcome))
            if outcome.catalogue_item_id is None and outcome.candidates:
                unresolved_indices.append(idx)

        # Stage 4: ONE batched constrained call to MODEL_CHEAP for unresolved lines
        if unresolved_indices and self.gemini_client is not None and self.gemini_client._client is not None:
            payload = []
            for idx in unresolved_indices:
                ln, outcome = results[idx]
                payload.append(
                    {
                        "line_key": str(idx),
                        "raw_line_text": ln.raw_line_text,
                        "reading": ln.name_en or ln.product_name or ln.raw_line_text,
                        "candidates": [
                            {
                                "id": str(c.catalogue_item_id),
                                "english_name": c.english_name,
                                "tamil_name": c.tamil_name,
                                "tanglish_name": c.tanglish_name,
                            }
                            for c in outcome.candidates[:5]
                        ],
                    }
                )
            try:
                prompt = build_constrained_verify_prompt(payload)
                resp, _meta = self.gemini_client.generate_structured(
                    model=self.gemini_client.settings.model_cheap,
                    prompt=prompt,
                    response_schema=BatchedVerifyResponse,
                    expected_lines=len(payload),
                    session=self.session,
                    job_id=job_id,
                    client_id=self.client_id,
                )
                decision_map = {d.line_key: d.chosen_id for d in resp.decisions}
                for idx in unresolved_indices:
                    ln, outcome = results[idx]
                    chosen = decision_map.get(str(idx), "none")
                    if chosen != "none" and chosen.isdigit():
                        chosen_id = int(chosen)
                        top2_ids = {c.catalogue_item_id for c in outcome.candidates[:2]}
                        if chosen_id in top2_ids and chosen_id in self.items_by_id:
                            item = self.items_by_id[chosen_id]
                            outcome.catalogue_item_id = item.id
                            outcome.suggested_catalogue_item_id = item.id
                            outcome.match_method = "llm_verify"
                            outcome.english_name = item.english_name
                            outcome.tamil_name = item.tamil_name
                            outcome.tanglish_name = item.tanglish_name
                            outcome.category = item.category
                        elif chosen_id in self.items_by_id:
                            outcome.suggested_catalogue_item_id = chosen_id
                            ln.needs_review = True
            except Exception as exc:
                logger.warning("Stage 4 constrained verify skipped: %s", exc)

        return results


def approve_learned_alias(
    session: Session,
    catalogue_item_id: int,
    alias_text: str,
    gemini_client: GeminiClient | None = None,
    correction_id: int | None = None,
) -> CatalogueAlias:
    """Create a learned alias ONLY after operator approval, and embed it."""
    cleaned = normalize_tamil(alias_text)
    key = normalize_alias_key(cleaned)
    script = "tamil" if any("\u0b80" <= ch <= "\u0bff" for ch in cleaned) else "latin"

    existing = session.scalar(
        select(CatalogueAlias).where(
            CatalogueAlias.catalogue_item_id == catalogue_item_id,
            CatalogueAlias.alias_key == key,
        )
    )
    if existing is None:
        existing = CatalogueAlias(
            catalogue_item_id=catalogue_item_id,
            alias_text=cleaned,
            alias_key=key,
            script=script,
            kind="learned",
            source="operator",
            verified=True,
        )
        session.add(existing)
        session.flush()

    if correction_id is not None:
        corr = session.get(Correction, correction_id)
        if corr is not None:
            corr.approved = True

    if gemini_client is not None and gemini_client._client is not None:
        item = session.get(CatalogueItem, catalogue_item_id)
        if item is not None:
            sync_catalogue_embeddings(session, client_id=item.client_id, gemini_client=gemini_client)

    session.flush()
    return existing


def get_similar_past_corrections(
    session: Session,
    raw_text: str,
    limit: int = 3,
) -> list[dict[str, str]]:
    """Retrieve up to 3 similar approved past corrections for repair few-shot examples."""
    rows = session.scalars(
        select(Correction).where(Correction.approved.is_(True))
    ).all()
    if not rows:
        return []
    key = normalize_alias_key(raw_text)
    scored = [
        (fuzz.token_set_ratio(key, normalize_alias_key(r.raw_text)), r)
        for r in rows
    ]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {"raw_text": r.raw_text, "right_value": r.right_value}
        for score, r in scored[:limit]
        if score >= 40
    ]
