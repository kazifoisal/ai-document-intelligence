"""Add user signup profile fields (email, full_name, role) and document owner_id.

Revision ID: 0005_user_signup_ownership
Revises: 0004_document_files
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005_user_signup_ownership"
down_revision = "0004_document_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("full_name", sa.String(length=120), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "role",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'user'"),
        ),
    )
    op.create_check_constraint(
        "ck_users_role_valid",
        "users",
        "role IN ('admin', 'user')",
    )
    op.create_check_constraint(
        "ck_users_email_format",
        "users",
        "email IS NULL OR position('@' in email) > 1",
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email)) WHERE email IS NOT NULL"
    )
    op.execute("UPDATE users SET role = 'admin' WHERE lower(username) = 'admin'")

    op.add_column(
        "documents",
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"])
    op.execute(
        """
        UPDATE documents
        SET owner_id = (
            SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC LIMIT 1
        )
        WHERE owner_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_documents_owner_id", table_name="documents")
    op.drop_column("documents", "owner_id")
    op.execute("DROP INDEX IF EXISTS uq_users_email_lower")
    op.drop_constraint("ck_users_email_format", "users", type_="check")
    op.drop_constraint("ck_users_role_valid", "users", type_="check")
    op.drop_column("users", "role")
    op.drop_column("users", "full_name")
    op.drop_column("users", "email")
