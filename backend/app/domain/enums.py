"""Domain enumerations shared by ORM models, repositories, and API schemas."""

from __future__ import annotations

from enum import StrEnum


class DocumentStatus(StrEnum):
    """Lifecycle state of an uploaded document."""

    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"


class ExtractionMethod(StrEnum):
    """How the text of a page was obtained."""

    DIGITAL = "digital"
    OCR = "ocr"
    SPREADSHEET = "spreadsheet"


class IssueSeverity(StrEnum):
    """Severity of a validation issue."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class StageStatus(StrEnum):
    """Status of one attempt of one pipeline stage in processing_history."""

    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RETRYING = "retrying"
    SKIPPED = "skipped"


TERMINAL_STAGE_STATUSES: frozenset[StageStatus] = frozenset(
    {StageStatus.SUCCEEDED, StageStatus.FAILED, StageStatus.RETRYING, StageStatus.SKIPPED}
)
STAGE_STATUSES_REQUIRING_ERROR: frozenset[StageStatus] = frozenset(
    {StageStatus.FAILED, StageStatus.RETRYING}
)

# Allowed document status transitions. Anything not listed is rejected by the repository.
ALLOWED_STATUS_TRANSITIONS: dict[DocumentStatus, frozenset[DocumentStatus]] = {
    DocumentStatus.QUEUED: frozenset({DocumentStatus.PROCESSING, DocumentStatus.FAILED}),
    DocumentStatus.PROCESSING: frozenset(
        {
            DocumentStatus.COMPLETED,
            DocumentStatus.FAILED,
            DocumentStatus.NEEDS_REVIEW,
            DocumentStatus.QUEUED,  # worker lost / re-enqueued
        }
    ),
    DocumentStatus.NEEDS_REVIEW: frozenset(
        {
            DocumentStatus.COMPLETED,  # reviewer accepted / corrected
            DocumentStatus.PROCESSING,
            DocumentStatus.FAILED,
            DocumentStatus.QUEUED,  # reprocess
        }
    ),
    DocumentStatus.COMPLETED: frozenset(
        {
            DocumentStatus.PROCESSING,
            DocumentStatus.NEEDS_REVIEW,  # flagged later / correction introduced issues
            DocumentStatus.QUEUED,  # reprocess
        }
    ),
    DocumentStatus.FAILED: frozenset({DocumentStatus.QUEUED}),  # explicit retry
}


def sql_in_list(values: type[StrEnum]) -> str:
    """Render enum values as a SQL ``IN (...)`` literal list for CHECK constraints."""
    return ", ".join(f"'{member.value}'" for member in values)
