"""Pydantic response/request schemas for the HTTP API."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import DocumentStatus, ExtractionMethod, IssueSeverity, StageStatus
from app.domain.money import DecimalAmount
from app.repositories.inputs import FieldConfidence, LineItem


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class RegisterRequest(BaseModel):
    """Self-service user signup payload."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(
        min_length=3,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.@-]{3,64}$",
        description="3-64 characters: letters, digits, _, ., @, -",
    )
    email: str = Field(
        min_length=5,
        max_length=255,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="Valid email address",
    )
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)


class UserResponse(_ORM):
    id: uuid.UUID
    username: str
    email: str | None = None
    full_name: str | None = None
    role: str = "user"
    is_active: bool
    created_at: datetime


class DocumentResponse(_ORM):
    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    page_count: int | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class UploadResponse(BaseModel):
    document: DocumentResponse
    duplicate_of: list[uuid.UUID] = Field(
        description="Earlier documents with byte-identical content (same sha256)"
    )


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    limit: int
    offset: int


class PageResponse(_ORM):
    page_number: int
    extraction_method: ExtractionMethod
    ocr_confidence: float | None
    extracted_text: str


class ExtractionResponse(_ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    version: int
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    line_items: list[dict[str, Any]]
    field_confidences: dict[str, Any]
    is_manual_correction: bool
    corrected_by: str | None
    created_at: datetime


class ExtractionDetailResponse(ExtractionResponse):
    raw_llm_prompt: str | None = Field(description="Secret-redacted before storage")
    raw_llm_output: str | None = Field(description="Secret-redacted before storage")


class ManualCorrectionRequest(BaseModel):
    """A reviewer's corrected values. Same honesty contract: null fields need a reason."""

    model_config = ConfigDict(extra="forbid")

    invoice_number: str | None = None
    invoice_date: date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: DecimalAmount = None
    tax: DecimalAmount = None
    total: DecimalAmount = None
    currency: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    field_confidences: dict[str, FieldConfidence]


class CorrectionResponse(BaseModel):
    extraction: ExtractionResponse
    document_status: DocumentStatus
    issues: list[ValidationIssueResponse]


class ValidationIssueResponse(_ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    extraction_id: uuid.UUID | None
    rule_code: str
    severity: IssueSeverity
    field: str | None
    message: str
    resolved: bool
    created_at: datetime


class IssueUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolved: bool


class HistoryResponse(_ORM):
    id: uuid.UUID
    stage: str
    status: StageStatus
    attempt: int
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    error: str | None
    details: dict[str, Any]


class SearchHitResponse(BaseModel):
    document_id: uuid.UUID
    chunk_index: int
    page_number: int | None
    score: float = Field(description="Weighted RRF score (see docs/ARCHITECTURE.md)")
    semantic_score: float | None = Field(description="Raw cosine similarity")
    keyword_score: float | None = Field(description="Raw ts_rank")
    semantic_rank: int | None = Field(default=None, description="1-based rank in semantic results")
    keyword_rank: int | None = Field(default=None, description="1-based rank in keyword results")
    snippet: str = Field(default="", description="HTML-escaped highlighted excerpt")
    chunk_text: str


class SearchResponse(BaseModel):
    query: str
    mode: str
    top_k: int
    semantic_weight: float
    keyword_weight: float
    rrf_k: int = Field(default=60, description="Reciprocal Rank Fusion constant k")
    hits: list[SearchHitResponse]


class UploadedJobItem(BaseModel):
    """Single uploaded document and its queued Celery job identifier."""

    job_id: str
    document: DocumentResponse
    duplicate_of: list[uuid.UUID] = Field(default_factory=list)


class MultiUploadResponse(BaseModel):
    """Response for multi-file ``POST /api/v1/documents`` returning job IDs immediately."""

    jobs: list[UploadedJobItem]
    total_uploaded: int

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "jobs": [
                    {
                        "job_id": "5b1f09a0-8f3c-4f84-b1c2-3d1d9f94e12a",
                        "document": {
                            "id": "9f8c2a1b-4d7e-6032-91a0-112233445566",
                            "original_filename": "invoice_01.pdf",
                            "mime_type": "application/pdf",
                            "size_bytes": 48210,
                            "sha256": "a" * 64,
                            "status": "queued",
                            "page_count": None,
                            "error_message": None,
                            "created_at": "2026-12-04T00:00:00Z",
                            "updated_at": "2026-12-04T00:00:00Z",
                        },
                        "duplicate_of": [],
                    }
                ],
                "total_uploaded": 1,
            }
        }
    )


