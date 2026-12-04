"""Uniform error envelope ``{code, message, details, request_id}`` and OpenAPI helpers."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.logging import get_logger

logger = get_logger(__name__)

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


class ErrorResponse(BaseModel):
    """Consistent JSON error payload returned by every API endpoint and middleware."""

    code: str = Field(description="Machine-readable error identifier")
    message: str = Field(description="Human-readable explanation")
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured error context (e.g. validation field errors or limits)",
    )
    request_id: str = Field(description="Correlation ID matching the X-Request-ID header")

    model_config = {
        "json_schema_extra": {
            "example": {
                "code": "not_found",
                "message": "document not found",
                "details": {},
                "request_id": "9f8c2a1b4d7e6032",
            }
        }
    }


class APIError(Exception):
    """Domain/HTTP error rendered as ``{code, message, details, request_id}``."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


def sanitize_request_id(raw: str | None) -> str:
    """Validate an incoming ``X-Request-ID`` or mint a short fresh hex ID."""
    if raw:
        candidate = raw.strip()
        if _SAFE_REQUEST_ID_RE.match(candidate):
            return candidate
    return uuid.uuid4().hex[:16]


def get_request_id(request: Request) -> str:
    """Return the active request ID attached by ``AccessLogMiddleware`` (or generate one)."""
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    fresh = sanitize_request_id(request.headers.get("x-request-id"))
    request.state.request_id = fresh
    return fresh


def build_error_body(
    *,
    code: str,
    message: str,
    request_id: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize the canonical error envelope dict."""
    return {
        "code": code,
        "message": message,
        "details": details or {},
        "request_id": request_id,
    }


def _http_status_code_name(status_code: int) -> str:
    mapping = {
        400: "bad_request",
        401: "not_authenticated",
        403: "forbidden",
        404: "not_found",
        409: "conflict",
        413: "file_too_large",
        415: "unsupported_file_type",
        422: "validation_error",
        429: "rate_limited",
        503: "service_unavailable",
    }
    return mapping.get(status_code, f"http_{status_code}")


def error_responses(*codes: int) -> dict[int | str, dict[str, Any]]:
    """Build reusable OpenAPI ``responses`` metadata referencing ``ErrorResponse``."""
    descriptions = {
        400: "Bad request (empty file, invalid state, or malformed input)",
        401: "Authentication required or invalid credentials / API key",
        404: "Requested resource was not found",
        409: "State conflict (document is not in an editable/reprocessable state)",
        413: "Upload exceeds configured MAX_UPLOAD_SIZE_MB",
        415: "Unsupported media type (detected by magic bytes)",
        422: "Request or extraction validation error",
        429: "Rate limit exceeded (check Retry-After header)",
        503: "Dependent service (database, Redis, or queue) unavailable",
    }
    return {
        c: {"model": ErrorResponse, "description": descriptions.get(c, "Error response")}
        for c in codes
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Install uniform JSON error handlers across every FastAPI/Starlette exception type."""

    @app.exception_handler(APIError)
    async def handle_api_error(request: Request, exc: APIError) -> JSONResponse:
        request_id = get_request_id(request)
        headers = {"X-Request-ID": request_id, **exc.headers}
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_body(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                request_id=request_id,
            ),
            headers=headers,
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        request_id = get_request_id(request)
        detail = exc.detail
        if isinstance(detail, dict):
            code = str(detail.get("code") or _http_status_code_name(exc.status_code))
            message = str(detail.get("message") or f"HTTP {exc.status_code}")
            raw_details = detail.get("details")
            details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
        else:
            code = _http_status_code_name(exc.status_code)
            message = str(detail) if detail else f"HTTP {exc.status_code}"
            details = {}
        headers = {"X-Request-ID": request_id, **(exc.headers or {})}
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_body(
                code=code,
                message=message,
                details=details,
                request_id=request_id,
            ),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = get_request_id(request)
        sanitized_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "message": str(err.get("msg", "invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=build_error_body(
                code="validation_error",
                message="request validation failed",
                details={"errors": sanitized_errors},
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = get_request_id(request)
        logger.error(
            "unhandled_api_error",
            request_id=request_id,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_body(
                code="internal_error",
                message="an unexpected server error occurred",
                details={"error_type": type(exc).__name__},
                request_id=request_id,
            ),
            headers={"X-Request-ID": request_id},
        )
