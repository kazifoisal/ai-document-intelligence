"""Versioned ``/api/v1/documents`` REST endpoints + live SSE progress/log streaming."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbDep, SettingsDep, enforce_rate_limit, error
from app.api.errors import error_responses
from app.api.schemas import (
    DocumentDetailResponse,
    DocumentFilteredListResponse,
    DocumentResponse,
    DocumentResultResponse,
    ExtractionDetailResponse,
    ExtractionResponse,
    HistoryResponse,
    MultiUploadResponse,
    PageResponse,
    PatchExtractionRequest,
    PatchResultResponse,
    ReprocessFailedResponse,
    ReprocessJobResponse,
    StageProgressResponse,
    UploadedJobItem,
    ValidationIssueResponse,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import Document
from app.domain.enums import DocumentStatus, StageStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.extraction.validation_rules import ValidationContext
from app.ingestion.storage import StoredUpload, safe_unlink, store_upload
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
from app.repositories.inputs import (
    DocumentCreate,
    ExtractionCreate,
    Pagination,
)
from app.worker.celery_app import celery_app

router = APIRouter(tags=["documents"])
logger = get_logger(__name__)

_PIPELINE_STAGE_ORDER = (
    "file_check",
    "text_extraction",
    "embedding",
    "llm_extraction",
    "validation",
)

_TERMINAL_STATUSES = {
    DocumentStatus.COMPLETED.value,
    DocumentStatus.NEEDS_REVIEW.value,
    DocumentStatus.FAILED.value,
}

_UPLOAD_ERROR_STATUS = {
    ErrorCode.EMPTY_FILE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.FILE_TOO_LARGE: status.HTTP_413_CONTENT_TOO_LARGE,
    ErrorCode.UNSUPPORTED_FILE_TYPE: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
}


def _owner_scope(user: CurrentUser) -> uuid.UUID | None:
    """Admins can access all workspace documents; regular users see only their own."""
    return None if user.is_admin else user.id


def _get_document(
    db: DbDep, document_id: uuid.UUID, user: CurrentUser | None = None
) -> Document:
    try:
        doc = doc_repo.get_document_or_raise(db, document_id)
    except NotFoundError as exc:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "document not found") from exc
    if user is not None and not user.is_admin and doc.owner_id != user.id:
        raise error(status.HTTP_404_NOT_FOUND, "not_found", "document not found")
    return doc


def _pagination(settings: SettingsDep, limit: int | None, offset: int) -> Pagination:
    try:
        return Pagination.from_settings(settings, limit=limit, offset=offset)
    except ValueError as exc:
        raise error(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_pagination", str(exc)) from exc


def _enqueue(document_id: uuid.UUID) -> str:
    result = celery_app.send_task("documents.process", args=[str(document_id)])
    return str(getattr(result, "id", "") or document_id)


def _run_inline_document(document_id: uuid.UUID, request: Request, settings: Settings) -> str:
    """Run the full pipeline inline using its own thread-safe DB sessions."""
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
    return f"inline-{uuid.uuid4().hex[:12]}"


def _dispatch_document(
    document_id: uuid.UUID, request: Request, db: Session, settings: Settings
) -> str:
    """Queue via Celery by default or execute inline in single-process serverless mode."""
    if settings.task_execution_mode != "inline":
        return _enqueue(document_id)
    job_id = _run_inline_document(document_id, request, settings)
    db.expire_all()
    return job_id


def _compute_stage_progress(
    doc: Document, history_rows: list[Any]
) -> tuple[int, bool, list[StageProgressResponse]]:
    latest_by_stage: dict[str, Any] = {}
    for row in history_rows:
        latest_by_stage[row.stage] = row
    is_dead_letter = "dead_letter" in latest_by_stage

    stages: list[StageProgressResponse] = []
    completed = 0
    for stage_name in _PIPELINE_STAGE_ORDER:
        row = latest_by_stage.get(stage_name)
        if row is None:
            stages.append(StageProgressResponse(stage=stage_name, status="pending"))
            continue
        if row.status == StageStatus.SUCCEEDED:
            completed += 1
        stages.append(
            StageProgressResponse(
                stage=row.stage,
                status=str(row.status),
                attempt=row.attempt,
                started_at=row.started_at,
                finished_at=row.finished_at,
                duration_ms=row.duration_ms,
                error=row.error,
                details=row.details or {},
            )
        )
    if is_dead_letter:
        dlq = latest_by_stage["dead_letter"]
        stages.append(
            StageProgressResponse(
                stage=dlq.stage,
                status=str(dlq.status),
                attempt=dlq.attempt,
                started_at=dlq.started_at,
                finished_at=dlq.finished_at,
                duration_ms=dlq.duration_ms,
                error=dlq.error,
                details=dlq.details or {},
            )
        )

    if doc.status in {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW}:
        pct = 100
    else:
        pct = int((completed / len(_PIPELINE_STAGE_ORDER)) * 100)
    return pct, is_dead_letter, stages


@router.post(
    "/documents",
    response_model=MultiUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=error_responses(400, 401, 413, 415, 422, 429, 503),
    summary="Upload one or more documents",
    description=(
        "Validate each uploaded file via magic bytes and size limits, sanitize filenames, "
        "persist safely with SHA-256 content addressing, and enqueue Celery processing jobs."
    ),
)
def upload_documents_v1(
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    files: Annotated[
        list[UploadFile],
        File(description="One or more PDF, PNG, JPEG, TIFF, XLSX, XLS, or CSV files"),
    ],
) -> MultiUploadResponse:
    """Validate and queue one or more uploaded documents, returning Celery job IDs immediately."""
    if not files:
        raise error(status.HTTP_400_BAD_REQUEST, ErrorCode.EMPTY_FILE.value, "no files provided")
    if len(files) > settings.max_upload_files_per_request:
        raise error(
            status.HTTP_400_BAD_REQUEST,
            "too_many_files",
            f"maximum {settings.max_upload_files_per_request} files allowed per request",
            details={"max_files": settings.max_upload_files_per_request},
        )

    enforce_rate_limit(
        request, response, "uploads", str(user.id), settings.rate_limit_upload_per_minute
    )

    jobs: list[UploadedJobItem] = []
    created_paths: list[Path] = []
    try:
        stored_items: list[StoredUpload] = []
        for upload in files:
            try:
                stored = store_upload(upload.file, upload.filename, settings)
            except DocumentProcessingError as exc:
                raise error(
                    _UPLOAD_ERROR_STATUS.get(exc.code, status.HTTP_400_BAD_REQUEST),
                    exc.code.value,
                    exc.message,
                ) from exc
            created_paths.append(stored.path)
            stored_items.append(stored)

        existing_by_sha = doc_repo.find_documents_by_sha256_batch(
            db, [item.sha256 for item in stored_items], owner_id=_owner_scope(user)
        )
        seen_in_batch: dict[str, list[uuid.UUID]] = {}
        pending: list[tuple[Document, list[uuid.UUID]]] = []
        for stored in stored_items:
            prior_db = existing_by_sha.get(stored.sha256, [])
            prior_batch = seen_in_batch.get(stored.sha256, [])
            duplicates = [*prior_db, *prior_batch]
            document = doc_repo.create_document(
                db,
                DocumentCreate(
                    owner_id=None if user.auth_method == "api_key" else user.id,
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
            seen_in_batch.setdefault(stored.sha256, []).append(document.id)
            pending.append((document, duplicates))
    except Exception:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise

    db.commit()

    if settings.task_execution_mode == "inline" and len(pending) > 1:
        max_workers = min(4, len(pending))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                (
                    document,
                    duplicates,
                    pool.submit(_run_inline_document, document.id, request, settings),
                )
                for document, duplicates in pending
            ]
            job_results = [
                (document, duplicates, fut.result()) for document, duplicates, fut in futures
            ]
        db.expire_all()
        for document, duplicates, job_id in job_results:
            refreshed = _get_document(db, document.id)
            jobs.append(
                UploadedJobItem(
                    job_id=job_id,
                    document=DocumentResponse.model_validate(refreshed),
                    duplicate_of=duplicates,
                )
            )
    else:
        for document, duplicates in pending:
            try:
                job_id = _dispatch_document(document.id, request, db, settings)
            except (RedisError, OSError) as exc:
                doc_repo.update_document_status(
                    db,
                    document.id,
                    DocumentStatus.FAILED,
                    error_message=(
                        f"{ErrorCode.QUEUE_UNAVAILABLE.value}: could not enqueue processing task"
                    ),
                )
                db.commit()
                raise error(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    ErrorCode.QUEUE_UNAVAILABLE.value,
                    "document stored but processing queue is unavailable; retry via /reprocess",
                    details={"document_id": str(document.id)},
                ) from exc
            refreshed = _get_document(db, document.id)
            jobs.append(
                UploadedJobItem(
                    job_id=job_id,
                    document=DocumentResponse.model_validate(refreshed),
                    duplicate_of=duplicates,
                )
            )

    if len(jobs) == 1:
        response.headers["Location"] = f"/api/v1/documents/{jobs[0].document.id}"
    logger.info(
        "documents_uploaded_v1",
        count=len(jobs),
        user_id=str(user.id),
    )
    return MultiUploadResponse(jobs=jobs, total_uploaded=len(jobs))


@router.get(
    "/documents",
    response_model=DocumentFilteredListResponse,
    responses=error_responses(401, 422, 429, 503),
    summary="List documents with pagination and filters",
    description=(
        "List uploaded documents sorted newest first, optionally filtering by status, "
        "supplier substring, invoice date range, invoice number, or min/max total."
    ),
)
def list_documents_v1(
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    supplier: Annotated[str | None, Query(max_length=255)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    invoice_number: Annotated[str | None, Query(max_length=128)] = None,
    min_total: Annotated[Decimal | None, Query()] = None,
    max_total: Annotated[Decimal | None, Query()] = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentFilteredListResponse:
    """List documents with optional extraction/metadata filters and total count."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_date_range",
            "date_from must not be after date_to",
        )
    if min_total is not None and max_total is not None and min_total > max_total:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_total_range",
            "min_total must not exceed max_total",
        )

    page = _pagination(settings, limit, offset)
    items, total = doc_repo.list_documents_filtered(
        db,
        page,
        owner_id=_owner_scope(user),
        status=status_filter,
        supplier=supplier,
        date_from=date_from,
        date_to=date_to,
        invoice_number=invoice_number,
        min_total=min_total,
        max_total=max_total,
    )
    return DocumentFilteredListResponse(
        items=[DocumentResponse.model_validate(d) for d in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/documents/reprocess-failed",
    response_model=ReprocessFailedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=error_responses(401, 422, 429, 503),
    summary="Reprocess failed documents",
    description="Re-queue all failed documents (up to the configured limit) for fresh processing.",
)
def reprocess_failed_documents_v1(
    request: Request,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> ReprocessFailedResponse:
    """Transition failed documents back to queued and dispatch Celery processing tasks."""
    cap = limit if limit is not None else settings.reprocess_failed_default_limit
    if cap > settings.db_list_max_limit:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_pagination",
            f"limit {cap} exceeds DB_LIST_MAX_LIMIT={settings.db_list_max_limit}",
        )
    requeued_docs = list(
        doc_repo.bulk_requeue_failed_documents(db, cap, owner_id=_owner_scope(user))
    )
    db.commit()

    results: list[ReprocessJobResponse] = []
    for doc in requeued_docs:
        try:
            job_id = _dispatch_document(doc.id, request, db, settings)
        except (RedisError, OSError) as exc:
            raise error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                ErrorCode.QUEUE_UNAVAILABLE.value,
                "processing queue unavailable while requeuing failed documents",
            ) from exc
        refreshed = _get_document(db, doc.id)
        results.append(
            ReprocessJobResponse(document=DocumentResponse.model_validate(refreshed), job_id=job_id)
        )
    return ReprocessFailedResponse(requeued=results, total_requeued=len(results))


