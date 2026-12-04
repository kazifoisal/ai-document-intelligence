"""Tests for Celery application configuration and diagnostic ping task."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.worker.celery_app import create_celery_app, ping_task


def test_celery_app_uses_typed_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Celery broker, backend, serializers, and time limits must come from Settings."""
    monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
    monkeypatch.delenv("CELERY_RESULT_BACKEND", raising=False)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        celery_broker_url="redis://redis-test:6379/2",
        celery_result_backend="redis://redis-test:6379/3",
        celery_task_soft_time_limit_seconds=120,
        celery_task_time_limit_seconds=180,
    )
    app = create_celery_app(settings)
    assert app.conf.broker_url == "redis://redis-test:6379/2"
    assert app.conf.result_backend == "redis://redis-test:6379/3"
    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.task_acks_late is True
    assert app.conf.worker_prefetch_multiplier == 1
    assert app.conf.task_soft_time_limit == 120
    assert app.conf.task_time_limit == 180


def test_ping_task_runs_directly() -> None:
    """The diagnostic health.ping task returns pong without external side effects."""
    assert ping_task() == {"status": "pong"}
