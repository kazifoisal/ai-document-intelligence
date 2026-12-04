"""Integration tests for validation issues and processing history repositories."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.redaction import SecretRedactor
from app.domain.enums import IssueSeverity, StageStatus
from app.repositories import documents as doc_repo
from app.repositories import extractions as ext_repo
from app.repositories import processing_history as hist_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.errors import InvalidArgumentError, NotFoundError, StageStateError
from app.repositories.inputs import ValidationIssueCreate
from tests.builders import document_input, extraction_input

pytestmark = pytest.mark.integration


def _issue(
    code: str, severity: IssueSeverity, field: str | None = "total"
) -> ValidationIssueCreate:
    return ValidationIssueCreate(
        rule_code=code, severity=severity, field=field, message=f"{code} violated"
    )


class TestValidationIssues:
    def test_add_list_resolve_count(self, session: Session, redactor: SecretRedactor) -> None:
        doc = doc_repo.create_document(session, document_input())
        ext = ext_repo.create_extraction(session, doc.id, extraction_input(), redactor)
        issues = issue_repo.add_issues(
            session,
            doc.id,
            [
                _issue("TOTAL_MISMATCH", IssueSeverity.ERROR),
                _issue("LOW_CONFIDENCE", IssueSeverity.WARNING, "supplier_name"),
                _issue("MISSING_DUE_DATE", IssueSeverity.INFO, None),
            ],
            extraction_id=ext.id,
        )
        assert len(issue_repo.list_issues(session, doc.id, extraction_id=ext.id)) == 3

        issue_repo.set_issue_resolved(session, issues[0].id)
        assert [i.rule_code for i in issue_repo.list_issues(session, doc.id, resolved=True)] == [
            "TOTAL_MISMATCH"
        ]
        assert issue_repo.count_open_issues_by_severity(session, doc.id) == {
            IssueSeverity.ERROR: 0,
            IssueSeverity.WARNING: 1,
            IssueSeverity.INFO: 1,
        }

    def test_extraction_from_other_document_rejected(
        self, session: Session, redactor: SecretRedactor
    ) -> None:
        a = doc_repo.create_document(session, document_input())
        b = doc_repo.create_document(session, document_input())
        ext_b = ext_repo.create_extraction(session, b.id, extraction_input(), redactor)
        with pytest.raises(InvalidArgumentError):
            issue_repo.add_issues(
                session, a.id, [_issue("X", IssueSeverity.INFO)], extraction_id=ext_b.id
            )
        with pytest.raises(NotFoundError):
            issue_repo.add_issues(
                session, a.id, [_issue("X", IssueSeverity.INFO)], extraction_id=uuid.uuid4()
            )

    def test_resolve_missing_issue_raises(self, session: Session) -> None:
        with pytest.raises(NotFoundError):
            issue_repo.set_issue_resolved(session, uuid.uuid4())


class _FakeClock:
    def __init__(self, *times: datetime) -> None:
        self._times = list(times)

    def __call__(self) -> datetime:
        return self._times.pop(0)


class TestProcessingHistory:
    T0 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)

    def test_start_finish_records_duration(
        self, session: Session, redactor: SecretRedactor
    ) -> None:
        doc = doc_repo.create_document(session, document_input())
        clock = _FakeClock(self.T0, self.T0 + timedelta(milliseconds=1500))
        row = hist_repo.start_stage(session, doc.id, "text_extraction", clock=clock)
        assert row.status == StageStatus.STARTED and row.finished_at is None
        done = hist_repo.finish_stage(
            session,
            row.id,
            StageStatus.SUCCEEDED,
            redactor,
            details={"pages": 12, "method": "digital"},
            clock=clock,
        )
        assert done.duration_ms == 1500
        assert done.details == {"pages": 12, "method": "digital"}

    def test_failure_requires_error_and_error_is_redacted(
        self, session: Session, redactor: SecretRedactor
    ) -> None:
        doc = doc_repo.create_document(session, document_input())
        row = hist_repo.start_stage(session, doc.id, "llm_extraction", attempt=2)
        with pytest.raises(InvalidArgumentError):
            hist_repo.finish_stage(session, row.id, StageStatus.FAILED, redactor)
        failed = hist_repo.finish_stage(
            session,
            row.id,
            StageStatus.RETRYING,
            redactor,
            error="Timeout calling LLM with key gemini-key-under-test-0123456789",
        )
        assert "gemini-key-under-test-0123456789" not in (failed.error or "")
        assert failed.attempt == 2

    def test_cannot_finish_twice_or_with_started(
        self, session: Session, redactor: SecretRedactor
    ) -> None:
        doc = doc_repo.create_document(session, document_input())
        row = hist_repo.start_stage(session, doc.id, "validation")
        with pytest.raises(InvalidArgumentError):
            hist_repo.finish_stage(session, row.id, StageStatus.STARTED, redactor)
        hist_repo.finish_stage(session, row.id, StageStatus.SKIPPED, redactor)
        with pytest.raises(StageStateError):
            hist_repo.finish_stage(session, row.id, StageStatus.SUCCEEDED, redactor)

    def test_list_history_is_chronological(
        self, session: Session, redactor: SecretRedactor
    ) -> None:
        doc = doc_repo.create_document(session, document_input())
        for offset, stage in enumerate(["upload_validation", "type_routing", "ocr"]):
            ts = self.T0 + timedelta(seconds=offset)
            row = hist_repo.start_stage(session, doc.id, stage, clock=lambda ts=ts: ts)
            hist_repo.finish_stage(
                session, row.id, StageStatus.SUCCEEDED, redactor, clock=lambda ts=ts: ts
            )
        assert [h.stage for h in hist_repo.list_history(session, doc.id)] == [
            "upload_validation",
            "type_routing",
            "ocr",
        ]

    def test_db_rejects_failed_without_error(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with pytest.raises(IntegrityError, match="failure_requires_error"), session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO processing_history (document_id, stage, status, started_at, "
                    "finished_at) VALUES (:d, 'ocr', 'failed', now(), now())"
                ),
                {"d": doc.id},
            )
