"""ORM model for the ``documents`` table (one row per uploaded file)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import CreatedAt, UUIDPrimaryKey, enum_column
from app.domain.enums import DocumentStatus, sql_in_list

if TYPE_CHECKING:
    from app.db.models.embedding import Embedding
    from app.db.models.extraction import Extraction
    from app.db.models.page import DocumentPage
    from app.db.models.processing_history import ProcessingHistory
    from app.db.models.validation_issue import ValidationIssue


class Document(Base):
    """An uploaded file and its lifecycle state.

    Child collections use ``lazy="raise"`` so a 1,000-page document can never be
    loaded into memory by accident; repositories query children explicitly and
    in bounded batches. Deletes cascade at the database level (``passive_deletes``).
    """

    __tablename__ = "documents"

    id: Mapped[UUIDPrimaryKey]
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(String(127), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        enum_column(DocumentStatus),
        nullable=False,
        default=DocumentStatus.QUEUED,
        server_default=DocumentStatus.QUEUED.value,
    )
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    pages: Mapped[list[DocumentPage]] = relationship(
        back_populates="document", lazy="raise", passive_deletes=True
    )
    extractions: Mapped[list[Extraction]] = relationship(
        back_populates="document", lazy="raise", passive_deletes=True
    )
    validation_issues: Mapped[list[ValidationIssue]] = relationship(
        back_populates="document", lazy="raise", passive_deletes=True
    )
    history: Mapped[list[ProcessingHistory]] = relationship(
        back_populates="document", lazy="raise", passive_deletes=True
    )
    embeddings: Mapped[list[Embedding]] = relationship(
        back_populates="document", lazy="raise", passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint(f"status IN ({sql_in_list(DocumentStatus)})", name="status_valid"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="page_count_non_negative"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        CheckConstraint(
            "status <> 'failed' OR error_message IS NOT NULL", name="failed_requires_error"
        ),
        Index("ix_documents_sha256", "sha256"),
        Index("ix_documents_owner_id", "owner_id"),
        Index("ix_documents_status", "status"),
        Index("ix_documents_created_at", "created_at"),
        Index("ix_documents_status_created_at", "status", "created_at"),
    )

    def __repr__(self) -> str:
        return f"Document(id={self.id!s}, status={self.status!s})"
