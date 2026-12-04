"""JWT access tokens (HS256/384/512) with issuer, audience, expiry and subject checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import Settings


class InvalidTokenError(Exception):
    """The token is missing, malformed, expired, or fails a claim check."""


@dataclass(frozen=True, slots=True)
class TokenClaims:
    """Verified claims of an access token."""

    user_id: uuid.UUID
    username: str
    expires_at: datetime


def create_access_token(
    user_id: uuid.UUID, username: str, settings: Settings, now: datetime | None = None
) -> tuple[str, int]:
    """Return ``(token, expires_in_seconds)``."""
    issued = now or datetime.now(UTC)
    lifetime = timedelta(minutes=settings.jwt_access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "username": username,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(issued.timestamp()),
        "nbf": int(issued.timestamp()),
        "exp": int((issued + lifetime).timestamp()),
        "jti": uuid.uuid4().hex,
        "type": "access",
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str, settings: Settings) -> TokenClaims:
    """Verify signature, algorithm, issuer, audience, expiry and required claims."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],  # pinned: no "none"/alg confusion
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError(type(exc).__name__) from exc
    if payload.get("type") != "access":
        raise InvalidTokenError("wrong token type")
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise InvalidTokenError("invalid subject") from exc
    return TokenClaims(
        user_id=user_id,
        username=str(payload.get("username", "")),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
    )
