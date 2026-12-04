"""Add composite status+created_at index on documents and total index on extractions.

Revision ID: 0003_security_perf_indexes
Revises: 0002_users_and_chunk_pages
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_security_perf_indexes"
down_revision: str | None = "0002_users_and_chunk_pages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create composite and numeric filter indexes."""
    op.create_index(
        "ix_documents_status_created_at", "documents", ["status", "created_at"]
    )
    op.create_index("ix_extractions_total", "extractions", ["total"])


def downgrade() -> None:
    """Drop added indexes."""
    op.drop_index("ix_extractions_total", table_name="extractions")
    op.drop_index("ix_documents_status_created_at", table_name="documents")
