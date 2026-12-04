"""Document processing pipeline: file check -> text extraction (+OCR) -> embedding ->
LLM extraction -> validation -> final status.

Each stage commits its own work, so a crash leaves a consistent, inspectable
partial state, and a retried task can resume (writes are idempotent upserts).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.redaction import SecretRedactor
from app.domain.enums import DocumentStatus, ExtractionMethod, IssueSeverity, StageStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.extraction.llm_extraction import (
    PROMPT_VERSION,
    extract_document_invoices,
)
from app.extraction.providers import LLMProvider
from app.extraction.schemas import (
    AttemptRecord,
    DocumentExtractionResult,
    ExtractionFailedError,
    PageText,
    PromptInput,
)
from app.extraction.spreadsheet_extractor import extract_spreadsheet
from app.pipeline.stages import StageRecorder, describe_unexpected
from app.pipelines.file_router import KINDS_BY_MIME, FileCategory, FileKind, route_file
from app.pipelines.image_pipeline import OcrEngine, count_frames, iter_image_page_batches
from app.pipelines.pdf_pipeline import PdfProgress, iter_pdf_page_batches, open_pdf
from app.pipelines.spreadsheet_pipeline import SheetPage, iter_spreadsheet_pages
from app.processing.chunking import chunk_text
from app.processing.embeddings import Embedder
from app.repositories import document_files as file_repo
from app.repositories import documents as doc_repo
from app.repositories import embeddings as emb_repo
from app.repositories import extractions as ext_repo
from app.repositories import pages as page_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.inputs import (
    EmbeddingCreate,
    ExtractionCreate,
    PageCreate,
    ValidationIssueCreate,
)
from app.repositories.processing_history import Clock, utc_now
from app.validation import ValidationContext, needs_review, validate_extraction

logger = get_logger(__name__)


@dataclass
class PipelineDeps:
    """Everything the pipeline needs; real implementations in production, fakes in tests."""

    settings: Settings
    session_factory: sessionmaker[Session]
    redactor: SecretRedactor
    ocr: OcrEngine
    embedder: Embedder
    provider: LLMProvider
    clock: Clock = utc_now
    sleep: Callable[[float], None] = time.sleep


@dataclass
class _TextStats:
    pages: int = 0
    digital: int = 0
    ocr: int = 0
    spreadsheet: int = 0
    chars: int = 0
    ocr_confidences: list[float] = field(default_factory=list)
    low_ocr_pages: list[int] = field(default_factory=list)
    truncated_sheets: list[str] = field(default_factory=list)
    sheets: list[SheetPage] = field(default_factory=list)

    def add(self, page: PageCreate, threshold: float) -> None:
        self.pages += 1
        self.chars += len(page.extracted_text.strip())
        if page.extraction_method is ExtractionMethod.DIGITAL:
            self.digital += 1
        elif page.extraction_method is ExtractionMethod.OCR:
            self.ocr += 1
            if page.ocr_confidence is not None:
                self.ocr_confidences.append(page.ocr_confidence)
                if page.ocr_confidence < threshold:
                    self.low_ocr_pages.append(page.page_number)
        else:
            self.spreadsheet += 1

    def summary(self) -> dict[str, Any]:
        avg = (
            round(sum(self.ocr_confidences) / len(self.ocr_confidences), 4)
            if self.ocr_confidences
            else None
        )
        return {
            "pages": self.pages,
            "digital_pages": self.digital,
            "ocr_pages": self.ocr,
            "spreadsheet_pages": self.spreadsheet,
            "extracted_chars": self.chars,
            "avg_ocr_confidence": avg,
            "low_ocr_confidence_pages": self.low_ocr_pages[:50],
            "truncated_sheets": self.truncated_sheets,
        }


class DocumentPipeline:
    """Runs all stages for one document."""

    def __init__(self, deps: PipelineDeps) -> None:
        self.deps = deps
        self.settings = deps.settings
        self.sf = deps.session_factory
        self.recorder = StageRecorder(deps.session_factory, deps.redactor, deps.clock)

    # ------------------------------------------------------------------ entry
    def run(
        self,
        document_id: uuid.UUID,
        *,
        enqueue_embeddings: Callable[[uuid.UUID], Any] | None = None,
    ) -> DocumentStatus | None:
        """Process a document. Returns the final status, or None if it does not exist.

        When ``enqueue_embeddings`` is supplied, chunk embedding is deferred until
        after extraction and triggered via that callback. Passing ``None`` keeps
        inline embedding inside this call (for synchronous single-call tests).

        Raises:
            OperationalError: database unavailable (the Celery task retries).
        """
        claimed = self._claim(document_id)
        if claimed is None:
            return None
        if isinstance(claimed, DocumentStatus):
            return claimed
        path, mime = claimed
        started = time.perf_counter()
        try:
            kind = self._file_check(document_id, path, mime)
            stats = self._extract_text(document_id, path, kind)
            if enqueue_embeddings is None:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    embed_future = pool.submit(self._embed, document_id)
                    try:
                        result = self._llm_extract(document_id, stats)
                    finally:
                        # Ensure chunk embeddings finish cleanly even if LLM extraction fails.
                        embed_future.result()
            else:
                result = self._llm_extract(document_id, stats)
            final = self._validate_and_store(document_id, result, stats)
        except DocumentProcessingError as exc:
            return self._fail(document_id, exc.as_error_text())
        except ExtractionFailedError as exc:
            if enqueue_embeddings is not None:
                self._try_enqueue_embeddings(document_id, enqueue_embeddings)
            return self._fail(document_id, f"{exc.code.value}: {exc.message}")
        except OperationalError:
            raise
        except Exception as exc:  # noqa: BLE001 - mark failed with a typed reason, never crash silently
            logger.error(
                "pipeline_internal_error",
                document_id=str(document_id),
                error=describe_unexpected(exc),
            )
            return self._fail(document_id, describe_unexpected(exc))

        if enqueue_embeddings is not None:
            self._try_enqueue_embeddings(document_id, enqueue_embeddings)

        logger.info(
            "pipeline_finished",
            document_id=str(document_id),
            status=final.value,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return final

    def embed_document(self, document_id: uuid.UUID) -> int:
        """Generate and store chunk embeddings for an extracted document."""
        with self.sf() as session:
            doc = doc_repo.get_document(session, document_id)
            if doc is None:
                logger.warning("embed_document_missing", document_id=str(document_id))
                return 0
        count = self._embed(document_id)
        logger.info("embed_document_finished", document_id=str(document_id), chunks=count)
        return count

    def _try_enqueue_embeddings(
        self,
        document_id: uuid.UUID,
        enqueue_embeddings: Callable[[uuid.UUID], Any],
    ) -> None:
        try:
            enqueue_embeddings(document_id)
        except Exception as exc:  # noqa: BLE001 - never fail completed extraction on queue error
            logger.warning(
                "embedding_enqueue_failed",
                document_id=str(document_id),
                error=describe_unexpected(exc),
            )

    # ------------------------------------------------------------------ stages
    def _claim(self, document_id: uuid.UUID) -> tuple[Path, str] | DocumentStatus | None:
        with self.sf() as session, session.begin():
            doc = doc_repo.get_document(session, document_id)
            if doc is None:
                logger.warning("pipeline_document_missing", document_id=str(document_id))
                return None
            status = DocumentStatus(doc.status)
            if status is DocumentStatus.QUEUED:
                doc_repo.update_document_status(session, document_id, DocumentStatus.PROCESSING)
            elif status is DocumentStatus.PROCESSING:
                logger.warning("pipeline_resuming", document_id=str(document_id))
            else:
                logger.info("pipeline_skipped", document_id=str(document_id), status=status.value)
                return status
            return Path(doc.stored_path), doc.mime_type

    def _fail(self, document_id: uuid.UUID, error: str) -> DocumentStatus:
        safe = self.deps.redactor.redact(error) or ErrorCode.INTERNAL_ERROR.value
        with self.sf() as session, session.begin():
            doc_repo.update_document_status(
                session, document_id, DocumentStatus.FAILED, error_message=safe
            )
        logger.warning("pipeline_failed", document_id=str(document_id), error=safe)
        return DocumentStatus.FAILED

    def _file_check(self, document_id: uuid.UUID, path: Path, mime: str) -> FileKind:
        with self.recorder.stage(document_id, "file_check") as details:
            if not path.is_file():
                with self.sf() as session:
                    blob = file_repo.get_document_file_bytes(session, document_id)
                if blob is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(blob)
            routed = route_file(path, self.settings)
            if routed.kind != KINDS_BY_MIME.get(mime):
                raise DocumentProcessingError(
                    ErrorCode.UNSUPPORTED_FILE_TYPE,
                    "stored file no longer matches its detected type",
                )
            details.update(
                mime_type=routed.kind.mime_type,
                category=routed.pipeline.value,
                size_bytes=routed.size_bytes,
            )
            return routed.kind

    def _write_batch(
        self, document_id: uuid.UUID, batch: list[PageCreate], stats: _TextStats
    ) -> None:
        with self.sf() as session, session.begin():
            page_repo.upsert_pages(session, document_id, batch)
        for page in batch:
            stats.add(page, self.settings.ocr_min_confidence_warning)

    def _set_page_count(self, document_id: uuid.UUID, count: int) -> None:
        with self.sf() as session, session.begin():
            doc_repo.set_page_count(session, document_id, count)

    def _extract_text(self, document_id: uuid.UUID, path: Path, kind: FileKind) -> _TextStats:
        stats = _TextStats()
        with self.recorder.stage(document_id, "text_extraction") as details:
            details["category"] = kind.category.value
            if kind.category is FileCategory.PDF:

                def on_pdf_progress(progress: PdfProgress) -> None:
                    logger.info(
                        "pdf_batch_processed",
                        document_id=str(document_id),
                        batch_number=progress.batch_number,
                        processed_pages=progress.processed_pages,
                        total_pages=progress.total_pages,
                        digital_pages=progress.digital_pages,
                        ocr_pages=progress.ocr_pages,
                        percent=progress.percent,
                    )

                with open_pdf(path, self.settings) as pdf:
                    self._set_page_count(document_id, pdf.page_count)
                    for batch in iter_pdf_page_batches(
                        pdf, self.settings, self.deps.ocr, on_progress=on_pdf_progress
                    ):
                        self._write_batch(document_id, batch, stats)
            elif kind.category is FileCategory.IMAGE:
                self._set_page_count(document_id, count_frames(path, self.settings))
                for batch in iter_image_page_batches(path, self.settings, self.deps.ocr):
                    self._write_batch(document_id, batch, stats)
            else:
                for sheet in iter_spreadsheet_pages(path, kind, self.settings):
                    self._write_batch(document_id, [sheet.page], stats)
                    stats.sheets.append(sheet)
                    if sheet.truncated:
                        stats.truncated_sheets.append(sheet.sheet_name)
                self._set_page_count(document_id, stats.pages)
            details.update(stats.summary())
            if stats.chars == 0:
                raise DocumentProcessingError(
                    ErrorCode.EMPTY_DOCUMENT, "no text could be extracted (blank or unreadable)"
                )
        return stats

    def _embed(self, document_id: uuid.UUID) -> int:
        settings = self.settings
        with self.recorder.stage(document_id, "embedding") as details:
            with self.sf() as session, session.begin():
                emb_repo.delete_embeddings(session, document_id)
            index = 0
            with self.sf() as reader:
                for batch in page_repo.iter_page_batches(
                    reader, document_id, settings.pdf_page_batch_size
                ):
                    pieces = [
                        (page.page_number, chunk)
                        for page in batch
                        for chunk in chunk_text(
                            page.extracted_text,
                            settings.chunk_size_chars,
                            settings.chunk_overlap_chars,
                        )
                    ]
                    if not pieces:
                        continue
                    try:
                        vectors = self.deps.embedder.embed([text for _, text in pieces])
                    except DocumentProcessingError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        raise DocumentProcessingError(
                            ErrorCode.EMBEDDING_FAILED,
                            f"embedding model error ({type(exc).__name__})",
                        ) from exc
                    rows = []
                    for (page_number, text), vector in zip(pieces, vectors, strict=True):
                        rows.append(
                            EmbeddingCreate(
                                chunk_index=index,
                                page_number=page_number,
                                chunk_text=text,
                                embedding=vector,
                                embedding_model=self.deps.embedder.model_name,
                            )
                        )
                        index += 1
                    with self.sf() as session, session.begin():
                        emb_repo.upsert_embeddings(
                            session,
                            document_id,
                            rows,
                            expected_dimension=settings.embedding_dimension,
                        )
            details.update(chunks=index, model=self.deps.embedder.model_name)
        return index

    def _llm_extract(self, document_id: uuid.UUID, stats: _TextStats) -> DocumentExtractionResult:
        provider = self.deps.provider
        attempt_counter = 0

        def on_attempt(record: AttemptRecord) -> None:
            nonlocal attempt_counter
            attempt_counter += 1
            if record.succeeded:
                status = StageStatus.SUCCEEDED
            elif record.will_retry:
                status = StageStatus.RETRYING
            else:
                status = StageStatus.FAILED
            self.recorder.record_attempt(
                document_id,
                "llm_extraction",
                attempt_counter,
                status,
                record.started_at,
                record.finished_at,
                None if record.succeeded else f"{record.error_code}: {record.error}",
                {
                    "provider": provider.name,
                    "model": provider.model,
                    "prompt_version": PROMPT_VERSION,
                    "retry_attempt": record.attempt,
                    "input_chars": record.input_chars or 0,
                    "pages_included": record.pages_included or 0,
                    "input_truncated": record.input_truncated,
                    "latency_ms": record.latency_ms,
                    "input_tokens": record.input_tokens,
                    "output_tokens": record.output_tokens,
                },
            )

        if stats.sheets:
            started_at = self.deps.clock()
            outcome = extract_spreadsheet(
                stats.sheets,
                provider,
                self.settings,
                on_attempt,
                sleep=self.deps.sleep,
                now=self.deps.clock,
            )
            if attempt_counter == 0:
                finished_at = self.deps.clock()
                self.recorder.record_attempt(
                    document_id,
                    "llm_extraction",
                    1,
                    StageStatus.SUCCEEDED,
                    started_at,
                    finished_at,
                    None,
                    {
                        "provider": "heuristic",
                        "model": "spreadsheet_heuristic",
                        "prompt_version": PROMPT_VERSION,
                        "source": outcome.source,
                        "llm_called": False,
                        "input_chars": len(outcome.source_text),
                        "pages_included": len(stats.sheets),
                        "input_truncated": outcome.truncated,
                        "latency_ms": int((finished_at - started_at).total_seconds() * 1000),
                        "input_tokens": None,
                        "output_tokens": None,
                    },
                )
            return DocumentExtractionResult(
                invoices=[outcome],
                truncated=outcome.truncated,
                pages_included=len(stats.sheets),
                source_texts=[outcome.source_text],
            )

        def iter_pages_from_db() -> Any:
            with self.sf() as reader:
                for batch in page_repo.iter_page_batches(
                    reader, document_id, self.settings.pdf_page_batch_size
                ):
                    for page in batch:
                        yield PageText(page_number=page.page_number, text=page.extracted_text)

        return extract_document_invoices(
            iter_pages_from_db(),
            provider,
            self.settings,
            on_attempt,
            sleep=self.deps.sleep,
            now=self.deps.clock,
        )

    def _validate_and_store(
        self,
        document_id: uuid.UUID,
        result: DocumentExtractionResult,
        stats: _TextStats,
    ) -> DocumentStatus:
        with self.recorder.stage(document_id, "validation") as details:
            with self.sf() as session, session.begin():
                final = DocumentStatus.COMPLETED
                all_rule_codes: set[str] = set()
                counts: dict[str, int] = {}
                last_info: dict[str, Any] = {}
                multi = len(result.invoices) > 1
                for idx, outcome in enumerate(result.invoices, start=1):
                    src = outcome.source_text or (
                        result.source_texts[idx - 1] if idx - 1 < len(result.source_texts) else ""
                    )
                    inv_status, info = store_and_validate(
                        session,
                        document_id,
                        outcome.extraction,
                        ValidationContext(
                            source_text=src,
                            today=self.deps.clock().date(),
                            low_ocr_pages=stats.low_ocr_pages,
                            unparsable_fields=outcome.nulls_from_parsing,
                            llm_input_truncated=outcome.truncated or result.truncated,
                        ),
                        self.settings,
                        self.deps.redactor,
                    )
                    if inv_status is DocumentStatus.NEEDS_REVIEW:
                        final = DocumentStatus.NEEDS_REVIEW
                    all_rule_codes.update(info["rule_codes"])
                    for sev, cnt in info["issues"].items():
                        counts[sev] = counts.get(sev, 0) + cnt
                    last_info = info
                if multi:
                    issue_repo.add_issues(
                        session,
                        document_id,
                        [
                            ValidationIssueCreate(
                                rule_code="MULTI_INVOICE_DOCUMENT",
                                severity=IssueSeverity.INFO,
                                field=None,
                                message=(
                                    f"detected {len(result.invoices)} separate invoices "
                                    f"(stored as versions 1..{len(result.invoices)})"
                                ),
                            )
                        ],
                    )
                    counts[IssueSeverity.INFO.value] = counts.get(IssueSeverity.INFO.value, 0) + 1
                    all_rule_codes.add("MULTI_INVOICE_DOCUMENT")
                current = DocumentStatus(
                    doc_repo.get_document_or_raise(session, document_id).status
                )
                if current is not final:
                    doc_repo.update_document_status(session, document_id, final)
            details.update(
                {
                    **last_info,
                    "invoices_extracted": len(result.invoices),
                    "issues": counts,
                    "rule_codes": sorted(all_rule_codes),
                    "final_status": final.value,
                }
            )
        return final


def store_and_validate(
    session: Session,
    document_id: uuid.UUID,
    extraction: ExtractionCreate,
    context: ValidationContext,
    settings: Settings,
    redactor: SecretRedactor,
) -> tuple[DocumentStatus, dict[str, Any]]:
    """Persist a new extraction version, run validation, store issues, set final status.

    Shared by the pipeline and the manual-correction endpoint.
    """
    doc = doc_repo.get_document_or_raise(session, document_id)
    row = ext_repo.create_extraction(session, document_id, extraction, redactor)
    duplicates = (
        ext_repo.find_duplicate_invoices(
            session,
            invoice_number=extraction.invoice_number,
            supplier_name=extraction.supplier_name,
            exclude_document_id=document_id,
        )
        if extraction.invoice_number
        else []
    )
    sha256_duplicates = [
        peer.id
        for peer in doc_repo.find_documents_by_sha256(session, doc.sha256)
        if peer.id != document_id
    ]
    near_duplicates = (
        ext_repo.find_near_duplicate_invoices(
            session,
            supplier_name=extraction.supplier_name,
            invoice_date=extraction.invoice_date,
            total=extraction.total,
            currency=extraction.currency,
            tolerance=settings.validation_amount_tolerance,
            exclude_document_id=document_id,
        )
        if (
            extraction.supplier_name
            and extraction.invoice_date is not None
            and extraction.total is not None
        )
        else []
    )
    cross_doc_matches = (
        ext_repo.find_extractions_by_invoice_number(
            session,
            invoice_number=extraction.invoice_number,
            exclude_document_id=document_id,
        )
        if extraction.invoice_number
        else []
    )
    ctx = ValidationContext(
        source_text=context.source_text,
        today=context.today,
        duplicates=duplicates,
        low_ocr_pages=context.low_ocr_pages,
        unparsable_fields=context.unparsable_fields,
        llm_input_truncated=context.llm_input_truncated,
        document_id=document_id,
        document_mime_type=doc.mime_type,
        document_filename=doc.original_filename,
        sha256_duplicates=sha256_duplicates,
        near_duplicates=near_duplicates,
        cross_doc_matches=cross_doc_matches,
    )
    issues = validate_extraction(extraction, ctx, settings)
    issue_repo.add_issues(session, document_id, issues, extraction_id=row.id)
    final = (
        DocumentStatus.NEEDS_REVIEW
        if needs_review(issues, extraction, settings)
        else DocumentStatus.COMPLETED
    )
    current = DocumentStatus(doc.status)
    if current is not final:
        doc_repo.update_document_status(session, document_id, final)
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.severity.value] = counts.get(issue.severity.value, 0) + 1
    return final, {
        "extraction_id": str(row.id),
        "extraction_version": row.version,
        "issues": counts,
        "rule_codes": sorted({i.rule_code for i in issues}),
        "final_status": final.value,
    }


def build_prompt_input(
    session_factory: sessionmaker[Session], document_id: uuid.UUID, settings: Settings
) -> PromptInput:
    """Concatenate page texts (in page order) up to ``LLM_MAX_INPUT_CHARS``, reading in batches."""
    budget = settings.llm_max_input_chars
    parts: list[str] = []
    used = 0
    included = 0
    truncated = False
    with session_factory() as reader:
        for batch in page_repo.iter_page_batches(reader, document_id, settings.pdf_page_batch_size):
            for page in batch:
                block = f"--- Page {page.page_number} ---\n{page.extracted_text.strip()}\n"
                if used + len(block) > budget:
                    remaining = budget - used
                    if remaining > 0:
                        parts.append(block[:remaining])
                    truncated = True
                    break
                parts.append(block)
                used += len(block)
                included += 1
            if truncated:
                break
    return PromptInput(text="".join(parts), truncated=truncated, pages_included=included)
