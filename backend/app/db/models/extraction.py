"""ORM model for ``extractions`` (versioned structured invoice data per document)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import CreatedAt, MoneyType, UUIDPrimaryKey

if TYPE_CHECKING:
    from app.db.models.document import Document
    from app.db.models.validation_issue import ValidationIssue


class Extraction(Base):
    """One version of the structured data extracted from a document.

    Every re-extraction or manual correction creates a *new* version; nothing is
    overwritten, so the full audit trail (including the redacted LLM prompt and
    raw output) is preserved. Money columns are NUMERIC — never floating point.
    Line-item amounts inside JSONB are stored as decimal *strings* for the same reason.
    """

    __tablename__ = "extractions"

    id: Mapped[UUIDPrimaryKey]
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subtotal: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    tax: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    total: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)

    line_items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    field_confidences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    raw_llm_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_llm_output: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_manual_correction: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    corrected_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[CreatedAt]

    document: Mapped[Document] = relationship(back_populates="extractions")
    validation_issues: Mapped[list[ValidationIssue]] = relationship(
        back_populates="extraction", lazy="raise", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_extractions_document_version"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint("jsonb_typeof(line_items) = 'array'", name="line_items_is_array"),
        CheckConstraint(
            "jsonb_typeof(field_confidences) = 'object'", name="field_confidences_is_object"
        ),
        CheckConstraint(
            "NOT is_manual_correction OR corrected_by IS NOT NULL",
            name="manual_correction_requires_author",
        ),
        Index("ix_extractions_invoice_number", "invoice_number"),
        Index("ix_extractions_supplier_name", "supplier_name"),
        Index("ix_extractions_invoice_date", "invoice_date"),
        Index("ix_extractions_total", "total"),
    )
