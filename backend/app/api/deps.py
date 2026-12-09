"""FastAPI dependencies: DB session, dual JWT/API-Key auth, rate limits, services."""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, Request, Response, status
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.redaction import SecretRedactor
from app.processing.embeddings import Embedder
from app.repositories import users as user_repo
from app.security.rate_limit import InMemoryRateLimiter, RateLimiter
from app.security.tokens import InvalidTokenError, decode_access_token

logger = get_logger(__name__)

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/token",
    scheme_name="BearerAuth",
    auto_error=False,
    description="JWT Bearer token obtained from POST /api/v1/auth/token",
)
api_key_scheme = APIKeyHeader(
    name="X-API-Key",
    scheme_name="ApiKeyAuth",
    auto_error=False,
    description="Static API key matching API_KEY in server configuration",
)

_API_KEY_PRINCIPAL_ID = uuid.uuid5(uuid.NAMESPACE_DNS, "docintel-static-api-key")


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    """Authenticated caller identity returned by ``get_current_user``."""

    id: uuid.UUID
    username: str
    email: str | None = None
    full_name: str | None = None
    role: Literal["admin", "user"] = "user"
    is_active: bool = True
    auth_method: Literal["jwt", "api_key"] = "jwt"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def error(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> APIError:
    """Build a uniform ``APIError`` rendered as ``{code, message, details, request_id}``."""
    return APIError(
        status_code=status_code,
        code=code,
        message=message,
        details=details,
        headers=headers,
    )


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_redactor(request: Request) -> SecretRedactor:
    redactor: SecretRedactor = request.app.state.redactor
    return redactor


def get_embedder(request: Request) -> Embedder:
    embedder: Embedder = request.app.state.embedder
    return embedder


def get_db(request: Request) -> Iterator[Session]:
    """One session per request; commit on success, roll back on error."""
    session: Session = request.app.state.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Session, Depends(get_db)]


def _limiter(request: Request) -> RateLimiter | InMemoryRateLimiter:
    limiter: RateLimiter | InMemoryRateLimiter = request.app.state.rate_limiter
    return limiter


def enforce_rate_limit(
    request: Request, response: Response, scope: str, identity: str, limit: int
) -> None:
    """Raise 429 when over the limit; 503 if the limiter backend is unavailable (fail closed)."""
    try:
        result = _limiter(request).hit(scope, identity, limit)
    except RedisError as exc:
        logger.error("rate_limiter_unavailable", scope=scope, error=type(exc).__name__)
        raise error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "rate_limiter_unavailable",
            "rate limiter backend unavailable",
        ) from exc
    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    if not result.allowed:
        raise error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate_limited",
            f"too many {scope} requests; retry in {result.retry_after_seconds}s",
            details={"scope": scope, "retry_after_seconds": result.retry_after_seconds},
            headers={"Retry-After": str(result.retry_after_seconds)},
        )


def client_ip(request: Request) -> str:
    """Peer address (proxy headers are not trusted: port 8000 is reachable directly)."""
    return request.client.host if request.client else "unknown"


def get_current_user(
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    api_key: Annotated[str | None, Depends(api_key_scheme)],
) -> AuthPrincipal:
    """Authenticate via ``X-API-Key`` or Bearer JWT and apply per-caller rate limiting."""
    unauthorized = error(
        status.HTTP_401_UNAUTHORIZED,
        "not_authenticated",
        "missing or invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    principal: AuthPrincipal | None = None

    if api_key:
        if not settings.api_key_configured:
            raise unauthorized
        if not hmac.compare_digest(api_key.strip(), settings.api_key.strip()):
            raise unauthorized
        principal = AuthPrincipal(
            id=_API_KEY_PRINCIPAL_ID,
            username="api_key",
            role="admin",
            is_active=True,
            auth_method="api_key",
        )
    elif token:
        try:
            claims = decode_access_token(token, settings)
        except InvalidTokenError as exc:
            raise unauthorized from exc
        user = user_repo.get_user(db, claims.user_id)
        if user is None or not user.is_active:
            raise unauthorized
        user_role: Literal["admin", "user"] = "admin" if user.role == "admin" else "user"
        principal = AuthPrincipal(
            id=user.id,
            username=user.username,
            email=user.email,
            full_name=user.full_name,
            role=user_role,
            is_active=user.is_active,
            auth_method="jwt",
            created_at=user.created_at,
        )
    else:
        raise unauthorized

    enforce_rate_limit(
        request,
        response,
        "requests",
        str(principal.id),
        settings.rate_limit_requests_per_minute,
    )
    return principal


CurrentUser = Annotated[AuthPrincipal, Depends(get_current_user)]
