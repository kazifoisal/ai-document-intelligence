"""Repository functions for ``validation_issues``."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Extraction, ValidationIssue
from app.domain.enums import IssueSeverity
from app.repositories.errors import InvalidArgumentError, NotFoundError
from app.repositories.inputs import ValidationIssueCreate


def add_issues(
    session: Session,
    document_id: uuid.UUID,
    issues: Sequence[ValidationIssueCreate],
    extraction_id: uuid.UUID | None = None,
) -> list[ValidationIssue]:
    """Persist validation issues for a document (optionally pinned to an extraction version).

    Raises:
        InvalidArgumentError: ``extraction_id`` belongs to a different document.
        NotFoundError: ``extraction_id`` does not exist.
    """
    if extraction_id is not None:
        owner = session.scalar(select(Extraction.document_id).where(Extraction.id == extraction_id))
        if owner is None:
            raise NotFoundError("Extraction", extraction_id)
        if owner != document_id:
            raise InvalidArgumentError("extraction_id belongs to a different document")

    rows = [
        ValidationIssue(
            document_id=document_id,
            extraction_id=extraction_id,
            rule_code=issue.rule_code,
            severity=issue.severity,
            field=issue.field,
            message=issue.message,
        )
        for issue in issues
    ]
    session.add_all(rows)
    session.flush()
    return rows


def list_issues(
    session: Session,
    document_id: uuid.UUID,
    resolved: bool | None = None,
    extraction_id: uuid.UUID | None = None,
) -> Sequence[ValidationIssue]:
    """List a document's issues, optionally filtered by resolution state / extraction."""
    stmt = select(ValidationIssue).where(ValidationIssue.document_id == document_id)
    if resolved is not None:
        stmt = stmt.where(ValidationIssue.resolved.is_(resolved))
    if extraction_id is not None:
        stmt = stmt.where(ValidationIssue.extraction_id == extraction_id)
    return session.scalars(stmt.order_by(ValidationIssue.created_at, ValidationIssue.id)).all()


def set_issue_resolved(
    session: Session, issue_id: uuid.UUID, resolved: bool = True
) -> ValidationIssue:
    """Mark an issue resolved (or re-open it)."""
    issue = session.get(ValidationIssue, issue_id)
    if issue is None:
        raise NotFoundError("ValidationIssue", issue_id)
    issue.resolved = resolved
    session.flush()
    return issue


def count_open_issues_by_severity(
    session: Session, document_id: uuid.UUID
) -> dict[IssueSeverity, int]:
    """Return ``{severity: count}`` of unresolved issues (all severities present, zero-filled)."""
    stmt = (
        select(ValidationIssue.severity, func.count())
        .where(ValidationIssue.document_id == document_id, ValidationIssue.resolved.is_(False))
        .group_by(ValidationIssue.severity)
    )
    counts: dict[IssueSeverity, int] = {s: 0 for s in IssueSeverity}
    for severity, count in session.execute(stmt):
        counts[IssueSeverity(severity)] = int(count)
    return counts
