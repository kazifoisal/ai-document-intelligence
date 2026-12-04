"""Celery application configured from typed Settings and live Redis/worker probes."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from celery import Celery
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger


@dataclass(frozen=True, slots=True)
class RedisHealth:
    """Structured result of a live Redis PING connectivity check."""

    ok: bool
    latency_ms: float
    error: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    """Structured result of a live Celery worker inspect ping check."""

    ok: bool
    latency_ms: float
    workers_online: int = 0
    workers: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class QueueStats:
    """Snapshot of Celery broker queue depths, dead-letter count, and worker task states."""

    broker_ok: bool
    queued_tasks: int
    dead_letter_tasks: int
    active_tasks: int
    reserved_tasks: int
    scheduled_tasks: int
    workers_online: int
    workers: list[str] = field(default_factory=list)
    error: str | None = None


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure the Celery application from typed Settings."""
    resolved = settings or get_settings()
    configure_logging(log_level=resolved.log_level, log_format=resolved.log_format)

    app = Celery(
        "docintel",
        broker=resolved.celery_broker_url,
        backend=resolved.celery_result_backend,
        include=["app.worker.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_concurrency=resolved.celery_worker_concurrency,
        worker_prefetch_multiplier=resolved.celery_worker_prefetch_multiplier,
        worker_max_tasks_per_child=resolved.celery_worker_max_tasks_per_child,
        task_track_started=True,
        broker_connection_retry_on_startup=True,
        task_soft_time_limit=resolved.celery_task_soft_time_limit_seconds,
        task_time_limit=resolved.celery_task_time_limit_seconds,
    )
    return app


celery_app = create_celery_app()


@celery_app.task(name="health.ping")  # type: ignore[untyped-decorator]
def ping_task() -> dict[str, str]:
    """Minimal diagnostic task confirming end-to-end Celery worker execution."""
    logger = get_logger(__name__)
    logger.info("celery_health_ping_executed")
    return {"status": "pong"}


def check_redis_health(settings: Settings) -> RedisHealth:
    """Execute a live Redis PING command using configured timeout settings."""
    started = time.perf_counter()
    client: Redis | None = None
    try:
        client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=settings.redis_socket_timeout_seconds,
            socket_timeout=settings.redis_socket_timeout_seconds,
            max_connections=settings.redis_max_connections,
        )
        ok = bool(client.ping())
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return RedisHealth(ok=ok, latency_ms=latency_ms)
    except RedisError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return RedisHealth(ok=False, latency_ms=latency_ms, error=type(exc).__name__)
    finally:
        if client is not None:
            client.close()


def check_worker_health(settings: Settings) -> WorkerHealth:
    """Ping live Celery workers via control inspect using configured timeout settings."""
    started = time.perf_counter()
    try:
        replies = celery_app.control.inspect(
            timeout=settings.health_worker_ping_timeout_seconds
        ).ping()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if not replies:
            return WorkerHealth(
                ok=False,
                latency_ms=latency_ms,
                workers_online=0,
                workers=[],
                error="no celery workers responded",
            )
        worker_names = sorted(replies.keys())
        return WorkerHealth(
            ok=True,
            latency_ms=latency_ms,
            workers_online=len(worker_names),
            workers=worker_names,
        )
    except Exception as exc:  # noqa: BLE001 - broker/inspect failure must degrade, never 500
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return WorkerHealth(
            ok=False,
            latency_ms=latency_ms,
            workers_online=0,
            workers=[],
            error=type(exc).__name__,
        )


def _sum_worker_lists(payload: dict[str, Any] | None) -> int:
    if not isinstance(payload, dict):
        return 0
    return sum(len(items) for items in payload.values() if isinstance(items, list))


def get_queue_stats(
    settings: Settings, redis_client: Redis | None = None
) -> QueueStats:
    """Collect broker queue depths, dead-letter count, and worker task counts."""
    owns_client = redis_client is None
    client = redis_client or Redis.from_url(
        settings.celery_broker_url,
        socket_connect_timeout=settings.redis_socket_timeout_seconds,
        socket_timeout=settings.redis_socket_timeout_seconds,
        max_connections=settings.redis_max_connections,
    )
    queued_tasks = 0
    dead_letter_tasks = 0
    broker_ok = True
    error: str | None = None
    try:
        queued_tasks = int(client.llen("celery"))  # type: ignore[arg-type]
        dead_letter_tasks = int(
            client.llen(settings.celery_dead_letter_queue)  # type: ignore[arg-type]
        )
    except RedisError as exc:
        broker_ok = False
        error = type(exc).__name__
    finally:
        if owns_client:
            client.close()

    active_tasks = 0
    reserved_tasks = 0
    scheduled_tasks = 0
    workers: list[str] = []
    try:
        inspector = celery_app.control.inspect(
            timeout=settings.health_worker_ping_timeout_seconds
        )
        ping_map = inspector.ping() or {}
        workers = sorted(ping_map.keys())
        if workers:
            active_tasks = _sum_worker_lists(inspector.active())
            reserved_tasks = _sum_worker_lists(inspector.reserved())
            scheduled_tasks = _sum_worker_lists(inspector.scheduled())
    except Exception as exc:  # noqa: BLE001 - worker inspect may be unreachable
        if error is None:
            error = type(exc).__name__

    return QueueStats(
        broker_ok=broker_ok,
        queued_tasks=queued_tasks,
        dead_letter_tasks=dead_letter_tasks,
        active_tasks=active_tasks,
        reserved_tasks=reserved_tasks,
        scheduled_tasks=scheduled_tasks,
        workers_online=len(workers),
        workers=workers,
        error=error,
    )
