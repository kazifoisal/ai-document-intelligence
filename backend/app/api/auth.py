"""Authentication endpoints: OAuth2 password flow issuing JWT access tokens."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbDep, SettingsDep, client_ip, enforce_rate_limit, error
from app.api.errors import error_responses
from app.api.schemas import RegisterRequest, TokenResponse, UserResponse
from app.core.logging import get_logger
from app.repositories import users as user_repo
from app.security.passwords import DUMMY_HASH, hash_password, verify_password
from app.security.tokens import create_access_token

router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(403, 409, 422, 429, 503),
    summary="Create a new user account and return a JWT bearer token",
    description=(
        "Register a new user with username, email, optional full name, and password. "
        "Creates an isolated personal workspace and immediately returns a JWT access token."
    ),
)
def register(
    request: Request,
    response: Response,
    body: RegisterRequest,
    db: DbDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Create a new user account and immediately issue a bearer JWT."""
    if not settings.auth_allow_signup:
        raise error(
            status.HTTP_403_FORBIDDEN,
            "signup_disabled",
            "self-service signup is disabled on this server",
        )
    enforce_rate_limit(
        request,
        response,
        "signup-ip",
        client_ip(request),
        settings.rate_limit_signup_per_minute,
    )
    username = body.username.strip()
    email = body.email.strip().lower()
    if len(body.password) < settings.auth_signup_min_password_length:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "weak_password",
            f"password must be at least {settings.auth_signup_min_password_length} characters",
        )
    if user_repo.get_user_by_username_ci(db, username) is not None:
        raise error(
            status.HTTP_409_CONFLICT,
            "username_taken",
            "an account with that username already exists",
        )
    if user_repo.get_user_by_email(db, email) is not None:
        raise error(
            status.HTTP_409_CONFLICT,
            "email_taken",
            "an account with that email already exists",
        )

    pw_hash = hash_password(body.password, settings.bcrypt_rounds)
    try:
        user = user_repo.create_user(
            db,
            username,
            pw_hash,
            email=email,
            full_name=body.full_name,
            role="user",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise error(
            status.HTTP_409_CONFLICT,
            "account_exists",
            "an account with that username or email already exists",
        ) from exc

    token, expires_in = create_access_token(user.id, user.username, settings)
    logger.info("signup_succeeded", user_id=str(user.id))
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.post(
    "/token",
    response_model=TokenResponse,
    responses=error_responses(401, 429, 503),
    summary="Exchange credentials for a JWT bearer token",
    description=(
        "Authenticate with OAuth2 password form fields (``username`` or email, and ``password``) "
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
    """Exchange username/email + password (form fields) for a bearer token."""
    identifier = form.username.strip()
    limit = settings.rate_limit_login_per_minute
    enforce_rate_limit(request, response, "login-ip", client_ip(request), limit)
    enforce_rate_limit(request, response, "login-user", identifier.lower(), limit)

    user = user_repo.get_user_by_username(db, identifier)
    if user is None and "@" in identifier:
        user = user_repo.get_user_by_email(db, identifier)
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
