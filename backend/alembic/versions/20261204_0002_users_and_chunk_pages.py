"""Add users (JWT auth) and embeddings.page_number (search hits cite their page).

Revision ID: 0002_users_and_chunk_pages
Revises: 0001_initial_schema
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_users_and_chunk_pages"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create users; add nullable page_number to embeddings."""
    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
        sa.CheckConstraint(
            "username ~ '^[A-Za-z0-9_.@-]{3,64}$'", name=op.f("ck_users_username_format")
        ),
    )
    op.add_column("embeddings", sa.Column("page_number", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_embeddings_page_number_positive"),
        "embeddings",
        "page_number IS NULL OR page_number >= 1",
    )


def downgrade() -> None:
    """Reverse upgrade."""
    op.drop_constraint(op.f("ck_embeddings_page_number_positive"), "embeddings", type_="check")
    op.drop_column("embeddings", "page_number")
    op.drop_table("users")