@router.get(
    "/documents/{document_id}",
    response_model=DocumentDetailResponse,
    responses=error_responses(401, 404, 429, 503),
    summary="Get document status and per-stage progress",
    description="Return metadata, current status, percentage progress, and stage breakdown.",
)
def get_document_v1(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep
) -> DocumentDetailResponse:
    """Return document metadata, lifecycle status, dead-letter state, and per-stage progress."""
    doc = _get_document(db, document_id, user)
    history = list(hist_repo.list_history(db, document_id))
    pct, is_dlq, stages = _compute_stage_progress(doc, history)
    base = DocumentResponse.model_validate(doc)
    return DocumentDetailResponse(
        **base.model_dump(),
        progress_percent=pct,
        is_dead_letter=is_dlq,
        stages=stages,
    )


@router.get(
    "/documents/{document_id}/result",
    response_model=DocumentResultResponse,
    responses=error_responses(401, 404, 422, 429, 503),
    summary="Get extraction result, validation issues, and page text",
    description=(
        "Return the latest structured extraction, validation issues against that extraction "
        "(or document), and paginated extracted page text."
    ),
)
def get_document_result_v1(
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    pages_limit: Annotated[int | None, Query(ge=1)] = None,
    pages_offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentResultResponse:
    """Return consolidated extraction, validation issues, and extracted pages for a document."""
    doc = _get_document(db, document_id, user)
    latest = ext_repo.get_latest_extraction(db, document_id)
    issues = issue_repo.list_issues(
        db, document_id, extraction_id=latest.id if latest is not None else None
    )
    pages_page = _pagination(settings, pages_limit, pages_offset)
    pages = page_repo.get_pages(db, document_id, pages_page)
    total_pages = page_repo.count_pages(db, document_id)
    return DocumentResultResponse(
        document=DocumentResponse.model_validate(doc),
        extraction=ExtractionDetailResponse.model_validate(latest) if latest is not None else None,
        validation_issues=[ValidationIssueResponse.model_validate(i) for i in issues],
        pages=[PageResponse.model_validate(p) for p in pages],
        total_pages=total_pages,
    )


@router.get(
    "/documents/{document_id}/history",
    response_model=list[HistoryResponse],
    responses=error_responses(401, 404, 429, 503),
    summary="Get full processing history timeline",
    description="Return chronological stage-by-stage start, finish, duration, and error records.",
)
def get_document_history_v1(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep
) -> list[HistoryResponse]:
    """Return chronological stage-by-stage execution history for one document."""
    _get_document(db, document_id, user)
    return [HistoryResponse.model_validate(h) for h in hist_repo.list_history(db, document_id)]


def _merge_patch_into_extraction(
    latest: Any | None,
    body: PatchExtractionRequest,
    username: str,
) -> ExtractionCreate:
    fields = (
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "subtotal",
        "tax",
        "total",
        "currency",
    )
    patch_set = body.model_fields_set
    data: dict[str, Any] = {}
    conf: dict[str, Any] = {}
    old_conf = dict(latest.field_confidences) if latest is not None else {}

    for name in fields:
        if name in patch_set:
            val = getattr(body, name)
            data[name] = val
            if body.field_confidences and name in body.field_confidences:
                conf[name] = body.field_confidences[name].model_dump()
            elif val is None:
                conf[name] = {
                    "confidence": 0.0,
                    "reason": body.correction_note or f"cleared manually by {username}",
                }
            else:
                conf[name] = {
                    "confidence": 1.0,
                    "reason": body.correction_note or f"manually verified by {username}",
                }
        else:
            data[name] = getattr(latest, name) if latest is not None else None
            if body.field_confidences and name in body.field_confidences:
                conf[name] = body.field_confidences[name].model_dump()
            elif name in old_conf:
                conf[name] = old_conf[name]
            else:
                conf[name] = {
                    "confidence": 0.0 if data[name] is None else 1.0,
                    "reason": "no prior value recorded" if data[name] is None else None,
                }

    if "line_items" in patch_set and body.line_items is not None:
        data["line_items"] = [item.model_dump() for item in body.line_items]
        if body.field_confidences and "line_items" in body.field_confidences:
            conf["line_items"] = body.field_confidences["line_items"].model_dump()
        elif data["line_items"]:
            conf["line_items"] = {
                "confidence": 1.0,
                "reason": body.correction_note or f"manually verified by {username}",
            }
        else:
            conf["line_items"] = {
                "confidence": 0.0,
                "reason": body.correction_note or f"line items cleared by {username}",
            }
    else:
        data["line_items"] = list(latest.line_items) if latest is not None else []
        if body.field_confidences and "line_items" in body.field_confidences:
            conf["line_items"] = body.field_confidences["line_items"].model_dump()
        elif "line_items" in old_conf:
            conf["line_items"] = old_conf["line_items"]
        else:
            conf["line_items"] = {
                "confidence": 0.0 if not data["line_items"] else 1.0,
                "reason": "no line items recorded" if not data["line_items"] else None,
            }

    return ExtractionCreate.model_validate(
        {
            **data,
            "field_confidences": conf,
            "is_manual_correction": True,
            "corrected_by": username,
        }
    )


@router.patch(
    "/documents/{document_id}/result",
    response_model=PatchResultResponse,
    responses=error_responses(401, 404, 409, 422, 429, 503),
    summary="Apply manual correction and revalidate",
    description=(
        "Apply partial or full manual corrections as a new versioned extraction, "
        "re-run validation rules, update document status, and record who corrected it and when."
    ),
)
def patch_document_result_v1(
    request: Request,
    document_id: uuid.UUID,
    body: PatchExtractionRequest,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> PatchResultResponse:
    """Save a manual correction as version N+1, revalidate, and return updated status/issues."""
    document = _get_document(db, document_id, user)
    if document.status not in (DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW):
        raise error(
            status.HTTP_409_CONFLICT,
            "invalid_state",
            f"corrections are allowed for completed/needs_review documents, not {document.status}",
        )
    latest_before = ext_repo.get_latest_extraction(db, document_id)
    try:
        extraction = _merge_patch_into_extraction(latest_before, body, user.username)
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
    latest_after = ext_repo.get_latest_extraction(db, document_id)
    assert latest_after is not None
    issues = issue_repo.list_issues(db, document_id, extraction_id=latest_after.id)
    logger.info(
        "manual_correction_saved_v1",
        document_id=str(document_id),
        user=user.username,
        version=info["extraction_version"],
    )
    return PatchResultResponse(
        extraction=ExtractionResponse.model_validate(latest_after),
        document_status=final,
        issues=[ValidationIssueResponse.model_validate(i) for i in issues],
        corrected_by=latest_after.corrected_by or user.username,
        corrected_at=latest_after.created_at,
    )


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=ReprocessJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=error_responses(401, 404, 409, 429, 503),
    summary="Reprocess one document",
    description="Re-queue a completed, needs_review, or failed document for fresh extraction.",
)
def reprocess_document_v1(
    request: Request,
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> ReprocessJobResponse:
    """Re-queue a single document and return its new Celery job ID."""
    _get_document(db, document_id, user)
    try:
        document = doc_repo.update_document_status(db, document_id, DocumentStatus.QUEUED)
    except InvalidStatusTransitionError as exc:
        raise error(status.HTTP_409_CONFLICT, "invalid_state", str(exc)) from exc
    db.commit()
    try:
        job_id = _dispatch_document(document_id, request, db, settings)
    except (RedisError, OSError) as exc:
        raise error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            ErrorCode.QUEUE_UNAVAILABLE.value,
            "processing queue unavailable",
        ) from exc
    document = _get_document(db, document_id)
    return ReprocessJobResponse(document=DocumentResponse.model_validate(document), job_id=job_id)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 404, 429, 503),
    summary="Delete a document",
    description="Delete a document, all cascading DB records, and the stored uploaded file.",
)
def delete_document_v1(
    document_id: uuid.UUID, user: CurrentUser, db: DbDep, settings: SettingsDep
) -> Response:
    """Delete a document and its stored file."""
    document = _get_document(db, document_id, user)
    stored_path = document.stored_path
    doc_repo.delete_document(db, document_id)
    db.commit()
    safe_unlink(stored_path, settings.upload_dir)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/documents/{document_id}/file",
    responses=error_responses(401, 404, 429, 503),
    summary="Stream original uploaded document file for preview",
    description=(
        "Serve the originally uploaded PDF, image, or spreadsheet bytes inline with "
        "`X-Content-Type-Options: nosniff` for split-view inspection or download."
    ),
)
def get_document_file_v1(
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> Response:
    """Serve the safely stored original file for inline preview or download."""
    document = _get_document(db, document_id, user)
    upload_root = settings.upload_dir.resolve()
    stored = Path(document.stored_path).resolve()
    if stored.is_relative_to(upload_root) and stored.is_file():
        return FileResponse(
            path=stored,
            media_type=document.mime_type,
            filename=document.original_filename,
            content_disposition_type="inline",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=3600",
            },
        )
    blob = file_repo.get_document_file_bytes(db, document.id)
    if blob is not None:
        safe_name = document.original_filename.replace('"', "_")
        return Response(
            content=blob,
            media_type=document.mime_type,
            headers={
                "Content-Disposition": f'inline; filename="{safe_name}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=3600",
            },
        )
    raise error(
        status.HTTP_404_NOT_FOUND,
        ErrorCode.FILE_MISSING.value,
        "stored document file not found",
    )


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get(
    "/documents/{document_id}/events",
    responses=error_responses(401, 404, 429, 503),
    summary="Live SSE progress and stage log stream",
    description=(
        "Server-Sent Events (`text/event-stream`) streaming per-stage log records and "
        "progress updates for a document until it reaches a terminal state or timeout."
    ),
)
async def stream_document_events_v1(
    request: Request,
    response: Response,
    document_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
) -> StreamingResponse:
    """Stream Server-Sent Events (stage, progress, complete) for one document."""
    enforce_rate_limit(request, response, "sse", str(user.id), settings.rate_limit_sse_per_minute)
    _get_document(db, document_id, user)
    session_factory = request.app.state.session_factory
    poll_interval = settings.sse_poll_interval_seconds
    max_duration = settings.sse_max_duration_seconds

    async def event_generator() -> AsyncIterator[str]:
        seen_signatures: dict[uuid.UUID, tuple[str, str | None]] = {}
        last_status: str | None = None
        started = time.monotonic()

        while True:
            if await request.is_disconnected():
                break
            with session_factory() as session:
                doc = doc_repo.get_document(session, document_id)
                if doc is None:
                    yield _format_sse(
                        "error", {"code": "not_found", "document_id": str(document_id)}
                    )
                    break
                rows = list(hist_repo.list_history(session, document_id))
                pct, is_dlq, stages = _compute_stage_progress(doc, rows)

                for row in rows:
                    finished = row.finished_at.isoformat() if row.finished_at else None
                    sig = (str(row.status), finished)
                    if seen_signatures.get(row.id) != sig:
                        seen_signatures[row.id] = sig
                        yield _format_sse(
                            "stage",
                            {
                                "document_id": str(document_id),
                                "history_id": str(row.id),
                                "stage": row.stage,
                                "status": str(row.status),
                                "attempt": row.attempt,
                                "duration_ms": row.duration_ms,
                                "error": row.error,
                                "details": row.details or {},
                            },
                        )

                cur_status = str(doc.status)
                if cur_status != last_status:
                    last_status = cur_status
                    yield _format_sse(
                        "progress",
                        {
                            "document_id": str(document_id),
                            "status": cur_status,
                            "progress_percent": pct,
                            "is_dead_letter": is_dlq,
                            "stages": [s.model_dump(mode="json") for s in stages],
                        },
                    )

                if cur_status in _TERMINAL_STATUSES:
                    yield _format_sse(
                        "complete",
                        {
                            "document_id": str(document_id),
                            "status": cur_status,
                            "progress_percent": pct,
                            "is_dead_letter": is_dlq,
                            "error_message": doc.error_message,
                        },
                    )
                    break

            if time.monotonic() - started >= max_duration:
                yield _format_sse(
                    "timeout",
                    {"document_id": str(document_id), "status": last_status or "unknown"},
                )
                break
            await asyncio.sleep(poll_interval)

    stream_headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    for hdr in ("X-RateLimit-Limit", "X-RateLimit-Remaining"):
        if hdr in response.headers:
            stream_headers[hdr] = response.headers[hdr]
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=stream_headers,
    )
