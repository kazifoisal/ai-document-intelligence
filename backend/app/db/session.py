"""SQLAlchemy 2 engine, session factory, and live database health checks."""

from __future__ import annotations

import time
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings


@dataclass(frozen=True, slots=True)
class DatabaseHealth:
    """Structured result of a live PostgreSQL + pgvector connectivity check."""

    ok: bool
    latency_ms: float
    pgvector_installed: bool = False
    error: str | None = None


def create_db_engine(settings: Settings) -> Engine:
    """Create a pooled SQLAlchemy 2 engine from typed Settings."""
    return create_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=settings.db_pool_recycle_seconds,
        pool_pre_ping=True,
        echo=settings.db_echo,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy 2 session factory bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def check_database_health(engine: Engine) -> DatabaseHealth:
    """Execute a live SELECT 1 and verify pgvector extension availability."""
    started = time.perf_counter()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            ext_row = conn.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            ).first()
            pgvector_installed = ext_row is not None
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return DatabaseHealth(
            ok=True,
            latency_ms=latency_ms,
            pgvector_installed=pgvector_installed,
        )
    except SQLAlchemyError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return DatabaseHealth(
            ok=False,
            latency_ms=latency_ms,
            pgvector_installed=False,
            error=type(exc).__name__,
        )
