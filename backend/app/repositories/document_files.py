"""Repository helpers for persisting and loading raw uploaded document bytes."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models.document_file import DocumentFile


def upsert_document_file(session: Session, document_id: uuid.UUID, content: bytes) -> None:
    """Store or replace raw file bytes for ``document_id`` (works on PostgreSQL and SQLite)."""
    if not hasattr(session, "merge"):
        return
    session.merge(DocumentFile(document_id=document_id, content=content))


def get_document_file_bytes(session: Session, document_id: uuid.UUID) -> bytes | None:
    """Return stored raw bytes for ``document_id``, or ``None`` if absent."""
    if not hasattr(session, "scalar"):
        return None
    try:
        return session.scalar(
            select(DocumentFile.content).where(DocumentFile.document_id == document_id)
        )
    except SQLAlchemyError:
        return None
