"""Repository functions for ``documents``.

Conventions for every repository module:
- Functions take an explicit ``Session`` and never commit; the caller owns the
  transaction boundary (so a pipeline stage can write several tables atomically).
- Only parameterized SQLAlchemy constructs are used; no string-built SQL.
- Nothing here logs document contents.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Document, Extraction
from app.domain.enums import ALLOWED_STATUS_TRANSITIONS, DocumentStatus
from app.repositories.errors import (
    InvalidArgumentError,
    InvalidStatusTransitionError,
    NotFoundError,
)
from app.repositories.inputs import DocumentCreate, Pagination

logger = get_logger(__name__)


def escape_like(term: str) -> str:
    """Escape SQL ``LIKE``/``ILIKE`` wildcards (``\\``, ``%``, ``_``) with backslash."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def create_document(session: Session, data: DocumentCreate) -> Document:
    """Insert a new document in status ``queued`` and return it (flushed, not committed)."""
    document = Document(
        owner_id=data.owner_id,
        original_filename=data.original_filename,
        stored_path=data.stored_path,
        mime_type=data.mime_type,
        size_bytes=data.size_bytes,
        sha256=data.sha256,
        status=DocumentStatus.QUEUED,
    )
    session.add(document)
    session.flush()
    logger.info(
        "document_created",
        document_id=str(document.id),
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
    )
    return document


def get_document(session: Session, document_id: uuid.UUID) -> Document | None:
    """Return the document with ``document_id`` or ``None``."""
    return session.get(Document, document_id)


def get_document_or_raise(session: Session, document_id: uuid.UUID) -> Document:
    """Return the document with ``document_id`` or raise ``NotFoundError``."""
    document = get_document(session, document_id)
    if document is None:
        raise NotFoundError("Document", document_id)
    return document


def find_documents_by_sha256(session: Session, sha256: str) -> Sequence[Document]:
    """Return all documents whose content hash equals ``sha256`` (oldest first)."""
    stmt = (
        select(Document)
        .where(Document.sha256 == sha256.lower())
        .order_by(Document.created_at, Document.id)
    )
    return session.scalars(stmt).all()


def find_documents_by_sha256_batch(
    session: Session,
    sha256s: Sequence[str],
    *,
    owner_id: uuid.UUID | None = None,
) -> dict[str, list[uuid.UUID]]:
    """Fetch matching document IDs for a batch of SHA-256 hashes in one SQL query."""
    normalized = sorted({s.lower() for s in sha256s if s})
    if not normalized:
        return {}
    stmt = select(Document.sha256, Document.id).where(Document.sha256.in_(normalized))
    if owner_id is not None:
        stmt = stmt.where(Document.owner_id == owner_id)
    stmt = stmt.order_by(Document.created_at, Document.id)
    grouped: dict[str, list[uuid.UUID]] = {}
    for digest, doc_id in session.execute(stmt):
        grouped.setdefault(digest, []).append(doc_id)
    return grouped


def list_documents(
    session: Session,
    pagination: Pagination,
    status: DocumentStatus | None = None,
    *,
    owner_id: uuid.UUID | None = None,
) -> Sequence[Document]:
    """List documents newest first, optionally filtered by status and owner."""
    stmt = select(Document).order_by(Document.created_at.desc(), Document.id)
    if status is not None:
        stmt = stmt.where(Document.status == status)
    if owner_id is not None:
        stmt = stmt.where(Document.owner_id == owner_id)
    stmt = stmt.limit(pagination.limit).offset(pagination.offset)
    return session.scalars(stmt).all()


