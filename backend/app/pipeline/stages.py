"""Stage recording: every pipeline stage writes start/end/duration/result to
``processing_history`` (each in its own short transaction, so progress is
visible live in the DB) and to structured logs (via the repository)."""

from __future__ import annotations

import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.redaction import SecretRedactor
from app.domain.enums import StageStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.repositories import processing_history as history_repo
from app.repositories.processing_history import Clock, utc_now


def describe_unexpected(exc: BaseException) -> str:
    """Content-free description of an unexpected exception: type and raise location only.

    Exception *messages* are deliberately omitted because database/driver errors can
    embed SQL parameters, i.e. document text.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    where = f" at {frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].lineno}" if frames else ""
    return f"{ErrorCode.INTERNAL_ERROR.value}: {type(exc).__name__}{where}"


class StageRecorder:
    """Writes processing_history rows for pipeline stages."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        redactor: SecretRedactor,
        clock: Clock = utc_now,
    ) -> None:
        self._sf = session_factory
        self._redactor = redactor
        self._clock = clock

    def _finish(
        self,
        history_id: uuid.UUID,
        status: StageStatus,
        error: str | None,
        details: dict[str, Any],
        clock: Clock | None = None,
    ) -> None:
        with self._sf() as session, session.begin():
            history_repo.finish_stage(
                session,
                history_id,
                status,
                self._redactor,
                error=error,
                details=details,
                clock=clock or self._clock,
            )

    @contextmanager
    def stage(
        self, document_id: uuid.UUID, name: str, attempt: int = 1
    ) -> Iterator[dict[str, Any]]:
        """Record a stage around a block. Yields a dict the block fills with result details.

        On success the row is ``succeeded``; on any exception it is ``failed`` with a
        typed error (``<code>: <message>`` or a content-free internal error) and the
        exception propagates.
        """
        with self._sf() as session, session.begin():
            history_id = history_repo.start_stage(
                session, document_id, name, attempt=attempt, clock=self._clock
            ).id
        details: dict[str, Any] = {}
        try:
            yield details
        except DocumentProcessingError as exc:
            self._finish(history_id, StageStatus.FAILED, exc.as_error_text(), details)
            raise
        except Exception as exc:
            error = getattr(exc, "stage_error", None) or describe_unexpected(exc)
            self._finish(history_id, StageStatus.FAILED, str(error), details)
            raise
        self._finish(history_id, StageStatus.SUCCEEDED, None, details)

    def record_attempt(
        self,
        document_id: uuid.UUID,
        name: str,
        attempt: int,
        status: StageStatus,
        started_at: datetime,
        finished_at: datetime,
        error: str | None,
        details: dict[str, Any],
    ) -> None:
        """Record an already-finished attempt with its real start/finish times."""
        with self._sf() as session, session.begin():
            history_id = history_repo.start_stage(
                session, document_id, name, attempt=attempt, clock=lambda: started_at
            ).id
        self._finish(history_id, status, error, details, clock=lambda: finished_at)

    def skip(self, document_id: uuid.UUID, name: str, reason: str) -> None:
        """Record a stage that was intentionally not run."""
        now = self._clock()
        self.record_attempt(
            document_id, name, 1, StageStatus.SKIPPED, now, now, None, {"reason": reason}
        )
