"""Repository functions for ``embeddings`` (chunk storage, vector + keyword search)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, delete, func, literal, select
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Document, Embedding, Extraction
from app.domain.enums import DocumentStatus
from app.repositories.documents import escape_like
from app.repositories.errors import EmbeddingDimensionError, InvalidArgumentError
from app.repositories.inputs import EmbeddingCreate
from app.search.snippets import SENTINEL_START, SENTINEL_STOP, finalize_headline


@dataclass(frozen=True, slots=True)
class SearchHit:
    """A matching chunk. ``score`` is cosine similarity (semantic) or ts_rank (keyword)."""

    document_id: uuid.UUID
    chunk_index: int
    page_number: int | None
    chunk_text: str
    score: float
    snippet: str | None = None


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """Optional structured metadata and extraction filters for search queries."""

    document_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    status: DocumentStatus | None = None
    supplier: str | None = None
    invoice_number: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    min_total: Decimal | None = None
    max_total: Decimal | None = None
    currency: str | None = None

    @property
    def needs_document_join(self) -> bool:
        return self.status is not None or self.owner_id is not None

    @property
    def needs_extraction_join(self) -> bool:
        return any(
            val is not None and (not isinstance(val, str) or bool(val.strip()))
            for val in (
                self.supplier,
                self.invoice_number,
                self.date_from,
                self.date_to,
                self.min_total,
                self.max_total,
                self.currency,
            )
        )


def _apply_search_filters(
    stmt: Select[Any],
    document_id: uuid.UUID | None,
    filters: SearchFilters | None,
) -> Select[Any]:
    """Attach optional document and latest-extraction filters to a search SELECT."""
    if document_id is not None:
        stmt = stmt.where(Embedding.document_id == document_id)
    if filters is None:
        return stmt
    if filters.document_id is not None:
        stmt = stmt.where(Embedding.document_id == filters.document_id)
    if filters.needs_document_join:
        stmt = stmt.join(Document, Document.id == Embedding.document_id)
        if filters.status is not None:
            stmt = stmt.where(Document.status == filters.status)
        if filters.owner_id is not None:
            stmt = stmt.where(Document.owner_id == filters.owner_id)
    if filters.needs_extraction_join:
        ranked = select(
            Extraction,
            func.row_number()
            .over(partition_by=Extraction.document_id, order_by=Extraction.version.desc())
            .label("rn"),
        ).subquery("ranked_search_ext")
        latest = select(ranked).where(ranked.c.rn == 1).subquery("latest_search_ext")
        stmt = stmt.join(latest, latest.c.document_id == Embedding.document_id)
        if filters.supplier is not None and filters.supplier.strip():
            stmt = stmt.where(
                latest.c.supplier_name.ilike(
                    f"%{escape_like(filters.supplier.strip())}%", escape="\\"
                )
            )
        if filters.invoice_number is not None and filters.invoice_number.strip():
            stmt = stmt.where(
                latest.c.invoice_number.ilike(
                    f"%{escape_like(filters.invoice_number.strip())}%", escape="\\"
                )
            )
        if filters.date_from is not None:
            stmt = stmt.where(latest.c.invoice_date >= filters.date_from)
        if filters.date_to is not None:
            stmt = stmt.where(latest.c.invoice_date <= filters.date_to)
        if filters.min_total is not None:
            stmt = stmt.where(latest.c.total >= filters.min_total)
        if filters.max_total is not None:
            stmt = stmt.where(latest.c.total <= filters.max_total)
        if filters.currency is not None and filters.currency.strip():
            stmt = stmt.where(latest.c.currency == filters.currency.strip().upper())
    return stmt


def _check_dimension(vector: Sequence[float], expected_dimension: int) -> None:
    if len(vector) != expected_dimension:
        raise EmbeddingDimensionError(
            f"embedding has {len(vector)} dimensions, expected {expected_dimension}"
        )


def _check_top_k(top_k: int, max_top_k: int) -> None:
    if not 1 <= top_k <= max_top_k:
        raise InvalidArgumentError(f"top_k must be between 1 and {max_top_k}, got {top_k}")


def upsert_embeddings(
    session: Session,
    document_id: uuid.UUID,
    chunks: Sequence[EmbeddingCreate],
    *,
    expected_dimension: int,
) -> int:
    """Insert or replace a batch of chunks, idempotent on ``(document_id, chunk_index)``.

    Raises:
        EmbeddingDimensionError: any vector length differs from ``expected_dimension``.
    """
    if not chunks:
        return 0
    indexes = [c.chunk_index for c in chunks]
    if len(indexes) != len(set(indexes)):
        raise InvalidArgumentError("duplicate chunk_index within one batch")
    for chunk in chunks:
        _check_dimension(chunk.embedding, expected_dimension)

    stmt = pg_insert(Embedding).values(
        [
            {
                "id": uuid.uuid4(),
                "document_id": document_id,
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "chunk_text": c.chunk_text,
                "embedding": c.embedding,
                "embedding_model": c.embedding_model,
            }
            for c in chunks
        ]
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_embeddings_document_chunk",
        set_={
            "chunk_text": stmt.excluded.chunk_text,
            "page_number": stmt.excluded.page_number,
            "embedding": stmt.excluded.embedding,
            "embedding_model": stmt.excluded.embedding_model,
        },
    )
    session.execute(stmt)
    return len(chunks)


def delete_embeddings(session: Session, document_id: uuid.UUID) -> int:
    """Delete all chunks of a document (e.g. before re-indexing). Returns rows deleted."""
    result = session.execute(delete(Embedding).where(Embedding.document_id == document_id))
    return int(result.rowcount)  # type: ignore[attr-defined]


def count_embeddings(session: Session, document_id: uuid.UUID) -> int:
    """Return the number of stored chunks for a document."""
    stmt = select(func.count()).select_from(Embedding).where(Embedding.document_id == document_id)
    return int(session.scalar(stmt) or 0)


def semantic_search(
    session: Session,
    query_vector: Sequence[float],
    *,
    top_k: int,
    max_top_k: int,
    ef_search: int,
    expected_dimension: int,
    document_id: uuid.UUID | None = None,
    filters: SearchFilters | None = None,
    min_score: float = 0.0,
) -> list[SearchHit]:
    """Nearest chunks by cosine distance (served by the HNSW index).

    ``hnsw.ef_search`` is set transaction-locally via parameterized ``set_config``.
    When ``min_score > 0.0``, chunks with cosine similarity below ``min_score`` are excluded.
    """
    _check_top_k(top_k, max_top_k)
    _check_dimension(query_vector, expected_dimension)
    if ef_search < 1:
        raise InvalidArgumentError("ef_search must be >= 1")
    if not 0.0 <= min_score <= 1.0:
        raise InvalidArgumentError("min_score must be between 0.0 and 1.0")

    session.execute(select(func.set_config("hnsw.ef_search", str(ef_search), True)))
    distance = Embedding.embedding.cosine_distance(list(query_vector))
    stmt = select(
        Embedding.document_id,
        Embedding.chunk_index,
        Embedding.page_number,
        Embedding.chunk_text,
        distance.label("d"),
    )
    stmt = _apply_search_filters(stmt, document_id, filters)
    if min_score > 0.0:
        stmt = stmt.where(distance <= (1.0 - min_score))
    stmt = stmt.order_by(distance).limit(top_k)
    return [
        SearchHit(r.document_id, r.chunk_index, r.page_number, r.chunk_text, 1.0 - float(r.d))
        for r in session.execute(stmt)
    ]


def keyword_search(
    session: Session,
    query: str,
    *,
    top_k: int,
    max_top_k: int,
    fts_config: str,
    document_id: uuid.UUID | None = None,
    filters: SearchFilters | None = None,
    snippet_max_chars: int = 240,
    highlight_start: str = "<mark>",
    highlight_stop: str = "</mark>",
) -> list[SearchHit]:
    """Full-text search over chunk text (served by the GIN index on ``text_search``).

    Uses ``websearch_to_tsquery`` so user input like ``"acme invoice" -draft`` is
    safe and never parsed as raw tsquery syntax. Blank queries return no hits.
    """
    _check_top_k(top_k, max_top_k)
    if not query.strip():
        return []
    tsquery = func.websearch_to_tsquery(literal(fts_config).cast(REGCONFIG), query)
    rank = func.ts_rank(Embedding.text_search, tsquery)
    max_words = max(8, min(60, snippet_max_chars // 6))
    headline_opts = (
        f"StartSel={SENTINEL_START}, StopSel={SENTINEL_STOP}, "
        f"MaxFragments=2, MinWords=5, MaxWords={max_words}, FragmentDelimiter= ... "
    )
    headline = func.ts_headline(
        literal(fts_config).cast(REGCONFIG),
        Embedding.chunk_text,
        tsquery,
        literal(headline_opts),
    )
    stmt = select(
        Embedding.document_id,
        Embedding.chunk_index,
        Embedding.page_number,
        Embedding.chunk_text,
        rank.label("rank"),
        headline.label("headline"),
    ).where(Embedding.text_search.op("@@")(tsquery))
    stmt = _apply_search_filters(stmt, document_id, filters)
    stmt = stmt.order_by(rank.desc(), Embedding.document_id, Embedding.chunk_index).limit(top_k)
    return [
        SearchHit(
            r.document_id,
            r.chunk_index,
            r.page_number,
            r.chunk_text,
            float(r.rank),
            snippet=finalize_headline(
                str(r.headline or ""),
                start_tag=highlight_start,
                stop_tag=highlight_stop,
            ),
        )
        for r in session.execute(stmt)
    ]
