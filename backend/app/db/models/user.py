"""ORM model for ``users`` (JWT authentication principals)."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import CreatedAt, UUIDPrimaryKey


class User(Base):
    """An API user. Only a bcrypt hash of the password is stored."""

    __tablename__ = "users"

    id: Mapped[UUIDPrimaryKey]
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="user", server_default=text("'user'")
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("username ~ '^[A-Za-z0-9_.@-]{3,64}$'", name="username_format"),
        CheckConstraint("role IN ('admin', 'user')", name="role_valid"),
        CheckConstraint("email IS NULL OR position('@' in email) > 1", name="email_format"),
    )
