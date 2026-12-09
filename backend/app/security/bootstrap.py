"""User bootstrap on startup (dev convenience) — creates the first admin from .env."""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.repositories import users as user_repo
from app.security.passwords import hash_password

logger = get_logger(__name__)


def bootstrap_admin(session_factory: sessionmaker[Session], settings: Settings) -> bool:
    """Create the configured admin if no users exist. Returns True if a user was created."""
    if not settings.auth_bootstrap_admin_enabled:
        return False
    with session_factory() as session, session.begin():
        if user_repo.count_users(session) > 0:
            return False
        password = settings.auth_bootstrap_admin_password
        if len(password) < settings.auth_min_password_length:
            logger.error(
                "admin_bootstrap_refused", reason="password shorter than AUTH_MIN_PASSWORD_LENGTH"
            )
            return False
        if password.startswith("change-me"):
            logger.warning(
                "admin_bootstrap_placeholder_password",
                hint="set AUTH_BOOTSTRAP_ADMIN_PASSWORD in .env (refused when APP_ENV=production)",
            )
        user_repo.create_user(
            session,
            settings.auth_bootstrap_admin_username,
            hash_password(password, settings.bcrypt_rounds),
            role="admin",
        )
    logger.info("admin_bootstrapped", username=settings.auth_bootstrap_admin_username)
    return True
