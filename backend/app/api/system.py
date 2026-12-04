"""System endpoints under /api/v1: health (4-way), metrics, sanitized config, queue stats."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from redis import Redis

from app.api.deps import CurrentUser, DbDep, SettingsDep, get_redactor
from app.api.errors import error_responses
from app.api.health import (
    LlmCheckSchema,
    V1HealthResponse,
    get_app_settings,
    probe_database,
    probe_llm,
    probe_redis,
    probe_worker,
    v1_health,
)
from app.api.schemas import (
    MetricsResponse,
    QueueStatsResponse,
    RuleIssueCountResponse,
    RuntimeConfigResponse,
    StageMetricResponse,
)
from app.core.config import Settings
from app.core.redaction import SecretRedactor
from app.db.session import DatabaseHealth
from app.repositories.metrics import collect_metrics
from app.worker.celery_app import QueueStats, RedisHealth, WorkerHealth, get_queue_stats

router = APIRouter(tags=["system"])

_SECRET_FIELD_NAMES = frozenset(
    {
        "api_key",
        "gemini_api_key",
        "jwt_secret_key",
        "auth_bootstrap_admin_password",
        "postgres_password",
        "database_url",
        "redis_url",
        "celery_broker_url",
        "celery_result_backend",
        "flower_basic_auth",
    }
)


def probe_queue_stats(
    request: Request, settings: Annotated[Settings, Depends(get_app_settings)]
) -> QueueStats:
    """Dependency fetching broker/worker queue stats (reusing injected Redis if present)."""
    if settings.task_execution_mode == "inline":
        return QueueStats(
            broker_ok=True,
            queued_tasks=0,
            dead_letter_tasks=0,
            active_tasks=0,
            reserved_tasks=0,
            scheduled_tasks=0,
            workers_online=1,
            workers=["inline-serverless"],
        )
    client: Redis | None = None
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is not None and hasattr(limiter, "_redis"):
        client = limiter._redis
    return get_queue_stats(settings, redis_client=client)


@router.get(
    "/health",
    response_model=V1HealthResponse,
    responses=error_responses(503),
    summary="Detailed system health check",
    description=(
        "Verify live connectivity separately for PostgreSQL (+ pgvector), Redis broker, "
        "Celery worker pool, and LLM provider configuration."
    ),
)
def health_v1(
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    db_health: Annotated[DatabaseHealth, Depends(probe_database)],
    redis_health: Annotated[RedisHealth, Depends(probe_redis)],
    worker_health: Annotated[WorkerHealth, Depends(probe_worker)],
    llm_health: Annotated[LlmCheckSchema, Depends(probe_llm)],
) -> V1HealthResponse:
    """Report separate dependency statuses for DB, Redis, Celery worker, and LLM."""
    return v1_health(response, settings, db_health, redis_health, worker_health, llm_health)


@router.get(
    "/metrics",
    response_model=MetricsResponse,
    responses=error_responses(401, 429, 503),
    summary="Processing metrics",
    description=(
        "Return real database-backed counts by document status, dead-letter count, "
        "per-stage latency/outcome stats, and validation rule frequencies."
    ),
)
def get_metrics(user: CurrentUser, db: DbDep) -> MetricsResponse:
    """Return aggregated processing metrics from PostgreSQL."""
    snap = collect_metrics(db)
    return MetricsResponse(
        documents_total=snap.documents_total,
        documents_by_status=snap.documents_by_status,
        dead_letter_documents=snap.dead_letter_documents,
        total_pages=snap.total_pages,
        total_extractions=snap.total_extractions,
        manual_corrections=snap.manual_corrections,
        stages=[
            StageMetricResponse(
                stage=s.stage,
                runs=s.runs,
                succeeded=s.succeeded,
                failed=s.failed,
                retrying=s.retrying,
                avg_duration_ms=s.avg_duration_ms,
                p95_duration_ms=s.p95_duration_ms,
            )
            for s in snap.stages
        ],
        validation_issues=[
            RuleIssueCountResponse(
                rule_code=r.rule_code,
                total=r.total,
                unresolved=r.unresolved,
            )
            for r in snap.validation_issues
        ],
    )


@router.get(
    "/config",
    response_model=RuntimeConfigResponse,
    responses=error_responses(401, 429, 503),
    summary="Non-secret active runtime settings",
    description=(
        "Inspect active thresholds, batch sizes, model selection, and feature toggles "
        "loaded from Settings with all keys, passwords, and connection URLs omitted."
    ),
)
def get_runtime_config(
    user: CurrentUser,
    settings: SettingsDep,
    redactor: Annotated[SecretRedactor, Depends(get_redactor)],
) -> RuntimeConfigResponse:
    """Return active non-secret runtime settings."""
    dumped = json.loads(settings.model_dump_json())
    safe_settings: dict[str, Any] = {}
    for key, val in sorted(dumped.items()):
        lower = key.lower()
        if (
            lower in _SECRET_FIELD_NAMES
            or "secret" in lower
            or "password" in lower
            or lower.endswith("_url")
        ):
            continue
        if isinstance(val, str):
            safe_settings[key] = redactor.redact(val)
        else:
            safe_settings[key] = val

    return RuntimeConfigResponse(
        app_name=settings.app_name,
        app_version=settings.app_version,
        app_env=settings.app_env,
        debug=settings.debug,
        log_level=settings.log_level,
        log_format=settings.log_format,
        api_port=settings.api_port,
        api_key_configured=settings.api_key_configured,
        gemini_configured=settings.gemini_configured,
        llm_provider=settings.llm_provider,
        gemini_model=settings.gemini_model,
        gemini_use_vertexai=settings.gemini_use_vertexai,
        settings=safe_settings,
    )


@router.get(
    "/queue/stats",
    response_model=QueueStatsResponse,
    responses=error_responses(401, 429, 503),
    summary="Celery queue and dead-letter stats",
    description=(
        "Return Redis queue depth, dead-letter list length, online Celery workers, "
        "and active/reserved/scheduled task counts."
    ),
)
def get_queue_stats_endpoint(
    user: CurrentUser,
    settings: SettingsDep,
    stats: Annotated[QueueStats, Depends(probe_queue_stats)],
) -> QueueStatsResponse:
    """Return live queue depth and dead-letter statistics."""
    return QueueStatsResponse(
        broker_ok=stats.broker_ok,
        queued_tasks=stats.queued_tasks,
        dead_letter_tasks=stats.dead_letter_tasks,
        dead_letter_queue_name=settings.celery_dead_letter_queue,
        active_tasks=stats.active_tasks,
        reserved_tasks=stats.reserved_tasks,
        scheduled_tasks=stats.scheduled_tasks,
        workers_online=stats.workers_online,
        workers=stats.workers,
        error=stats.error,
    )
