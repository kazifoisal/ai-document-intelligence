"""ORM model for ``validation_issues`` (rule violations found in an extraction)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import CreatedAt, UUIDPrimaryKey, enum_column
from app.domain.enums import IssueSeverity, sql_in_list

if TYPE_CHECKING:
    from app.db.models.document import Document
    from app.db.models.extraction import Extraction


class ValidationIssue(Base):
    """A single validation finding.

    ``extraction_id`` (nullable) pins the issue to the extraction version it was
    raised against, so issues from an outdated version are distinguishable from
    issues on the current one.
    """

    __tablename__ = "validation_issues"

    id: Mapped[UUIDPrimaryKey]
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    extraction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("extractions.id", ondelete="CASCADE"), nullable=True
    )
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[IssueSeverity] = mapped_column(
        enum_column(IssueSeverity, length=16), nullable=False
    )
    field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    resolved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[CreatedAt]

    document: Mapped[Document] = relationship(back_populates="validation_issues")
    extraction: Mapped[Extraction | None] = relationship(back_populates="validation_issues")

    __table_args__ = (
        CheckConstraint(f"severity IN ({sql_in_list(IssueSeverity)})", name="severity_valid"),
        Index("ix_validation_issues_document_resolved", "document_id", "resolved"),
        Index("ix_validation_issues_rule_code", "rule_code"),
        Index("ix_validation_issues_extraction_id", "extraction_id"),
    )
