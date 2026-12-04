"""Initial schema: documents, pages, extractions, validation, history, embeddings.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-04

Schema-level values (embedding dimension, FTS language config, HNSW build
parameters) are read from Settings *at migration time* and baked into the
schema. Changing them later requires a new migration.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(18, 4)


def _uuid_pk() -> sa.Column[object]:
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        server_default=sa.text("gen_random_uuid()"),
        nullable=False,
    )


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _document_fk() -> sa.Column[object]:
    return sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False)


def upgrade() -> None:
    """Create all tables, constraints, indexes and the updated_at trigger."""
    settings = get_settings()
    fts = settings.search_fts_config
    if not fts.replace("_", "").isalpha():  # defensive: value is interpolated into DDL
        raise ValueError(f"Invalid SEARCH_FTS_CONFIG: {fts!r}")

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ------------------------------------------------------------------ documents
    op.create_table(
        "documents",
        _uuid_pk(),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(127), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), server_default="queued", nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        _created_at(),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.UniqueConstraint("stored_path", name=op.f("uq_documents_stored_path")),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'failed', 'needs_review')",
            name=op.f("ck_documents_status_valid"),
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_documents_size_non_negative")),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 0",
            name=op.f("ck_documents_page_count_non_negative"),
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_documents_sha256_hex")),
        sa.CheckConstraint(
            "status <> 'failed' OR error_message IS NOT NULL",
            name=op.f("ck_documents_failed_requires_error"),
        ),
    )
    op.create_index("ix_documents_sha256", "documents", ["sha256"])
    op.create_index("ix_documents_status", "documents", ["status"])
    op.create_index("ix_documents_created_at", "documents", ["created_at"])

    # Keep updated_at correct even for manual edits made via psql / Adminer.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION docintel_set_updated_at() RETURNS trigger AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_documents_set_updated_at
        BEFORE UPDATE ON documents
        FOR EACH ROW EXECUTE FUNCTION docintel_set_updated_at()
        """
    )

    # ------------------------------------------------------------- document_pages
    op.create_table(
        "document_pages",
        _uuid_pk(),
        _document_fk(),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("extracted_text", sa.Text(), server_default="", nullable=False),
        sa.Column("extraction_method", sa.String(16), nullable=False),
        sa.Column("ocr_confidence", sa.Float(), nullable=True),
        sa.Column(
            "text_search",
            postgresql.TSVECTOR(),
            sa.Computed(f"to_tsvector('{fts}'::regconfig, extracted_text)", persisted=True),
            nullable=False,
        ),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_pages")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_pages_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id", "page_number", name=op.f("uq_document_pages_document_page")
        ),
        sa.CheckConstraint("page_number >= 1", name=op.f("ck_document_pages_page_number_positive")),
        sa.CheckConstraint(
            "extraction_method IN ('digital', 'ocr', 'spreadsheet')",
            name=op.f("ck_document_pages_method_valid"),
        ),
        sa.CheckConstraint(
            "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)",
            name=op.f("ck_document_pages_ocr_confidence_range"),
        ),
        sa.CheckConstraint(
            "extraction_method = 'ocr' OR ocr_confidence IS NULL",
            name=op.f("ck_document_pages_ocr_confidence_only_for_ocr"),
        ),
    )
    op.create_index(
        "ix_document_pages_text_search",
        "document_pages",
        ["text_search"],
        postgresql_using="gin",
    )

    # ---------------------------------------------------------------- extractions
    op.create_table(
        "extractions",
        _uuid_pk(),
        _document_fk(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("invoice_number", sa.String(128), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("supplier_name", sa.String(255), nullable=True),
        sa.Column("customer_name", sa.String(255), nullable=True),
        sa.Column("subtotal", MONEY, nullable=True),
        sa.Column("tax", MONEY, nullable=True),
        sa.Column("total", MONEY, nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column(
            "line_items",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "field_confidences",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("raw_llm_prompt", sa.Text(), nullable=True),
        sa.Column("raw_llm_output", sa.Text(), nullable=True),
        sa.Column(
            "is_manual_correction", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("corrected_by", sa.String(255), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extractions")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_extractions_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("document_id", "version", name=op.f("uq_extractions_document_version")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_extractions_version_positive")),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name=op.f("ck_extractions_currency_iso4217"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(line_items) = 'array'", name=op.f("ck_extractions_line_items_is_array")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(field_confidences) = 'object'",
            name=op.f("ck_extractions_field_confidences_is_object"),
        ),
        sa.CheckConstraint(
            "NOT is_manual_correction OR corrected_by IS NOT NULL",
            name=op.f("ck_extractions_manual_correction_requires_author"),
        ),
    )
    op.create_index("ix_extractions_invoice_number", "extractions", ["invoice_number"])
    op.create_index("ix_extractions_supplier_name", "extractions", ["supplier_name"])
    op.create_index("ix_extractions_invoice_date", "extractions", ["invoice_date"])

    # ---------------------------------------------------------- validation_issues
    op.create_table(
        "validation_issues",
        _uuid_pk(),
        _document_fk(),
        sa.Column("extraction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rule_code", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("field", sa.String(128), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("resolved", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_issues")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_validation_issues_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["extractions.id"],
            name=op.f("fk_validation_issues_extraction_id_extractions"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "severity IN ('error', 'warning', 'info')",
            name=op.f("ck_validation_issues_severity_valid"),
        ),
    )
    op.create_index(
        "ix_validation_issues_document_resolved", "validation_issues", ["document_id", "resolved"]
    )
    op.create_index("ix_validation_issues_rule_code", "validation_issues", ["rule_code"])
    op.create_index("ix_validation_issues_extraction_id", "validation_issues", ["extraction_id"])

    # --------------------------------------------------------- processing_history
    op.create_table(
        "processing_history",
        _uuid_pk(),
        _document_fk(),
        sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "details", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_history")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_processing_history_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('started', 'succeeded', 'failed', 'retrying', 'skipped')",
            name=op.f("ck_processing_history_status_valid"),
        ),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_processing_history_attempt_positive")),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name=op.f("ck_processing_history_duration_non_negative"),
        ),
        sa.CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name=op.f("ck_processing_history_finished_after_started"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('failed', 'retrying') OR error IS NOT NULL",
            name=op.f("ck_processing_history_failure_requires_error"),
        ),
        sa.CheckConstraint(
            "(status = 'started') = (finished_at IS NULL)",
            name=op.f("ck_processing_history_finished_iff_terminal"),
        ),
    )
    op.create_index(
        "ix_processing_history_document_started",
        "processing_history",
        ["document_id", "started_at"],
    )
    op.create_index("ix_processing_history_stage_status", "processing_history", ["stage", "status"])

    # ----------------------------------------------------------------- embeddings
    op.create_table(
        "embeddings",
        _uuid_pk(),
        _document_fk(),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(settings.embedding_dimension), nullable=False),
        sa.Column("embedding_model", sa.String(255), nullable=False),
        sa.Column(
            "text_search",
            postgresql.TSVECTOR(),
            sa.Computed(f"to_tsvector('{fts}'::regconfig, chunk_text)", persisted=True),
            nullable=False,
        ),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embeddings")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_embeddings_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id", "chunk_index", name=op.f("uq_embeddings_document_chunk")
        ),
        sa.CheckConstraint("chunk_index >= 0", name=op.f("ck_embeddings_chunk_index_non_negative")),
    )
    op.create_index(
        "ix_embeddings_embedding_hnsw",
        "embeddings",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={
            "m": settings.pgvector_hnsw_m,
            "ef_construction": settings.pgvector_hnsw_ef_construction,
        },
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_embeddings_text_search", "embeddings", ["text_search"], postgresql_using="gin"
    )


def downgrade() -> None:
    """Drop everything created in upgrade (the shared ``vector`` extension is kept)."""
    op.drop_table("embeddings")
    op.drop_table("processing_history")
    op.drop_table("validation_issues")
    op.drop_table("extractions")
    op.drop_table("document_pages")
    op.execute("DROP TRIGGER IF EXISTS trg_documents_set_updated_at ON documents")
    op.drop_table("documents")
    op.execute("DROP FUNCTION IF EXISTS docintel_set_updated_at()")
