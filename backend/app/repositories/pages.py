"""Repository functions for ``document_pages`` (bounded-memory, idempotent batch writes)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import DocumentPage
from app.repositories.errors import InvalidArgumentError
from app.repositories.inputs import PageCreate, Pagination


def upsert_pages(session: Session, document_id: uuid.UUID, pages: Sequence[PageCreate]) -> int:
    """Insert or replace one batch of pages in a single statement.

    Idempotent on ``(document_id, page_number)``: if a Celery task is retried after
    a partial run, re-writing the same batch overwrites rather than duplicates.
    Callers should pass one page batch at a time (``PDF_PAGE_BATCH_SIZE``) so
    memory stays bounded for very large documents.

    Returns:
        Number of pages written.
    """
    if not pages:
        return 0
    numbers = [p.page_number for p in pages]
    if len(numbers) != len(set(numbers)):
        raise InvalidArgumentError("duplicate page_number within one batch")

    stmt = pg_insert(DocumentPage).values(
        [
            {
                "id": uuid.uuid4(),
                "document_id": document_id,
                "page_number": p.page_number,
                "extracted_text": p.extracted_text,
                "extraction_method": p.extraction_method.value,
                "ocr_confidence": p.ocr_confidence,
            }
            for p in pages
        ]
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_document_pages_document_page",
        set_={
            "extracted_text": stmt.excluded.extracted_text,
            "extraction_method": stmt.excluded.extraction_method,
            "ocr_confidence": stmt.excluded.ocr_confidence,
        },
    )
    session.execute(stmt)
    return len(pages)


def get_pages(
    session: Session, document_id: uuid.UUID, pagination: Pagination
) -> Sequence[DocumentPage]:
    """Return one page window of a document ordered by page number."""
    stmt = (
        select(DocumentPage)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number)
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return session.scalars(stmt).all()


def iter_page_batches(
    session: Session, document_id: uuid.UUID, batch_size: int
) -> Iterator[Sequence[DocumentPage]]:
    """Yield pages in ``batch_size`` chunks using keyset pagination (bounded memory).

    Each batch is expunged from the session after being yielded, so the identity
    map does not accumulate all pages of a 1,000-page document.
    """
    if batch_size < 1:
        raise InvalidArgumentError("batch_size must be >= 1")
    last_page = 0
    while True:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id, DocumentPage.page_number > last_page)
            .order_by(DocumentPage.page_number)
            .limit(batch_size)
        )
        batch = session.scalars(stmt).all()
        if not batch:
            return
        yield batch
        last_page = batch[-1].page_number
        for page in batch:
            session.expunge(page)


def count_pages(session: Session, document_id: uuid.UUID) -> int:
    """Return the number of persisted pages for a document."""
    stmt = (
        select(func.count())
        .select_from(DocumentPage)
        .where(DocumentPage.document_id == document_id)
    )
    return int(session.scalar(stmt) or 0)


def low_confidence_ocr_pages(
    session: Session, document_id: uuid.UUID, threshold: float
) -> list[int]:
    """Page numbers of OCR pages whose confidence is below ``threshold``."""
    stmt = (
        select(DocumentPage.page_number)
        .where(
            DocumentPage.document_id == document_id,
            DocumentPage.ocr_confidence.is_not(None),
            DocumentPage.ocr_confidence < threshold,
        )
        .order_by(DocumentPage.page_number)
    )
    return list(session.scalars(stmt))
