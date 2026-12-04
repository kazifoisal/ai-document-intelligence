"""ORM model for ``document_pages`` (one row per PDF page / image / spreadsheet sheet)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.db.base import Base
from app.db.types import CreatedAt, UUIDPrimaryKey, enum_column
from app.domain.enums import ExtractionMethod, sql_in_list

if TYPE_CHECKING:
    from app.db.models.document import Document

_FTS = get_settings().search_fts_config


class DocumentPage(Base):
    """Extracted text of a single page, with how it was obtained.

    ``ocr_confidence`` is only meaningful for OCR pages; a CHECK constraint keeps it
    NULL for digital/spreadsheet pages so no confidence value is ever invented.
    """

    __tablename__ = "document_pages"

    id: Mapped[UUIDPrimaryKey]
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    extracted_text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    extraction_method: Mapped[ExtractionMethod] = mapped_column(
        enum_column(ExtractionMethod, length=16), nullable=False
    )
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    text_search: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(f"to_tsvector('{_FTS}'::regconfig, extracted_text)", persisted=True),
    )
    created_at: Mapped[CreatedAt]

    document: Mapped[Document] = relationship(back_populates="pages")

    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_document_pages_document_page"),
        CheckConstraint("page_number >= 1", name="page_number_positive"),
        CheckConstraint(
            f"extraction_method IN ({sql_in_list(ExtractionMethod)})", name="method_valid"
        ),
        CheckConstraint(
            "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)",
            name="ocr_confidence_range",
        ),
        CheckConstraint(
            "extraction_method = 'ocr' OR ocr_confidence IS NULL",
            name="ocr_confidence_only_for_ocr",
        ),
        Index("ix_document_pages_text_search", "text_search", postgresql_using="gin"),
    )
