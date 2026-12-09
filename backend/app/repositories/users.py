"""Repository functions for ``users``."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import User

logger = get_logger(__name__)


def get_user_by_username(session: Session, username: str) -> User | None:
    """Return the user with ``username`` (exact match) or ``None``."""
    return session.scalars(select(User).where(User.username == username)).one_or_none()


def get_user_by_username_ci(session: Session, username: str) -> User | None:
    """Return the user matching ``username`` case-insensitively or ``None``."""
    normalized = username.strip().lower()
    return session.scalars(select(User).where(func.lower(User.username) == normalized)).first()


def get_user_by_email(session: Session, email: str) -> User | None:
    """Return the user matching ``email`` case-insensitively or ``None``."""
    normalized = email.strip().lower()
    return session.scalars(select(User).where(func.lower(User.email) == normalized)).one_or_none()


def get_user(session: Session, user_id: uuid.UUID) -> User | None:
    """Return the user with ``user_id`` or ``None``."""
    return session.get(User, user_id)


def count_users(session: Session) -> int:
    """Return the total number of users."""
    return int(session.scalar(select(func.count()).select_from(User)) or 0)


def create_user(
    session: Session,
    username: str,
    password_hash: str,
    *,
    email: str | None = None,
    full_name: str | None = None,
    role: str = "user",
) -> User:
    """Insert a user with an already-hashed password (flushed, not committed)."""
    user = User(
        username=username,
        email=email.strip().lower() if email else None,
        full_name=full_name.strip() if full_name and full_name.strip() else None,
        role=role,
        password_hash=password_hash,
        is_active=True,
    )
    session.add(user)
    session.flush()
    logger.info("user_created", user_id=str(user.id), username=username, role=role)
    return user
