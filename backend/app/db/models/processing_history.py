"""ORM model for ``processing_history`` (one row per pipeline stage attempt)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.types import UUIDPrimaryKey, enum_column
from app.domain.enums import StageStatus, sql_in_list

if TYPE_CHECKING:
    from app.db.models.document import Document


class ProcessingHistory(Base):
    """Audit row for a single attempt of a single pipeline stage (Rule 12).

    ``details`` holds a small, content-free result summary (counts, method,
    model name) — never document text.
    """

    __tablename__ = "processing_history"

    id: Mapped[UUIDPrimaryKey]
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[StageStatus] = mapped_column(enum_column(StageStatus, length=16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    document: Mapped[Document] = relationship(back_populates="history")

    __table_args__ = (
        CheckConstraint(f"status IN ({sql_in_list(StageStatus)})", name="status_valid"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_non_negative"),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at", name="finished_after_started"
        ),
        CheckConstraint(
            "status NOT IN ('failed', 'retrying') OR error IS NOT NULL",
            name="failure_requires_error",
        ),
        CheckConstraint(
            "(status = 'started') = (finished_at IS NULL)", name="finished_iff_terminal"
        ),
        Index("ix_processing_history_document_started", "document_id", "started_at"),
        Index("ix_processing_history_stage_status", "stage", "status"),
    )
