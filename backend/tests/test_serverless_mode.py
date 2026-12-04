"""Unit tests for serverless inline execution, in-memory rate limiting, and prefix stripping."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.middleware import StripApiPrefixMiddleware
from app.core.config import Settings
from app.security.rate_limit import InMemoryRateLimiter


def test_in_memory_rate_limiter_enforces_window() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(window_seconds=60, clock=lambda: now[0])

    first = limiter.hit("login", "127.0.0.1", 2)
    second = limiter.hit("login", "127.0.0.1", 2)
    third = limiter.hit("login", "127.0.0.1", 2)

    assert first.allowed is True
    assert first.remaining == 1
    assert second.allowed is True
    assert second.remaining == 0
    assert third.allowed is False
    assert third.retry_after_seconds >= 1

    now[0] += 60.0
    reset = limiter.hit("login", "127.0.0.1", 2)
    assert reset.allowed is True
    assert reset.remaining == 1


def test_strip_api_prefix_middleware_normalizes_double_api_paths() -> None:
    app = FastAPI()

    @app.get("/api/v1/health")
    def v1_health() -> dict[str, str]:
        return {"ok": "v1"}

    @app.get("/health")
    def root_health() -> dict[str, str]:
        return {"ok": "root"}

    app.add_middleware(StripApiPrefixMiddleware)
    client = TestClient(app)

    assert client.get("/api/api/v1/health").json() == {"ok": "v1"}
    assert client.get("/api/v1/health").json() == {"ok": "v1"}
    assert client.get("/api/health").json() == {"ok": "root"}
    assert client.get("/health").json() == {"ok": "root"}


def test_serverless_settings_flags() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        rate_limit_backend="memory",
        task_execution_mode="inline",
    )
    assert settings.rate_limit_backend == "memory"
    assert settings.task_execution_mode == "inline"
