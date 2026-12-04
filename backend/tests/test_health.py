"""Tests for FastAPI /health, /health/live, and CORS configuration."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.health import probe_database, probe_redis
from app.core.config import Settings
from app.db.session import DatabaseHealth
from app.main import create_app
from app.worker.celery_app import RedisHealth


def _test_settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        cors_origins="http://localhost:5173",
        upload_dir=Path(tempfile.mkdtemp()),
    )


def test_liveness_endpoint_returns_200() -> None:
    """GET /health/live must report alive without hitting external services."""
    app = create_app(_test_settings(), bootstrap=False)
    with TestClient(app) as client:
        resp = client.get("/health/live")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "alive"
    assert payload["version"] == "0.1.0"


def test_health_returns_200_when_postgres_and_redis_are_healthy() -> None:
    """GET /health returns 200 ok when both DB (+ pgvector) and Redis probes succeed."""
    app = create_app(_test_settings(), bootstrap=False)
    app.dependency_overrides[probe_database] = lambda: DatabaseHealth(
        ok=True, latency_ms=2.1, pgvector_installed=True
    )
    app.dependency_overrides[probe_redis] = lambda: RedisHealth(ok=True, latency_ms=0.8)

    with TestClient(app) as client:
        resp = client.get("/health")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "ok"
    assert payload["checks"]["database"]["status"] == "ok"
    assert payload["checks"]["database"]["pgvector_installed"] is True
    assert payload["checks"]["redis"]["status"] == "ok"


def test_health_returns_503_when_database_fails() -> None:
    """GET /health returns 503 degraded when PostgreSQL is unavailable."""
    app = create_app(_test_settings(), bootstrap=False)
    app.dependency_overrides[probe_database] = lambda: DatabaseHealth(
        ok=False, latency_ms=50.0, pgvector_installed=False, error="OperationalError"
    )
    app.dependency_overrides[probe_redis] = lambda: RedisHealth(ok=True, latency_ms=1.0)

    with TestClient(app) as client:
        resp = client.get("/health")

    assert resp.status_code == 503
    payload = resp.json()
    assert payload["status"] == "degraded"
    assert payload["checks"]["database"]["status"] == "error"
    assert payload["checks"]["database"]["error"] == "OperationalError"
    assert payload["checks"]["redis"]["status"] == "ok"


def test_health_returns_503_when_redis_fails() -> None:
    """GET /health returns 503 degraded when Redis is unavailable."""
    app = create_app(_test_settings(), bootstrap=False)
    app.dependency_overrides[probe_database] = lambda: DatabaseHealth(
        ok=True, latency_ms=1.5, pgvector_installed=True
    )
    app.dependency_overrides[probe_redis] = lambda: RedisHealth(
        ok=False, latency_ms=3000.0, error="ConnectionError"
    )

    with TestClient(app) as client:
        resp = client.get("/health")

    assert resp.status_code == 503
    payload = resp.json()
    assert payload["status"] == "degraded"
    assert payload["checks"]["redis"]["status"] == "error"
    assert payload["checks"]["redis"]["error"] == "ConnectionError"


def test_cors_allows_configured_origin_only() -> None:
    """CORS headers must reflect configured origins and reject unknown origins."""
    app = create_app(_test_settings(), bootstrap=False)
    with TestClient(app) as client:
        allowed = client.get("/health/live", headers={"Origin": "http://localhost:5173"})
        blocked = client.get("/health/live", headers={"Origin": "https://evil.example.com"})

    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in blocked.headers
