"""Aggregate repository metrics queried cleanly from PostgreSQL."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentPage, Extraction, ProcessingHistory, ValidationIssue
from app.domain.enums import DocumentStatus, StageStatus


@dataclass(frozen=True, slots=True)
class StageMetricSummary:
    """Aggregated stage counts and durations across processed documents."""

    stage: str
    runs: int
    succeeded: int
    failed: int
    retrying: int
    avg_duration_ms: float | None
    p95_duration_ms: float | None


@dataclass(frozen=True, slots=True)
class RuleIssueSummary:
    """Validation issue counts grouped by rule code."""

    rule_code: str
    total: int
    unresolved: int


@dataclass(frozen=True, slots=True)
class SystemMetricsSnapshot:
    """Snapshot returned by ``GET /api/v1/metrics``."""

    documents_total: int
    documents_by_status: dict[str, int]
    dead_letter_documents: int
    total_pages: int
    total_extractions: int
    manual_corrections: int
    stages: list[StageMetricSummary]
    validation_issues: list[RuleIssueSummary]


def collect_metrics(session: Session) -> SystemMetricsSnapshot:
    """Collect real operational metrics from PostgreSQL tables."""
    status_counts = {s.value: 0 for s in DocumentStatus}
    for status_val, cnt in session.execute(
        select(Document.status, func.count(Document.id)).group_by(Document.status)
    ):
        status_counts[str(status_val)] = int(cnt)
    documents_total = sum(status_counts.values())

    dead_letter_documents = int(
        session.scalar(
            select(func.count(func.distinct(ProcessingHistory.document_id))).where(
                ProcessingHistory.stage == "dead_letter"
            )
        )
        or 0
    )
    total_pages = int(session.scalar(select(func.count(DocumentPage.id))) or 0)
    total_extractions = int(session.scalar(select(func.count(Extraction.id))) or 0)
    manual_corrections = int(
        session.scalar(
            select(func.count(Extraction.id)).where(Extraction.is_manual_correction.is_(True))
        )
        or 0
    )

    stage_stmt = select(
        ProcessingHistory.stage,
        func.count(ProcessingHistory.id).label("runs"),
        func.sum(
            case((ProcessingHistory.status == StageStatus.SUCCEEDED, 1), else_=0)
        ).label("succeeded"),
        func.sum(
            case((ProcessingHistory.status == StageStatus.FAILED, 1), else_=0)
        ).label("failed"),
        func.sum(
            case((ProcessingHistory.status == StageStatus.RETRYING, 1), else_=0)
        ).label("retrying"),
        func.avg(ProcessingHistory.duration_ms).label("avg_ms"),
        func.percentile_cont(0.95)
        .within_group(ProcessingHistory.duration_ms)
        .label("p95_ms"),
    ).group_by(ProcessingHistory.stage).order_by(ProcessingHistory.stage)

    stages = [
        StageMetricSummary(
            stage=str(row.stage),
            runs=int(row.runs or 0),
            succeeded=int(row.succeeded or 0),
            failed=int(row.failed or 0),
            retrying=int(row.retrying or 0),
            avg_duration_ms=round(float(row.avg_ms), 2) if row.avg_ms is not None else None,
            p95_duration_ms=round(float(row.p95_ms), 2) if row.p95_ms is not None else None,
        )
        for row in session.execute(stage_stmt)
    ]

    issue_stmt = select(
        ValidationIssue.rule_code,
        func.count(ValidationIssue.id).label("total"),
        func.sum(case((ValidationIssue.resolved.is_(False), 1), else_=0)).label("unresolved"),
    ).group_by(ValidationIssue.rule_code).order_by(ValidationIssue.rule_code)

    validation_issues = [
        RuleIssueSummary(
            rule_code=str(row.rule_code),
            total=int(row.total or 0),
            unresolved=int(row.unresolved or 0),
        )
        for row in session.execute(issue_stmt)
    ]

    return SystemMetricsSnapshot(
        documents_total=documents_total,
        documents_by_status=status_counts,
        dead_letter_documents=dead_letter_documents,
        total_pages=total_pages,
        total_extractions=total_extractions,
        manual_corrections=manual_corrections,
        stages=stages,
        validation_issues=validation_issues,
    )
