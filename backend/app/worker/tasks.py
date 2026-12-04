"""Celery tasks: ``process_document`` with stage history, backoff retries, idempotency, and DLQ."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from celery import Task
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.redaction import build_redactor
from app.db.session import create_db_engine, create_session_factory
from app.domain.enums import DocumentStatus, StageStatus
from app.llm.gemini import build_provider
from app.pipeline.runner import DocumentPipeline, PipelineDeps
from app.pipelines.image_pipeline import OcrEngine
from app.processing.embeddings import SentenceTransformerEmbedder
from app.repositories import documents as doc_repo
from app.repositories import processing_history as hist_repo
from app.worker.celery_app import celery_app

logger = get_logger(__name__)
_settings = get_settings()


@lru_cache(maxsize=1)
def _pipeline() -> DocumentPipeline:
    """One pipeline (engine, embedder, provider) per worker process."""
    settings = get_settings()
    engine = create_db_engine(settings)
    deps = PipelineDeps(
        settings=settings,
        session_factory=create_session_factory(engine),
        redactor=build_redactor(settings),
        ocr=OcrEngine(settings),
        embedder=SentenceTransformerEmbedder(settings),
        provider=build_provider(settings),
    )
    return DocumentPipeline(deps)


def record_dead_letter(
    document_id: str,
    *,
    task_id: str | None,
    retries: int,
    exc: BaseException,
    settings: Settings,
    session_factory: sessionmaker[Session] | None = None,
    redis_client: Redis | None = None,
) -> None:
    """Persist exhausted-retry failures to Redis dead-letter list and ``processing_history``."""
    redactor = build_redactor(settings)
    raw_err = f"{type(exc).__name__}: {exc}"
    safe_err = (redactor.redact(raw_err) or type(exc).__name__)[
        : settings.dead_letter_max_error_chars
    ]
    failed_at = datetime.now(UTC)

    payload = {
        "task_id": task_id,
        "document_id": document_id,
        "retries": retries,
        "error_type": type(exc).__name__,
        "error_message": safe_err,
        "failed_at": failed_at.isoformat(),
    }

    owns_client = redis_client is None
    client: Redis | None = redis_client
    try:
        if client is None:
            client = Redis.from_url(
                settings.celery_broker_url,
                socket_connect_timeout=settings.redis_socket_timeout_seconds,
                socket_timeout=settings.redis_socket_timeout_seconds,
                max_connections=settings.redis_max_connections,
            )
        client.rpush(settings.celery_dead_letter_queue, json.dumps(payload))
    except RedisError as dlq_exc:
        logger.warning(
            "dead_letter_redis_push_failed",
            document_id=document_id,
            error=type(dlq_exc).__name__,
        )
    finally:
        if owns_client and client is not None:
            client.close()

    if session_factory is not None:
        try:
            doc_uuid = uuid.UUID(document_id)
            with session_factory() as session, session.begin():
                doc = doc_repo.get_document(session, doc_uuid)
                if doc is None:
                    return
                row = hist_repo.start_stage(
                    session,
                    doc_uuid,
                    "dead_letter",
                    attempt=retries + 1,
                    clock=lambda: failed_at,
                )
                hist_repo.finish_stage(
                    session,
                    row.id,
                    StageStatus.FAILED,
                    redactor,
                    error=safe_err,
                    details={"task_id": task_id, "retries": retries},
                    clock=lambda: failed_at,
                )
                current = DocumentStatus(doc.status)
                if current in {
                    DocumentStatus.QUEUED,
                    DocumentStatus.PROCESSING,
                    DocumentStatus.NEEDS_REVIEW,
                }:
                    doc_repo.update_document_status(
                        session,
                        doc_uuid,
                        DocumentStatus.FAILED,
                        error_message=f"dead_letter: {safe_err}",
                    )
        except Exception as db_exc:  # noqa: BLE001 - best-effort DLQ DB recording
            logger.error(
                "dead_letter_db_record_failed",
                document_id=document_id,
                error=type(db_exc).__name__,
            )

    logger.error(
        "task_moved_to_dead_letter",
        document_id=document_id,
        task_id=task_id,
        retries=retries,
        error_type=type(exc).__name__,
    )


class _DocumentTask(Task):  # type: ignore[misc]
    """Celery Task base sending unrecoverable or retry-exhausted failures to the DLQ."""

    def on_failure(
        self,
        exc: BaseException,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        doc_id = str(args[0]) if args else str(kwargs.get("document_id", "unknown"))
        retries = int(getattr(self.request, "retries", 0) or 0)
        settings = get_settings()
        engine = create_db_engine(settings)
        try:
            record_dead_letter(
                doc_id,
                task_id=task_id,
                retries=retries,
                exc=exc,
                settings=settings,
                session_factory=create_session_factory(engine),
            )
        finally:
            engine.dispose()


class _EmbeddingTask(Task):  # type: ignore[misc]
    """Celery Task base for post-extraction async embedding jobs."""

    def on_failure(
        self,
        exc: BaseException,
        task_id: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        einfo: Any,
    ) -> None:
        doc_id = str(args[0]) if args else str(kwargs.get("document_id", "unknown"))
        retries = int(getattr(self.request, "retries", 0) or 0)
        logger.error(
            "embedding_task_failed",
            document_id=doc_id,
            task_id=task_id,
            retries=retries,
            error_type=type(exc).__name__,
        )


@celery_app.task(  # type: ignore[untyped-decorator]
    name="documents.embed",
    base=_EmbeddingTask,
    bind=True,
    autoretry_for=(OperationalError, RedisError),
    retry_backoff=_settings.celery_retry_backoff_base_seconds,
    retry_backoff_max=_settings.celery_retry_backoff_max_seconds,
    retry_jitter=True,
    max_retries=_settings.celery_max_retries,
    acks_late=True,
)
def generate_embeddings(self: _EmbeddingTask, document_id: str) -> int:
    """Chunk extracted pages and upsert pgvector + FTS search entries asynchronously."""
    task_id = getattr(getattr(self, "request", None), "id", None)
    logger.info("embedding_task_started", document_id=document_id, task_id=task_id)
    return _pipeline().embed_document(uuid.UUID(document_id))


@celery_app.task(  # type: ignore[untyped-decorator]
    name="documents.process",
    base=_DocumentTask,
    bind=True,
    autoretry_for=(OperationalError, RedisError),
    retry_backoff=_settings.celery_retry_backoff_base_seconds,
    retry_backoff_max=_settings.celery_retry_backoff_max_seconds,
    retry_jitter=True,
    max_retries=_settings.celery_max_retries,
    acks_late=True,
)
def process_document(self: _DocumentTask, document_id: str) -> str | None:
    """Run the pipeline for one document and dispatch post-extraction embeddings."""
    task_id = getattr(getattr(self, "request", None), "id", None)
    logger.info("task_started", document_id=document_id, task_id=task_id)
    enqueue = (
        (lambda did: generate_embeddings.delay(str(did)))
        if get_settings().embedding_async_after_extraction
        else None
    )
    status = _pipeline().run(uuid.UUID(document_id), enqueue_embeddings=enqueue)
    return status.value if status else None


process_document_task = process_document
generate_embeddings_task = generate_embeddings
