"""ORM model for ``embeddings`` (text chunks + pgvector embeddings for search)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.db.base import Base
from app.db.types import CreatedAt, UUIDPrimaryKey

if TYPE_CHECKING:
    from app.db.models.document import Document

_settings = get_settings()


class Embedding(Base):
    """A text chunk of a document and its embedding vector.

    Vector dimension, FTS language and HNSW parameters come from Settings and are
    baked into the schema by the migration. Cosine distance is used because
    sentence-transformers embeddings are compared by angle.
    """

    __tablename__ = "embeddings"

    id: Mapped[UUIDPrimaryKey]
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(
        Vector(_settings.embedding_dimension), nullable=False
    )
    embedding_model: Mapped[str] = mapped_column(String(255), nullable=False)
    text_search: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            f"to_tsvector('{_settings.search_fts_config}'::regconfig, chunk_text)", persisted=True
        ),
    )
    created_at: Mapped[CreatedAt]

    document: Mapped[Document] = relationship(back_populates="embeddings")

    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_embeddings_document_chunk"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        CheckConstraint("page_number IS NULL OR page_number >= 1", name="page_number_positive"),
        Index(
            "ix_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={
                "m": _settings.pgvector_hnsw_m,
                "ef_construction": _settings.pgvector_hnsw_ef_construction,
            },
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_embeddings_text_search", "text_search", postgresql_using="gin"),
    )