class StageProgressResponse(BaseModel):
    """Latest observed status for one pipeline stage of a document."""

    stage: str
    status: str
    attempt: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    error: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class DocumentDetailResponse(DocumentResponse):
    """Document metadata, lifecycle status, dead-letter state, and per-stage progress."""

    progress_percent: int = Field(ge=0, le=100)
    is_dead_letter: bool = False
    stages: list[StageProgressResponse] = Field(default_factory=list)


class DocumentFilteredListResponse(BaseModel):
    """Paginated filtered list of documents returned by ``GET /api/v1/documents``."""

    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class DocumentResultResponse(BaseModel):
    """Consolidated result payload: document metadata, extraction, validation issues, and pages."""

    document: DocumentResponse
    extraction: ExtractionDetailResponse | None
    validation_issues: list[ValidationIssueResponse]
    pages: list[PageResponse]
    total_pages: int


class PatchExtractionRequest(BaseModel):
    """Partial or full manual correction applied to the latest extraction (revalidates)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "total": "119.00",
                "invoice_date": "2026-11-15",
                "correction_note": "Verified against signed PDF page 1",
            }
        },
    )

    invoice_number: str | None = None
    invoice_date: date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: DecimalAmount = None
    tax: DecimalAmount = None
    total: DecimalAmount = None
    currency: str | None = None
    line_items: list[LineItem] | None = None
    field_confidences: dict[str, FieldConfidence] | None = None
    correction_note: str | None = Field(default=None, max_length=500)


class PatchResultResponse(BaseModel):
    """Versioned manual correction result with refreshed validation issues and status."""

    extraction: ExtractionResponse
    document_status: DocumentStatus
    issues: list[ValidationIssueResponse]
    corrected_by: str
    corrected_at: datetime


class ReprocessJobResponse(BaseModel):
    """Single-document reprocess response with new Celery job ID."""

    document: DocumentResponse
    job_id: str


class ReprocessFailedResponse(BaseModel):
    """Bulk failed-document reprocess response."""

    requeued: list[ReprocessJobResponse]
    total_requeued: int


class StageMetricResponse(BaseModel):
    """Aggregated stage execution counts and latency stats."""

    stage: str
    runs: int
    succeeded: int
    failed: int
    retrying: int
    avg_duration_ms: float | None = None
    p95_duration_ms: float | None = None


class RuleIssueCountResponse(BaseModel):
    """Validation rule issue frequency summary."""

    rule_code: str
    total: int
    unresolved: int


class MetricsResponse(BaseModel):
    """System-wide PostgreSQL processing metrics."""

    documents_total: int
    documents_by_status: dict[str, int]
    dead_letter_documents: int
    total_pages: int
    total_extractions: int
    manual_corrections: int
    stages: list[StageMetricResponse]
    validation_issues: list[RuleIssueCountResponse]


class QueueStatsResponse(BaseModel):
    """Live Redis broker queue depths, dead-letter count, and Celery worker task counts."""

    broker_ok: bool
    queued_tasks: int
    dead_letter_tasks: int
    dead_letter_queue_name: str
    active_tasks: int
    reserved_tasks: int
    scheduled_tasks: int
    workers_online: int
    workers: list[str]
    error: str | None = None


class RuntimeConfigResponse(BaseModel):
    """Sanitized non-secret active runtime configuration."""

    app_name: str
    app_version: str
    app_env: str
    debug: bool
    log_level: str
    log_format: str
    api_port: int
    api_key_configured: bool
    gemini_configured: bool
    llm_provider: str
    gemini_model: str
    gemini_use_vertexai: bool
    settings: dict[str, Any]



CorrectionResponse.model_rebuild()
