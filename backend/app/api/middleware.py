"""ASGI middleware: request body size cap, X-Request-ID correlation, and access logging."""

from __future__ import annotations

import json
import time
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import build_error_body, sanitize_request_id
from app.core.logging import get_logger

logger = get_logger("app.access")


class _BodyTooLarge(Exception):
    pass


def _scope_request_id(scope: Scope) -> str:
    state: dict[str, Any] = scope.setdefault("state", {})
    existing = state.get("request_id")
    if isinstance(existing, str) and existing:
        return existing
    raw_headers = dict(scope.get("headers") or [])
    header_val = raw_headers.get(b"x-request-id")
    decoded = header_val.decode("latin-1") if header_val is not None else None
    request_id = sanitize_request_id(decoded)
    state["request_id"] = request_id
    return request_id


async def _reject(send: Send, limit: int, request_id: str) -> None:
    body = json.dumps(
        build_error_body(
            code="file_too_large",
            message=f"request body exceeds {limit} bytes",
            details={"max_bytes": limit},
            request_id=request_id,
        )
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-request-id", request_id.encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class MaxBodySizeMiddleware:
    """Reject request bodies larger than ``max_bytes`` *before* they are spooled to disk.

    Checks ``Content-Length`` up front and also counts streamed bytes (chunked uploads).
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _scope_request_id(scope)
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await _reject(send, self.max_bytes, request_id)
            return

        received = 0
        started = False

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await _reject(send, self.max_bytes, request_id)


class AccessLogMiddleware:
    """Bind ``X-Request-ID`` to contextvars/response headers and log every request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _scope_request_id(scope)
        started = time.perf_counter()
        status_code = 500
        structlog.contextvars.bind_contextvars(request_id=request_id)

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers") or [])
                if not any(k.lower() == b"x-request-id" for k, _ in raw_headers):
                    raw_headers.append((b"x-request-id", request_id.encode()))
                message["headers"] = raw_headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            logger.info(
                "http_request",
                request_id=request_id,
                method=scope.get("method"),
                path=scope.get("path"),
                status=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            structlog.contextvars.unbind_contextvars("request_id")


_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


class SecurityHeadersMiddleware:
    """Attach defensive security headers to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in raw_headers}
                for key, value in _SECURITY_HEADERS:
                    if key not in existing:
                        raw_headers.append((key, value))
                message["headers"] = raw_headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


_API_PREFIX = "/api"
_API_STRIP_EXACT = frozenset(
    {
        "/api/health",
        "/api/health/live",
        "/api/docs",
        "/api/redoc",
        "/api/openapi.json",
    }
)


class StripApiPrefixMiddleware:
    """Normalize ``/api/api/v1/...`` or ``/api/health`` when a proxy forwards ``/api`` verbatim."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = str(scope.get("path") or "")
            if path.startswith("/api/api/v1") or path in _API_STRIP_EXACT:
                updated = dict(scope)
                updated["path"] = path[len(_API_PREFIX) :] or "/"
                raw_path = scope.get("raw_path")
                if isinstance(raw_path, bytes) and raw_path.startswith(b"/api/"):
                    updated["raw_path"] = raw_path[len(_API_PREFIX) :]
                scope = updated
        await self.app(scope, receive, send)
