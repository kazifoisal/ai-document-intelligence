"""Document endpoints: upload, list, inspect, correct, reprocess, delete."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbDep, SettingsDep, enforce_rate_limit, error
from app.api.schemas import (
    CorrectionResponse,
    DocumentListResponse,
    DocumentResponse,
    ExtractionDetailResponse,
    ExtractionResponse,
    HistoryResponse,
    IssueUpdateRequest,
    ManualCorrectionRequest,
    PageResponse,
    UploadResponse,
    ValidationIssueResponse,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import Document
from app.domain.enums import DocumentStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.extraction.validation_rules import ValidationContext
from app.ingestion.storage import safe_unlink, store_upload
from app.llm.gemini import build_provider
from app.pipeline.runner import (
    DocumentPipeline,
    PipelineDeps,
    build_prompt_input,
    store_and_validate,
)
from app.pipelines.image_pipeline import OcrEngine
from app.repositories import document_files as file_repo
from app.repositories import documents as doc_repo
from app.repositories import extractions as ext_repo
from app.repositories import pages as page_repo
from app.repositories import processing_history as hist_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.errors import InvalidStatusTransitionError, NotFoundError
from app.repositories.inputs import DocumentCreate, ExtractionCreate, Pagination
from app.worker.celery_app import celery_app

router = APIRouter(tags=["documents"])
logger = get_logger(__name__)

_UPLOAD_ERROR_STATUS = {
    ErrorCode.EMPTY_FILE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.FILE_TOO_LARGE: status.HTTP_413_CONTENT_TOO_LARGE,
    ErrorCode.UNSUPPORTED_FILE_TYPE: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
}


def _get_document(db: DbDep, document_id: uuid.UUID) -> Document:
    try:
        return doc_repo.get_document_or_raise(db, document_id)
    except NotFoundError as exc:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "document not found") from exc


def _pagination(settings: SettingsDep, limit: int | None, offset: int) -> Pagination:
    try:
        return Pagination.from_settings(settings, limit=limit, offset=offset)
    except ValueError as exc:
        raise error(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_pagination", str(exc)) from exc


def _enqueue(document_id: uuid.UUID) -> None:
    celery_app.send_task("documents.process", args=[str(document_id)])


def _dispatch_document(
    document_id: uuid.UUID, request: Request, db: Session, settings: Settings
) -> None:
    if settings.task_execution_mode != "inline":
        _enqueue(document_id)
        return
    pipeline = DocumentPipeline(
        PipelineDeps(
            settings=settings,
            session_factory=request.app.state.session_factory,
            redactor=request.app.state.redactor,
            ocr=OcrEngine(settings),
            embedder=request.app.state.embedder,
            provider=build_provider(settings),
        )
    )
    pipeline.run(document_id, enqueue_embeddings=None)
    db.expire_all()


@router.post(
    "/documents",
    response_model=UploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={400: {}, 413: {}, 415: {}, 429: {}, 503: {}},
)
def upload_document(
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    file: Annotated[UploadFile, File(description="PDF, PNG, JPEG, TIFF, XLSX, XLS or CSV")],
) -> UploadResponse:
    """Validate (magic bytes, size), store, register, and enqueue a document for processing."""
    enforce_rate_limit(
        request, response, "uploads", str(user.id), settings.rate_limit_upload_per_minute
    )
    try:
        stored = store_upload(file.file, file.filename, settings)
    except DocumentProcessingError as exc:
        raise error(_UPLOAD_ERROR_STATUS.get(exc.code, 400), exc.code.value, exc.message) from exc

    duplicates = [d.id for d in doc_repo.find_documents_by_sha256(db, stored.sha256)]
    document = doc_repo.create_document(
        db,
        DocumentCreate(
            original_filename=stored.original_filename,
            stored_path=str(stored.path),
            mime_type=stored.kind.mime_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
        ),
    )
    if (
        settings.max_db_file_store_bytes > 0
        and stored.size_bytes <= settings.max_db_file_store_bytes
    ):
        file_repo.upsert_document_file(db, document.id, stored.path.read_bytes())
    db.commit()  # the worker must see the row before the task runs
    try:
        _dispatch_document(document.id, request, db, settings)
    except (RedisError, OSError) as exc:
        doc_repo.update_document_status(
            db,
            document.id,
            DocumentStatus.FAILED,
            error_message=f"{ErrorCode.QUEUE_UNAVAILABLE.value}: could not enqueue processing task",
        )
        db.commit()
        raise error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ErrorCode.QUEUE_UNAVAILABLE.value,
            "document stored but the processing queue is unavailable; retry via /reprocess",
        ) from exc
    document = _get_document(db, document.id)
    response.headers["Location"] = f"/documents/{document.id}"
    logger.info(
        "document_uploaded",
        document_id=str(document.id),
        user_id=str(user.id),
        duplicates=len(duplicates),
    )
    return UploadResponse(
        document=DocumentResponse.model_validate(document), duplicate_of=duplicates
    )


@router.get("/documents", response_model=DocumentListResponse)
def list_documents(
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentListResponse:
    """List documents, newest first."""
    page = _pagination(settings, limit, offset)
    items = doc_repo.list_documents(db, page, status=status_filter)
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(d) for d in items],
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/documents/{document_id}", response_model=DocumentResponse)
def get_document(document_id: uuid.UUID, user: CurrentUser, db: DbDep) -> DocumentResponse:
    """Document metadata and status."""
    return DocumentResponse.model_validate(_get_document(db, document_id))


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep, settings: SettingsDep
) -> Response:
    """Delete a document, all derived rows (cascade), and the stored file."""
    document = _get_document(db, document_id)
    stored_path = document.stored_path
    doc_repo.delete_document(db, document_id)
    db.commit()
    safe_unlink(stored_path, settings.upload_dir)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=DocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def reprocess_document(
    request: Request,
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> DocumentResponse:
    """Re-queue a failed/completed/needs_review document (creates a new extraction version)."""
    _get_document(db, document_id)
    try:
        document = doc_repo.update_document_status(db, document_id, DocumentStatus.QUEUED)
    except InvalidStatusTransitionError as exc:
        raise error(status.HTTP_409_CONFLICT, "invalid_state", str(exc)) from exc
    db.commit()
    try:
        _dispatch_document(document_id, request, db, settings)
    except (RedisError, OSError) as exc:
        raise error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ErrorCode.QUEUE_UNAVAILABLE.value,
            "processing queue unavailable",
        ) from exc
    document = _get_document(db, document_id)
    return DocumentResponse.model_validate(document)


@router.get("/documents/{document_id}/pages", response_model=list[PageResponse])
def get_pages(
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PageResponse]:
    """Extracted page text (paginated)."""
    _get_document(db, document_id)
    rows = page_repo.get_pages(db, document_id, _pagination(settings, limit, offset))
    return [PageResponse.model_validate(p) for p in rows]


@router.get("/documents/{document_id}/extractions", response_model=list[ExtractionResponse])
def list_extractions(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep
) -> list[ExtractionResponse]:
    """All extraction versions (oldest first)."""
    _get_document(db, document_id)
    return [
        ExtractionResponse.model_validate(e) for e in ext_repo.list_extractions(db, document_id)
    ]


@router.get("/documents/{document_id}/extractions/latest", response_model=ExtractionDetailResponse)
def latest_extraction(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep
) -> ExtractionDetailResponse:
    """Latest extraction including the (redacted) raw LLM prompt and output."""
    _get_document(db, document_id)
    extraction = ext_repo.get_latest_extraction(db, document_id)
    if extraction is None:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "no extraction for this document yet")
    return ExtractionDetailResponse.model_validate(extraction)


@router.get(
    "/documents/{document_id}/extractions/{version}", response_model=ExtractionDetailResponse
)
def get_extraction_version(
    document_id: uuid.UUID, version: int, user: CurrentUser, db: DbDep
) -> ExtractionDetailResponse:
    """A specific extraction version."""
    _get_document(db, document_id)
    extraction = ext_repo.get_extraction_version(db, document_id, version)
    if extraction is None:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "extraction version not found")
    return ExtractionDetailResponse.model_validate(extraction)


@router.post(
    "/documents/{document_id}/extractions",
    response_model=CorrectionResponse,
    status_code=status.HTTP_201_CREATED,
)
def correct_extraction(
    request: Request,
    document_id: uuid.UUID,
    body: ManualCorrectionRequest,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> CorrectionResponse:
    """Store a manual correction as a new version, re-run validation, update status."""
    document = _get_document(db, document_id)
    if document.status not in (DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW):
        raise error(
            status.HTTP_409_CONFLICT,
            "invalid_state",
            f"corrections are allowed for completed/needs_review documents, not {document.status}",
        )
    try:
        extraction = ExtractionCreate.model_validate(
            {**body.model_dump(), "is_manual_correction": True, "corrected_by": user.username}
        )
    except ValueError as exc:
        raise error(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_extraction", str(exc)) from exc

    prompt_input = build_prompt_input(request.app.state.session_factory, document_id, settings)
    low_pages = page_repo.low_confidence_ocr_pages(
        db, document_id, settings.ocr_min_confidence_warning
    )
    final, info = store_and_validate(
        db,
        document_id,
        extraction,
        ValidationContext(
            source_text=prompt_input.text,
            today=datetime.now(UTC).date(),
            low_ocr_pages=low_pages,
        ),
        settings,
        request.app.state.redactor,
    )
    db.flush()
    latest = ext_repo.get_latest_extraction(db, document_id)
    assert latest is not None
    issues = issue_repo.list_issues(db, document_id, extraction_id=latest.id)
    logger.info(
        "manual_correction_saved",
        document_id=str(document_id),
        user_id=str(user.id),
        version=info["extraction_version"],
    )
    return CorrectionResponse(
        extraction=ExtractionResponse.model_validate(latest),
        document_status=final,
        issues=[ValidationIssueResponse.model_validate(i) for i in issues],
    )


@router.get(
    "/documents/{document_id}/validation-issues", response_model=list[ValidationIssueResponse]
)
def list_issues(
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    resolved: bool | None = None,
    latest_only: bool = True,
) -> list[ValidationIssueResponse]:
    """Validation issues (by default only those raised against the latest extraction)."""
    _get_document(db, document_id)
    extraction_id = None
    if latest_only:
        latest = ext_repo.get_latest_extraction(db, document_id)
        if latest is None:
            return []
        extraction_id = latest.id
    rows = issue_repo.list_issues(db, document_id, resolved=resolved, extraction_id=extraction_id)
    return [ValidationIssueResponse.model_validate(i) for i in rows]


@router.patch("/validation-issues/{issue_id}", response_model=ValidationIssueResponse)
def update_issue(
    issue_id: uuid.UUID, body: IssueUpdateRequest, user: CurrentUser, db: DbDep
) -> ValidationIssueResponse:
    """Mark an issue resolved / unresolved."""
    try:
        issue = issue_repo.set_issue_resolved(db, issue_id, body.resolved)
    except NotFoundError as exc:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "issue not found") from exc
    return ValidationIssueResponse.model_validate(issue)


@router.get("/documents/{document_id}/history", response_model=list[HistoryResponse])
def get_history(document_id: uuid.UUID, user: CurrentUser, db: DbDep) -> list[HistoryResponse]:
    """Stage-by-stage processing history (start, end, duration, result, errors)."""
    _get_document(db, document_id)
    return [HistoryResponse.model_validate(h) for h in hist_repo.list_history(db, document_id)]
