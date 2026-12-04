"""Health and liveness endpoints checking DB, Redis, Celery worker, and LLM separately."""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.session import DatabaseHealth, check_database_health
from app.llm.gemini import build_provider
from app.worker.celery_app import RedisHealth, WorkerHealth, check_redis_health, check_worker_health

router = APIRouter(tags=["health"])
logger = get_logger(__name__)


class DatabaseCheckSchema(BaseModel):
    """Serialized PostgreSQL + pgvector readiness check."""

    status: Literal["ok", "error"]
    latency_ms: float
    pgvector_installed: bool
    error: str | None = None


class RedisCheckSchema(BaseModel):
    """Serialized Redis broker readiness check."""

    status: Literal["ok", "error"]
    latency_ms: float
    error: str | None = None


class WorkerCheckSchema(BaseModel):
    """Serialized Celery worker availability check."""

    status: Literal["ok", "error"]
    latency_ms: float
    workers_online: int = 0
    workers: list[str] = Field(default_factory=list)
    error: str | None = None


class LlmCheckSchema(BaseModel):
    """Serialized LLM provider configuration / optional live probe status."""

    status: Literal["ok", "not_configured", "error"]
    provider: str
    model: str
    configured: bool
    probe_mode: Literal["config", "live"]
    latency_ms: float | None = None
    error: str | None = None


class HealthChecksSchema(BaseModel):
    """Collection of core live dependency readiness checks."""

    database: DatabaseCheckSchema
    redis: RedisCheckSchema


class V1HealthChecksSchema(BaseModel):
    """Separate connectivity status for database, Redis, Celery worker, and LLM."""

    database: DatabaseCheckSchema
    redis: RedisCheckSchema
    worker: WorkerCheckSchema
    llm: LlmCheckSchema


class HealthResponse(BaseModel):
    """Full readiness response for GET /health."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    checks: HealthChecksSchema


class V1HealthResponse(BaseModel):
    """Detailed readiness response for GET /api/v1/health."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    checks: V1HealthChecksSchema


class LivenessResponse(BaseModel):
    """Lightweight liveness response for GET /health/live."""

    status: Literal["alive"]
    service: str
    version: str


def get_app_settings(request: Request) -> Settings:
    """Retrieve the active Settings instance attached to FastAPI app state."""
    settings: Settings = request.app.state.settings
    return settings


def probe_database(request: Request) -> DatabaseHealth:
    """Run live database health probe against the app's SQLAlchemy engine."""
    return check_database_health(request.app.state.db_engine)


def probe_redis(settings: Annotated[Settings, Depends(get_app_settings)]) -> RedisHealth:
    """Run live Redis health probe against the configured Redis instance."""
    if settings.rate_limit_backend == "memory" and settings.task_execution_mode == "inline":
        return RedisHealth(ok=True, latency_ms=0.0)
    return check_redis_health(settings)


def probe_worker(settings: Annotated[Settings, Depends(get_app_settings)]) -> WorkerHealth:
    """Run live Celery worker inspect ping using configured timeout."""
    if settings.task_execution_mode == "inline":
        return WorkerHealth(
            ok=True,
            latency_ms=0.0,
            workers_online=1,
            workers=["inline-serverless"],
        )
    return check_worker_health(settings)


def probe_llm(settings: Annotated[Settings, Depends(get_app_settings)]) -> LlmCheckSchema:
    """Check LLM configuration and optionally run a lightweight live provider check."""
    if not settings.gemini_configured:
        return LlmCheckSchema(
            status="not_configured",
            provider=settings.llm_provider,
            model=settings.gemini_model,
            configured=False,
            probe_mode="live" if settings.health_llm_probe_enabled else "config",
            error="GEMINI_API_KEY is still set to placeholder",
        )
    if not settings.health_llm_probe_enabled:
        return LlmCheckSchema(
            status="ok",
            provider=settings.llm_provider,
            model=settings.gemini_model,
            configured=True,
            probe_mode="config",
        )
    started = time.perf_counter()
    try:
        from app.extraction import LLMInvoice, PromptInput, build_prompt

        provider = build_provider(settings)
        sample_prompt = PromptInput(
            "INVOICE\nInvoice Number: HEALTH-1\nTotal: 1.00 EUR", False, 1
        )
        provider.generate_json(build_prompt(sample_prompt), LLMInvoice)
        return LlmCheckSchema(
            status="ok",
            provider=provider.name,
            model=provider.model,
            configured=True,
            probe_mode="live",
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )
    except Exception as exc:  # noqa: BLE001 - report error cleanly without failing process
        return LlmCheckSchema(
            status="error",
            provider=settings.llm_provider,
            model=settings.gemini_model,
            configured=True,
            probe_mode="live",
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            error=type(exc).__name__,
        )


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Process liveness probe",
    description="Return process liveness without querying PostgreSQL, Redis, or workers.",
)
def liveness(settings: Annotated[Settings, Depends(get_app_settings)]) -> LivenessResponse:
    """Return process liveness without querying external dependencies."""
    return LivenessResponse(
        status="alive",
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Core readiness check",
    description="Verify PostgreSQL (+ pgvector) and Redis broker connectivity.",
)
def health(
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    db_health: Annotated[DatabaseHealth, Depends(probe_database)],
    redis_health: Annotated[RedisHealth, Depends(probe_redis)],
) -> HealthResponse:
    """Verify real connectivity to PostgreSQL (+ pgvector) and Redis."""
    all_ok = db_health.ok and redis_health.ok
    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning(
            "health_check_degraded",
            db_ok=db_health.ok,
            db_error=db_health.error,
            redis_ok=redis_health.ok,
            redis_error=redis_health.error,
        )

    return HealthResponse(
        status="ok" if all_ok else "degraded",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        checks=HealthChecksSchema(
            database=DatabaseCheckSchema(
                status="ok" if db_health.ok else "error",
                latency_ms=db_health.latency_ms,
                pgvector_installed=db_health.pgvector_installed,
                error=db_health.error,
            ),
            redis=RedisCheckSchema(
                status="ok" if redis_health.ok else "error",
                latency_ms=redis_health.latency_ms,
                error=redis_health.error,
            ),
        ),
    )


def v1_health(
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    db_health: Annotated[DatabaseHealth, Depends(probe_database)],
    redis_health: Annotated[RedisHealth, Depends(probe_redis)],
    worker_health: Annotated[WorkerHealth, Depends(probe_worker)],
    llm_health: Annotated[LlmCheckSchema, Depends(probe_llm)],
) -> V1HealthResponse:
    """Full readiness endpoint reporting DB, Redis, Celery worker, and LLM separately."""
    core_ok = db_health.ok and redis_health.ok
    all_ok = core_ok and worker_health.ok and llm_health.status == "ok"
    if not core_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return V1HealthResponse(
        status="ok" if all_ok else "degraded",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        checks=V1HealthChecksSchema(
            database=DatabaseCheckSchema(
                status="ok" if db_health.ok else "error",
                latency_ms=db_health.latency_ms,
                pgvector_installed=db_health.pgvector_installed,
                error=db_health.error,
            ),
            redis=RedisCheckSchema(
                status="ok" if redis_health.ok else "error",
                latency_ms=redis_health.latency_ms,
                error=redis_health.error,
            ),
            worker=WorkerCheckSchema(
                status="ok" if worker_health.ok else "error",
                latency_ms=worker_health.latency_ms,
                workers_online=worker_health.workers_online,
                workers=worker_health.workers,
                error=worker_health.error,
            ),
            llm=llm_health,
        ),
    )
