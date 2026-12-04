"""Repository functions for ``extractions`` (append-only, versioned, secret-redacted)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.redaction import SecretRedactor
from app.db.models import Document, Extraction
from app.repositories.errors import InvalidArgumentError, NotFoundError
from app.repositories.inputs import ExtractionCreate
from app.validation.base import (
    CrossDocCandidate,
    DuplicateCandidate,
    NearDuplicateCandidate,
)

logger = get_logger(__name__)


def _latest_extractions_subquery() -> Any:
    ranked = select(
        Extraction,
        func.row_number()
        .over(partition_by=Extraction.document_id, order_by=Extraction.version.desc())
        .label("rn"),
    ).subquery("ranked")
    return select(ranked).where(ranked.c.rn == 1).subquery("latest")


def create_extraction(
    session: Session,
    document_id: uuid.UUID,
    data: ExtractionCreate,
    redactor: SecretRedactor,
) -> Extraction:
    """Append a new extraction version for ``document_id``.

    - The parent document row is locked so concurrent writers get sequential versions
      (the ``(document_id, version)`` unique constraint is the final safety net).
    - ``raw_llm_prompt`` and ``raw_llm_output`` are passed through ``redactor`` before
      they are stored, so no API key or credential is ever persisted.
    - Line items are stored with decimal *strings* (``model_dump(mode="json")``).

    Raises:
        NotFoundError: the document does not exist.
    """
    locked = session.scalars(
        select(Document.id).where(Document.id == document_id).with_for_update()
    ).one_or_none()
    if locked is None:
        raise NotFoundError("Document", document_id)

    next_version = int(
        session.scalar(
            select(func.coalesce(func.max(Extraction.version), 0) + 1).where(
                Extraction.document_id == document_id
            )
        )
        or 1
    )

    extraction = Extraction(
        document_id=document_id,
        version=next_version,
        invoice_number=data.invoice_number,
        invoice_date=data.invoice_date,
        supplier_name=data.supplier_name,
        customer_name=data.customer_name,
        subtotal=data.subtotal,
        tax=data.tax,
        total=data.total,
        currency=data.currency,
        line_items=[item.model_dump(mode="json") for item in data.line_items],
        field_confidences={k: v.model_dump(mode="json") for k, v in data.field_confidences.items()},
        raw_llm_prompt=redactor.redact(data.raw_llm_prompt),
        raw_llm_output=redactor.redact(data.raw_llm_output),
        is_manual_correction=data.is_manual_correction,
        corrected_by=data.corrected_by,
    )
    session.add(extraction)
    session.flush()
    logger.info(
        "extraction_created",
        document_id=str(document_id),
        extraction_id=str(extraction.id),
        version=next_version,
        is_manual_correction=data.is_manual_correction,
    )
    return extraction


def get_latest_extraction(session: Session, document_id: uuid.UUID) -> Extraction | None:
    """Return the highest-version extraction for a document, or ``None``."""
    stmt = (
        select(Extraction)
        .where(Extraction.document_id == document_id)
        .order_by(Extraction.version.desc())
        .limit(1)
    )
    return session.scalars(stmt).first()


def get_extraction_version(
    session: Session, document_id: uuid.UUID, version: int
) -> Extraction | None:
    """Return a specific extraction version of a document, or ``None``."""
    stmt = select(Extraction).where(
        Extraction.document_id == document_id, Extraction.version == version
    )
    return session.scalars(stmt).one_or_none()


def list_extractions(session: Session, document_id: uuid.UUID) -> Sequence[Extraction]:
    """Return all extraction versions of a document, oldest first."""
    stmt = (
        select(Extraction).where(Extraction.document_id == document_id).order_by(Extraction.version)
    )
    return session.scalars(stmt).all()


def find_duplicate_invoices(
    session: Session,
    *,
    invoice_number: str,
    supplier_name: str | None,
    exclude_document_id: uuid.UUID | None = None,
) -> Sequence[DuplicateCandidate]:
    """Find other documents whose *latest* extraction has the same invoice identity.

    Matching: exact ``invoice_number`` (uses ``ix_extractions_invoice_number``) and,
    when ``supplier_name`` is given, case/whitespace-insensitive supplier equality.
    Only each document's latest version is considered, so a corrected value
    supersedes the earlier one.
    """
    if not invoice_number.strip():
        raise InvalidArgumentError("invoice_number must not be blank")

    latest = _latest_extractions_subquery()
    stmt = select(
        latest.c.document_id,
        latest.c.id,
        latest.c.version,
        latest.c.invoice_number,
        latest.c.supplier_name,
        latest.c.invoice_date,
        latest.c.total,
    ).where(latest.c.invoice_number == invoice_number.strip())
    if supplier_name is not None:
        stmt = stmt.where(
            func.lower(func.trim(latest.c.supplier_name)) == supplier_name.strip().lower()
        )
    if exclude_document_id is not None:
        stmt = stmt.where(latest.c.document_id != exclude_document_id)

    return [
        DuplicateCandidate(
            document_id=row.document_id,
            extraction_id=row.id,
            version=row.version,
            invoice_number=row.invoice_number,
            supplier_name=row.supplier_name,
            invoice_date=row.invoice_date,
            total=row.total,
        )
        for row in session.execute(stmt.order_by(latest.c.document_id))
    ]


def find_near_duplicate_invoices(
    session: Session,
    *,
    supplier_name: str,
    invoice_date: date,
    total: Decimal,
    currency: str | None,
    tolerance: Decimal,
    exclude_document_id: uuid.UUID | None = None,
) -> Sequence[NearDuplicateCandidate]:
    """Find other documents matching supplier + date + total within tolerance."""
    if not supplier_name.strip():
        return []

    latest = _latest_extractions_subquery()
    stmt = (
        select(
            latest.c.document_id,
            latest.c.id,
            latest.c.version,
            latest.c.invoice_number,
            latest.c.supplier_name,
            latest.c.invoice_date,
            latest.c.total,
            latest.c.currency,
        )
        .where(func.lower(func.trim(latest.c.supplier_name)) == supplier_name.strip().lower())
        .where(latest.c.invoice_date == invoice_date)
        .where(latest.c.total.is_not(None))
        .where(func.abs(latest.c.total - total) <= tolerance)
    )
    if currency is not None:
        stmt = stmt.where(
            or_(latest.c.currency.is_(None), latest.c.currency == currency)
        )
    if exclude_document_id is not None:
        stmt = stmt.where(latest.c.document_id != exclude_document_id)

    return [
        NearDuplicateCandidate(
            document_id=row.document_id,
            extraction_id=row.id,
            version=row.version,
            invoice_number=row.invoice_number,
            supplier_name=row.supplier_name,
            invoice_date=row.invoice_date,
            total=row.total,
            currency=row.currency,
        )
        for row in session.execute(stmt.order_by(latest.c.document_id))
    ]


def find_extractions_by_invoice_number(
    session: Session,
    *,
    invoice_number: str,
    exclude_document_id: uuid.UUID | None = None,
) -> Sequence[CrossDocCandidate]:
    """Find other documents' latest extractions sharing ``invoice_number`` for reconciliation."""
    if not invoice_number.strip():
        return []

    latest = _latest_extractions_subquery()
    stmt = (
        select(
            latest.c.document_id,
            latest.c.id,
            latest.c.version,
            Document.original_filename,
            Document.mime_type,
            latest.c.invoice_number,
            latest.c.supplier_name,
            latest.c.invoice_date,
            latest.c.subtotal,
            latest.c.tax,
            latest.c.total,
            latest.c.currency,
        )
        .join(Document, Document.id == latest.c.document_id)
        .where(func.lower(func.trim(latest.c.invoice_number)) == invoice_number.strip().lower())
    )
    if exclude_document_id is not None:
        stmt = stmt.where(latest.c.document_id != exclude_document_id)

    return [
        CrossDocCandidate(
            document_id=row.document_id,
            extraction_id=row.id,
            version=row.version,
            original_filename=row.original_filename,
            mime_type=row.mime_type,
            invoice_number=row.invoice_number,
            supplier_name=row.supplier_name,
            invoice_date=row.invoice_date,
            subtotal=row.subtotal,
            tax=row.tax,
            total=row.total,
            currency=row.currency,
        )
        for row in session.execute(stmt.order_by(latest.c.document_id))
    ]
