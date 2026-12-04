"""Repository functions for ``processing_history`` (stage-level observability, Rule 12)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.redaction import SecretRedactor
from app.db.models import ProcessingHistory
from app.domain.enums import STAGE_STATUSES_REQUIRING_ERROR, TERMINAL_STAGE_STATUSES, StageStatus
from app.repositories.errors import InvalidArgumentError, NotFoundError, StageStateError

logger = get_logger(__name__)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Timezone-aware current UTC time (the default clock)."""
    return datetime.now(UTC)


def start_stage(
    session: Session,
    document_id: uuid.UUID,
    stage: str,
    attempt: int = 1,
    clock: Clock = utc_now,
) -> ProcessingHistory:
    """Record the start of one attempt of a pipeline stage and emit a structured log."""
    if not stage.strip():
        raise InvalidArgumentError("stage must not be blank")
    if attempt < 1:
        raise InvalidArgumentError("attempt must be >= 1")
    row = ProcessingHistory(
        document_id=document_id,
        stage=stage,
        status=StageStatus.STARTED,
        started_at=clock(),
        attempt=attempt,
        details={},
    )
    session.add(row)
    session.flush()
    logger.info(
        "stage_started",
        document_id=str(document_id),
        stage=stage,
        attempt=attempt,
        history_id=str(row.id),
    )
    return row


def finish_stage(
    session: Session,
    history_id: uuid.UUID,
    status: StageStatus,
    redactor: SecretRedactor,
    *,
    error: str | None = None,
    details: dict[str, Any] | None = None,
    clock: Clock = utc_now,
) -> ProcessingHistory:
    """Close a started stage with its outcome, duration and (redacted) error.

    ``details`` must be a small, content-free summary (counts, method, model);
    never document text. The error message is redacted because exception
    strings can contain connection URLs or keys.

    Raises:
        NotFoundError: unknown ``history_id``.
        StageStateError: the stage was already finished.
        InvalidArgumentError: non-terminal status, or failure without an error.
    """
    if status not in TERMINAL_STAGE_STATUSES:
        raise InvalidArgumentError(f"finish_stage requires a terminal status, got {status.value}")
    if status in STAGE_STATUSES_REQUIRING_ERROR and not (error and error.strip()):
        raise InvalidArgumentError(f"status '{status.value}' requires an error message")

    row = session.get(ProcessingHistory, history_id, with_for_update=True)
    if row is None:
        raise NotFoundError("ProcessingHistory", history_id)
    if row.status != StageStatus.STARTED:
        raise StageStateError(f"stage {history_id} already finished with status {row.status}")

    finished_at = clock()
    duration_ms = max(0, int((finished_at - row.started_at).total_seconds() * 1000))
    row.status = status
    row.finished_at = finished_at
    row.duration_ms = duration_ms
    row.error = redactor.redact(error)
    row.details = dict(details or {})
    session.flush()

    log = logger.warning if status in STAGE_STATUSES_REQUIRING_ERROR else logger.info
    log(
        "stage_finished",
        document_id=str(row.document_id),
        stage=row.stage,
        attempt=row.attempt,
        status=status.value,
        duration_ms=duration_ms,
        history_id=str(row.id),
    )
    return row


def list_history(session: Session, document_id: uuid.UUID) -> Sequence[ProcessingHistory]:
    """Return a document's stage history in chronological order."""
    stmt = (
        select(ProcessingHistory)
        .where(ProcessingHistory.document_id == document_id)
        .order_by(ProcessingHistory.started_at, ProcessingHistory.attempt, ProcessingHistory.id)
    )
    return session.scalars(stmt).all()
