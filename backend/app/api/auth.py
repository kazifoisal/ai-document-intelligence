"""Authentication endpoints: OAuth2 password flow issuing JWT access tokens."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbDep, SettingsDep, client_ip, enforce_rate_limit, error
from app.api.errors import error_responses
from app.api.schemas import TokenResponse, UserResponse
from app.core.logging import get_logger
from app.repositories import users as user_repo
from app.security.passwords import DUMMY_HASH, verify_password
from app.security.tokens import create_access_token

router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)


@router.post(
    "/token",
    response_model=TokenResponse,
    responses=error_responses(401, 429, 503),
    summary="Exchange credentials for a JWT bearer token",
    description=(
        "Authenticate with OAuth2 password form fields (``username`` and ``password``) "
        "to obtain an HS256/384/512 JWT access token, or pass ``X-API-Key`` on endpoints."
    ),
)
def login(
    request: Request,
    response: Response,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DbDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Exchange username/password (form fields) for a bearer token."""
    limit = settings.rate_limit_login_per_minute
    enforce_rate_limit(request, response, "login-ip", client_ip(request), limit)
    enforce_rate_limit(request, response, "login-user", form.username.lower(), limit)

    user = user_repo.get_user_by_username(db, form.username)
    valid = verify_password(form.password, user.password_hash if user else DUMMY_HASH)
    if user is None or not valid or not user.is_active:
        logger.warning("login_failed", ip=client_ip(request))
        raise error(
            status.HTTP_401_UNAUTHORIZED,
            "invalid_credentials",
            "incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id, user.username, settings)
    logger.info("login_succeeded", user_id=str(user.id))
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get(
    "/me",
    response_model=UserResponse,
    responses=error_responses(401, 429, 503),
    summary="Return active caller profile",
    description="Identify the caller authenticated via Bearer JWT or X-API-Key.",
)
def me(user: CurrentUser) -> UserResponse:
    """Return the authenticated user/principal."""
    return UserResponse.model_validate(user)
