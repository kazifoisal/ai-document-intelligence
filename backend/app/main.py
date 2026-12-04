"""FastAPI application entrypoint, lifecycle management, and OpenAPI configuration."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis

from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.errors import register_exception_handlers
from app.api.health import router as health_router
from app.api.middleware import (
    AccessLogMiddleware,
    MaxBodySizeMiddleware,
    SecurityHeadersMiddleware,
    StripApiPrefixMiddleware,
)
from app.api.search import router as search_router
from app.api.system import router as system_v1_router
from app.api.v1_documents import router as v1_documents_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.redaction import build_redactor
from app.db.session import create_db_engine, create_session_factory
from app.processing.embeddings import SentenceTransformerEmbedder
from app.security.bootstrap import bootstrap_admin
from app.security.rate_limit import InMemoryRateLimiter, RateLimiter

_OPENAPI_TAGS = [
    {
        "name": "auth",
        "description": "Obtain a JWT access token or inspect the active caller (JWT / X-API-Key).",
    },
    {
        "name": "documents",
        "description": "Upload, monitor, inspect, correct, stream SSE events, and reprocess docs.",
    },
    {
        "name": "search",
        "description": "Full-text, pgvector semantic, and hybrid weighted document search.",
    },
    {
        "name": "system",
        "description": (
            "4-way health probe, real DB metrics, runtime config, and Celery queue stats."
        ),
    },
]


def create_app(settings: Settings | None = None, *, bootstrap: bool = True) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    resolved = settings or get_settings()
    configure_logging(log_level=resolved.log_level, log_format=resolved.log_format)
    logger = get_logger(__name__)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine = create_db_engine(resolved)
        application.state.db_engine = engine
        application.state.session_factory = create_session_factory(engine)
        redis_client: Redis | None = None
        if resolved.rate_limit_backend == "memory":
            application.state.rate_limiter = InMemoryRateLimiter(resolved.rate_limit_window_seconds)
        else:
            redis_client = Redis.from_url(
                resolved.redis_url,
                socket_connect_timeout=resolved.redis_socket_timeout_seconds,
                socket_timeout=resolved.redis_socket_timeout_seconds,
                max_connections=resolved.redis_max_connections,
            )
            application.state.rate_limiter = RateLimiter(
                redis_client, resolved.rate_limit_window_seconds
            )
        resolved.upload_dir.mkdir(parents=True, exist_ok=True)
        if bootstrap:
            try:
                bootstrap_admin(application.state.session_factory, resolved)
            except Exception as exc:  # noqa: BLE001 - DB may not be migrated yet; /health shows it
                logger.error("admin_bootstrap_failed", error=type(exc).__name__)
        for problem in resolved.insecure_defaults():
            logger.warning("insecure_default", problem=problem)
        if resolved.embedding_preload_on_startup:
            threading.Thread(
                target=application.state.embedder.warmup,
                daemon=True,
                name="embedder-warmup",
            ).start()
        logger.info(
            "api_startup",
            app_name=resolved.app_name,
            version=resolved.app_version,
            environment=resolved.app_env,
            llm_configured=resolved.gemini_configured,
        )
        try:
            yield
        finally:
            if redis_client is not None:
                redis_client.close()
            engine.dispose()
            logger.info("api_shutdown")

    application = FastAPI(
        title=resolved.app_name,
        version=resolved.app_version,
        description=(
            "Production API for multi-format document ingestion, OCR/PDF/spreadsheet extraction, "
            "validation, hybrid pgvector+FTS search, and live SSE progress streaming.\n\n"
            "Authenticate using **either** `X-API-Key` or `Authorization: Bearer <token>` "
            "(via Swagger **Authorize**)."
        ),
        openapi_tags=_OPENAPI_TAGS,
        swagger_ui_parameters={"persistAuthorization": True},
        debug=resolved.debug,
        lifespan=lifespan,
    )
    application.state.settings = resolved
    application.state.redactor = build_redactor(resolved)
    application.state.embedder = SentenceTransformerEmbedder(
        resolved
    )  # lazy-loaded on first search

    register_exception_handlers(application)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type", "X-Request-ID"],
        expose_headers=[
            "X-Request-ID",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "Retry-After",
        ],
    )
    application.add_middleware(
        MaxBodySizeMiddleware,
        max_bytes=resolved.max_upload_size_bytes + resolved.upload_multipart_overhead_bytes,
    )
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(AccessLogMiddleware)
    application.add_middleware(StripApiPrefixMiddleware)

    # Primary documented API under /api/v1
    application.include_router(system_v1_router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(v1_documents_router, prefix="/api/v1")
    application.include_router(search_router, prefix="/api/v1")

    # Legacy unprefixed routes retained for existing UI/scripts clients (hidden in /docs)
    application.include_router(health_router, include_in_schema=False)
    application.include_router(auth_router, include_in_schema=False)
    application.include_router(documents_router, include_in_schema=False)
    application.include_router(search_router, include_in_schema=False)
    return application


app = create_app()
