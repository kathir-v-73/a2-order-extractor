"""Embedding storage, caching, and in-memory L2-normalised NumPy vector index."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import CatalogueAlias, CatalogueEmbedding, CatalogueItem, QueryEmbeddingCache
from extraction_core.gemini_client import GeminiClient
from extraction_core.tokens import hash_text

logger = logging.getLogger(__name__)


def pack_vector(vec: list[float] | np.ndarray) -> bytes:
    """Serialise a float vector to float32 bytes for LONGBLOB storage."""
    arr = np.asarray(vec, dtype=np.float32)
    return arr.tobytes()


def unpack_vector(blob: bytes) -> np.ndarray:
    """Deserialise float32 bytes back to a 1D NumPy array."""
    return np.frombuffer(blob, dtype=np.float32).copy()


def _l2_normalize_matrix(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return mat / norms


@dataclass
class IndexedAlias:
    alias_id: int
    catalogue_item_id: int
    alias_text: str
    alias_key: str


class EmbeddingIndex:
    """In-memory L2-normalised NumPy cosine-similarity index over catalogue_embeddings."""

    def __init__(self, entries: list[IndexedAlias], matrix: np.ndarray):
        self.entries = entries
        self.matrix = _l2_normalize_matrix(matrix.astype(np.float32)) if len(entries) > 0 else np.empty((0, 0), dtype=np.float32)

    @classmethod
    def from_db(cls, session: Session, client_id: int, model: str) -> "EmbeddingIndex":
        """Load all stored embeddings for a client+model into memory."""
        stmt = (
            select(CatalogueEmbedding, CatalogueAlias)
            .join(CatalogueAlias, CatalogueAlias.id == CatalogueEmbedding.alias_id)
            .join(CatalogueItem, CatalogueItem.id == CatalogueAlias.catalogue_item_id)
            .where(
                CatalogueItem.client_id == client_id,
                CatalogueItem.active.is_(True),
                CatalogueEmbedding.model == model,
            )
        )
        entries: list[IndexedAlias] = []
        vectors: list[np.ndarray] = []
        for emb, alias in session.execute(stmt).all():
            entries.append(
                IndexedAlias(
                    alias_id=alias.id,
                    catalogue_item_id=alias.catalogue_item_id,
                    alias_text=alias.alias_text,
                    alias_key=alias.alias_key,
                )
            )
            vectors.append(unpack_vector(emb.vector))

        if not vectors:
            return cls(entries=[], matrix=np.empty((0, 0), dtype=np.float32))
        mat = np.vstack(vectors)
        return cls(entries=entries, matrix=mat)

    def search(self, query_vec: list[float] | np.ndarray, top_k: int = 5) -> dict[int, float]:
        """Return {catalogue_item_id: best_cosine_similarity} for top matching items."""
        if len(self.entries) == 0:
            return {}
        q = np.asarray(query_vec, dtype=np.float32)
        q_norm = np.linalg.norm(q)
        if q_norm == 0:
            return {}
        q = q / q_norm
        sims = self.matrix @ q
        # Aggregate best score per catalogue_item_id
        best_per_item: dict[int, float] = {}
        for idx, score in enumerate(sims.tolist()):
            item_id = self.entries[idx].catalogue_item_id
            if item_id not in best_per_item or score > best_per_item[item_id]:
                best_per_item[item_id] = float(score)
        sorted_items = sorted(best_per_item.items(), key=lambda x: x[1], reverse=True)[:top_k]
        return dict(sorted_items)


def sync_catalogue_embeddings(
    session: Session,
    client_id: int,
    gemini_client: GeminiClient,
    model: str | None = None,
    dims: int | None = None,
    batch_size: int = 64,
) -> int:
    """Embed any catalogue aliases whose text_hash is missing or changed."""
    emb_model = model or gemini_client.settings.embedding_model
    emb_dims = dims or gemini_client.settings.embedding_dims

    stmt = (
        select(CatalogueAlias, CatalogueItem.category)
        .join(CatalogueItem, CatalogueItem.id == CatalogueAlias.catalogue_item_id)
        .where(CatalogueItem.client_id == client_id, CatalogueItem.active.is_(True))
    )
    rows = session.execute(stmt).all()
    existing_map = {
        e.alias_id: e
        for e in session.scalars(
            select(CatalogueEmbedding).where(CatalogueEmbedding.model == emb_model)
        ).all()
    }

    to_embed: list[tuple[CatalogueAlias, str, str]] = []
    for alias, category in rows:
        chunk_text = f"{alias.alias_text} | {category}" if category else alias.alias_text
        t_hash = hash_text(chunk_text)
        existing = existing_map.get(alias.id)
        if existing is None or existing.text_hash != t_hash:
            to_embed.append((alias, chunk_text, t_hash))

    embedded_count = 0
    for i in range(0, len(to_embed), batch_size):
        batch = to_embed[i : i + batch_size]
        vectors = gemini_client.embed_texts(
            [b[1] for b in batch],
            task_type="RETRIEVAL_DOCUMENT",
            model=emb_model,
            dims=emb_dims,
            session=session,
            client_id=client_id,
        )
        for (alias, _txt, t_hash), vec in zip(batch, vectors):
            existing = existing_map.get(alias.id)
            blob = pack_vector(vec)
            if existing is None:
                session.add(
                    CatalogueEmbedding(
                        alias_id=alias.id,
                        model=emb_model,
                        dims=len(vec),
                        vector=blob,
                        text_hash=t_hash,
                    )
                )
            else:
                existing.vector = blob
                existing.dims = len(vec)
                existing.text_hash = t_hash
            embedded_count += 1
        session.flush()
    return embedded_count


def get_or_embed_queries(
    session: Session,
    queries: list[str],
    gemini_client: GeminiClient | None,
    model: str,
    dims: int,
    client_id: int | None = None,
    job_id: str | None = None,
) -> dict[str, np.ndarray]:
    """Batch-fetch query embeddings from query_embedding_cache or embed missing ones."""
    result: dict[str, np.ndarray] = {}
    unique_queries = [q for q in dict.fromkeys(queries) if q.strip()]
    if not unique_queries:
        return result

    hashes = {q: hash_text(q) for q in unique_queries}
    cached_rows = session.scalars(
        select(QueryEmbeddingCache).where(
            QueryEmbeddingCache.model == model,
            QueryEmbeddingCache.text_hash.in_(list(hashes.values())),
        )
    ).all()
    cached_by_hash = {r.text_hash: unpack_vector(r.vector) for r in cached_rows}

    missing: list[str] = []
    for q in unique_queries:
        vec = cached_by_hash.get(hashes[q])
        if vec is not None:
            result[q] = vec
        else:
            missing.append(q)

    if missing and gemini_client is not None:
        try:
            vectors = gemini_client.embed_texts(
                missing,
                task_type="RETRIEVAL_QUERY",
                model=model,
                dims=dims,
                session=session,
                client_id=client_id,
                job_id=job_id,
            )
            for q, vec in zip(missing, vectors):
                arr = np.asarray(vec, dtype=np.float32)
                result[q] = arr
                session.add(
                    QueryEmbeddingCache(
                        text_hash=hashes[q],
                        model=model,
                        vector=pack_vector(arr),
                    )
                )
            session.flush()
        except Exception as exc:
            logger.warning("Query embedding failed, falling back to lexical-only: %s", exc)

    return result