def list_documents_filtered(
    session: Session,
    pagination: Pagination,
    *,
    owner_id: uuid.UUID | None = None,
    status: DocumentStatus | None = None,
    supplier: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    invoice_number: str | None = None,
    min_total: Decimal | None = None,
    max_total: Decimal | None = None,
) -> tuple[Sequence[Document], int]:
    """List documents matching metadata and latest-extraction filters with total count."""
    needs_extraction_filter = any(
        val is not None
        for val in (supplier, date_from, date_to, invoice_number, min_total, max_total)
    )
    stmt = select(Document)
    if owner_id is not None:
        stmt = stmt.where(Document.owner_id == owner_id)
    if needs_extraction_filter:
        ranked = select(
            Extraction,
            func.row_number()
            .over(partition_by=Extraction.document_id, order_by=Extraction.version.desc())
            .label("rn"),
        ).subquery("ranked_docs")
        latest = select(ranked).where(ranked.c.rn == 1).subquery("latest_ext")
        stmt = stmt.join(latest, latest.c.document_id == Document.id)
        if supplier is not None and supplier.strip():
            stmt = stmt.where(
                latest.c.supplier_name.ilike(f"%{escape_like(supplier.strip())}%", escape="\\")
            )
        if invoice_number is not None and invoice_number.strip():
            stmt = stmt.where(
                latest.c.invoice_number.ilike(
                    f"%{escape_like(invoice_number.strip())}%", escape="\\"
                )
            )
        if date_from is not None:
            stmt = stmt.where(latest.c.invoice_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(latest.c.invoice_date <= date_to)
        if min_total is not None:
            stmt = stmt.where(latest.c.total >= min_total)
        if max_total is not None:
            stmt = stmt.where(latest.c.total <= max_total)

    if status is not None:
        stmt = stmt.where(Document.status == status)

    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    paged = (
        stmt.order_by(Document.created_at.desc(), Document.id)
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return session.scalars(paged).all(), total


def list_failed_documents(session: Session, limit: int) -> Sequence[Document]:
    """Return failed documents (oldest first) eligible for bulk reprocessing."""
    stmt = (
        select(Document)
        .where(Document.status == DocumentStatus.FAILED)
        .order_by(Document.created_at, Document.id)
        .limit(limit)
    )
    return session.scalars(stmt).all()


def bulk_requeue_failed_documents(
    session: Session,
    limit: int,
    *,
    owner_id: uuid.UUID | None = None,
) -> Sequence[Document]:
    """Transition up to ``limit`` failed documents to ``queued`` in one bulk UPDATE."""
    id_stmt = (
        select(Document.id)
        .where(Document.status == DocumentStatus.FAILED)
        .order_by(Document.created_at, Document.id)
        .limit(limit)
        .with_for_update()
    )
    if owner_id is not None:
        id_stmt = id_stmt.where(Document.owner_id == owner_id)
    doc_ids = list(session.scalars(id_stmt).all())
    if not doc_ids:
        return []
    session.execute(
        update(Document)
        .where(Document.id.in_(doc_ids))
        .values(
            status=DocumentStatus.QUEUED,
            error_message=None,
            updated_at=datetime.now(UTC),
        )
    )
    session.flush()
    rows_by_id = {
        row.id: row
        for row in session.scalars(
            select(Document)
            .where(Document.id.in_(doc_ids))
            .execution_options(populate_existing=True)
        ).all()
    }
    logger.info("documents_bulk_requeued", count=len(doc_ids))
    return [rows_by_id[did] for did in doc_ids if did in rows_by_id]


def update_document_status(
    session: Session,
    document_id: uuid.UUID,
    new_status: DocumentStatus,
    *,
    error_message: str | None = None,
    page_count: int | None = None,
) -> Document:
    """Move a document to ``new_status`` following the lifecycle state machine.

    The row is locked (``SELECT ... FOR UPDATE``) so concurrent workers cannot
    race each other into an inconsistent state. ``failed`` requires an
    ``error_message``; any other status clears a previous error (the full error
    trail remains in ``processing_history``).

    Raises:
        NotFoundError: the document does not exist.
        InvalidStatusTransitionError: the transition is not allowed.
        InvalidArgumentError: ``failed`` without an error message, or negative page_count.
    """
    stmt = select(Document).where(Document.id == document_id).with_for_update()
    document = session.scalars(stmt).one_or_none()
    if document is None:
        raise NotFoundError("Document", document_id)

    current = DocumentStatus(document.status)
    if new_status not in ALLOWED_STATUS_TRANSITIONS[current]:
        raise InvalidStatusTransitionError(current.value, new_status.value)

    if new_status is DocumentStatus.FAILED:
        if not (error_message and error_message.strip()):
            raise InvalidArgumentError("status 'failed' requires a non-empty error_message")
        document.error_message = error_message
    else:
        if error_message is not None:
            raise InvalidArgumentError("error_message is only allowed with status 'failed'")
        document.error_message = None

    if page_count is not None:
        if page_count < 0:
            raise InvalidArgumentError("page_count must be >= 0")
        document.page_count = page_count

    document.status = new_status
    session.flush()
    logger.info(
        "document_status_changed",
        document_id=str(document_id),
        from_status=current.value,
        to_status=new_status.value,
    )
    return document


def set_page_count(session: Session, document_id: uuid.UUID, page_count: int) -> None:
    """Record the page/sheet/frame count without changing status."""
    if page_count < 0:
        raise InvalidArgumentError("page_count must be >= 0")
    document = get_document_or_raise(session, document_id)
    document.page_count = page_count
    session.flush()


def delete_document(session: Session, document_id: uuid.UUID) -> bool:
    """Delete a document and (via ON DELETE CASCADE) all its child rows. Returns True if deleted."""
    result = session.execute(delete(Document).where(Document.id == document_id))
    deleted = bool(result.rowcount)  # type: ignore[attr-defined]
    if deleted:
        logger.info("document_deleted", document_id=str(document_id))
    return deleted
