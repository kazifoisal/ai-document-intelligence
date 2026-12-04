"""ORM model for persisted raw document bytes (fallback when local disk is ephemeral)."""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, LargeBinary
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import CreatedAt


class DocumentFile(Base):
    """Raw uploaded bytes stored separately from ``documents`` so list queries stay lightweight."""

    __tablename__ = "document_files"

    document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[CreatedAt]

    def __repr__(self) -> str:
        return f"DocumentFile(document_id={self.document_id!s}, bytes={len(self.content)})"
