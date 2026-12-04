"""End-to-end pipeline tests: real PostgreSQL + pgvector, real PyMuPDF/Tesseract OCR.

Only the LLM provider and the embedding model are test doubles (tests/fakes.py),
so these tests run offline and deterministically.
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.redaction import build_redactor
from app.domain.enums import DocumentStatus, StageStatus
from app.ingestion.storage import store_upload
from app.llm.base import LLMError, LLMTimeoutError
from app.pipeline.runner import DocumentPipeline, PipelineDeps
from app.processing.ocr import OcrEngine
from app.repositories import documents as doc_repo
from app.repositories import embeddings as emb_repo
from app.repositories import extractions as ext_repo
from app.repositories import pages as page_repo
from app.repositories import processing_history as hist_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.inputs import DocumentCreate, Pagination
from tests.fakes import HashEmbedder, ScriptedProvider, field, invoice_payload
from tests.files import digital_pdf, encrypted_pdf, scanned_pdf

pytestmark = pytest.mark.integration

ALL_STAGES = ["file_check", "text_extraction", "embedding", "llm_extraction", "validation"]


@pytest.fixture
def clean_db(engine: Engine) -> Iterator[None]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


@pytest.fixture
def pipe_settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        upload_dir=tmp_path / "uploads",
        ocr_dpi=200,
        pdf_page_batch_size=20,
        llm_max_retries=2,
        llm_retry_backoff_seconds=0.1,
    )


def _deps(engine: Engine, settings: Settings, script: list[object]) -> PipelineDeps:
    return PipelineDeps(
        settings=settings,
        session_factory=sessionmaker(bind=engine, expire_on_commit=False),
        redactor=build_redactor(settings),
        ocr=OcrEngine(settings),
        embedder=HashEmbedder(settings.embedding_dimension),
        provider=ScriptedProvider(script),  # type: ignore[arg-type]
        sleep=lambda _s: None,
    )


def _register(engine: Engine, settings: Settings, path: Path) -> uuid.UUID:
    with path.open("rb") as handle:
        stored = store_upload(handle, path.name, settings)
    with Session(engine) as session, session.begin():
        doc = doc_repo.create_document(
            session,
            DocumentCreate(
                original_filename=stored.original_filename,
                stored_path=str(stored.path),
                mime_type=stored.kind.mime_type,
                size_bytes=stored.size_bytes,
                sha256=stored.sha256,
            ),
        )
        return doc.id


def _history(engine: Engine, document_id: uuid.UUID) -> list[tuple[str, int, StageStatus]]:
    with Session(engine) as session:
        return [
            (h.stage, h.attempt, StageStatus(h.status))
            for h in hist_repo.list_history(session, document_id)
        ]


def test_digital_pdf_completes_with_full_history(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, digital_pdf(tmp_path / "inv.pdf"))
    status = DocumentPipeline(_deps(engine, pipe_settings, [invoice_payload()])).run(doc_id)
    assert status is DocumentStatus.COMPLETED

    history = _history(engine, doc_id)
    assert [h[0] for h in history] == ALL_STAGES
    assert all(h[2] is StageStatus.SUCCEEDED for h in history)
    with Session(engine) as session:
        doc = doc_repo.get_document_or_raise(session, doc_id)
        assert doc.page_count == 1 and doc.error_message is None
        assert page_repo.count_pages(session, doc_id) == 1
        assert emb_repo.count_embeddings(session, doc_id) >= 1
        ext = ext_repo.get_latest_extraction(session, doc_id)
        assert ext is not None and ext.invoice_number == "INV-2026-0042"
        assert str(ext.total) == "119.0000"
        rows = hist_repo.list_history(session, doc_id)
        assert all(r.duration_ms is not None and r.duration_ms >= 0 for r in rows)
        llm = next(r for r in rows if r.stage == "llm_extraction")
        assert (
            llm.details["model"] == "scripted-model"
            and llm.details["prompt_version"] == "invoice-v1"
        )


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_scanned_pdf_uses_ocr(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, scanned_pdf(tmp_path / "scan.pdf"))
    status = DocumentPipeline(_deps(engine, pipe_settings, [invoice_payload()])).run(doc_id)
    assert status in {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW}
    with Session(engine) as session:
        (page,) = page_repo.get_pages(session, doc_id, Pagination(limit=5))
        assert page.extraction_method == "ocr" and page.ocr_confidence is not None
        text_stage = next(
            h for h in hist_repo.list_history(session, doc_id) if h.stage == "text_extraction"
        )
        assert text_stage.details["ocr_pages"] == 1


def test_llm_timeouts_fail_document_but_keep_searchable_text(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, digital_pdf(tmp_path / "inv.pdf"))
    script: list[object] = [LLMTimeoutError("slow")] * 3
    status = DocumentPipeline(_deps(engine, pipe_settings, script)).run(doc_id)
    assert status is DocumentStatus.FAILED
    llm_rows = [h for h in _history(engine, doc_id) if h[0] == "llm_extraction"]
    assert llm_rows == [
        ("llm_extraction", 1, StageStatus.RETRYING),
        ("llm_extraction", 2, StageStatus.RETRYING),
        ("llm_extraction", 3, StageStatus.FAILED),
    ]
    with Session(engine) as session:
        doc = doc_repo.get_document_or_raise(session, doc_id)
        assert doc.error_message and doc.error_message.startswith("llm_timeout")
        assert ext_repo.get_latest_extraction(session, doc_id) is None  # nothing fabricated
        assert emb_repo.count_embeddings(session, doc_id) >= 1


def test_encrypted_pdf_fails_with_reason(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, encrypted_pdf(tmp_path / "enc.pdf"))
    assert DocumentPipeline(_deps(engine, pipe_settings, [])).run(doc_id) is DocumentStatus.FAILED
    history = _history(engine, doc_id)
    assert history[-1][:1] == ("text_extraction",) and history[-1][2] is StageStatus.FAILED
    with Session(engine) as session:
        doc = doc_repo.get_document_or_raise(session, doc_id)
        assert doc.error_message is not None and doc.error_message.startswith(
            "password_protected_pdf"
        )


def test_inconsistent_totals_and_duplicates_need_review(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    first = _register(engine, pipe_settings, digital_pdf(tmp_path / "a.pdf"))
    DocumentPipeline(_deps(engine, pipe_settings, [invoice_payload()])).run(first)
    lines = [
        "INVOICE",
        "Invoice Number: INV-2026-0042",
        "Supplier: ACME Industrial GmbH",
        "Subtotal: 100.00",
        "VAT: 19.00",
        "Total: 150.00 EUR",
        "Invoice Date: 2026-11-15",
    ]
    second = _register(engine, pipe_settings, digital_pdf(tmp_path / "b.pdf", lines=lines))
    payload = invoice_payload(
        total=field("150.00"),
        customer_name=field(None, 0.0, "no bill-to block"),
        line_items=[],
        line_items_reason="no line items printed",
        line_items_confidence=0.0,
    )
    status = DocumentPipeline(_deps(engine, pipe_settings, [payload])).run(second)
    assert status is DocumentStatus.NEEDS_REVIEW
    with Session(engine) as session:
        codes = {i.rule_code for i in issue_repo.list_issues(session, second)}
        ext = ext_repo.get_latest_extraction(session, second)
    assert {"TOTAL_MISMATCH", "DUPLICATE_INVOICE"} <= codes
    assert ext is not None and ext.customer_name is None
    assert ext.field_confidences["customer_name"]["reason"] == "no bill-to block"


def test_completed_document_is_not_reprocessed_twice(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, digital_pdf(tmp_path / "inv.pdf"))
    deps = _deps(engine, pipe_settings, [invoice_payload()])
    pipeline = DocumentPipeline(deps)
    assert pipeline.run(doc_id) is DocumentStatus.COMPLETED
    assert pipeline.run(doc_id) is DocumentStatus.COMPLETED  # duplicate task delivery: no-op
    with Session(engine) as session:
        assert len(ext_repo.list_extractions(session, doc_id)) == 1


def test_large_pdf_batches_and_truncated_llm_input(
    engine: Engine, database_url: str, tmp_path: Path, clean_db: None
) -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        upload_dir=tmp_path / "u",
        pdf_page_batch_size=25,
        llm_max_input_chars=2000,
    )
    doc_id = _register(engine, settings, digital_pdf(tmp_path / "big.pdf", pages=120))
    provider_script: list[object] = [invoice_payload()]
    deps = _deps(engine, settings, provider_script)
    assert DocumentPipeline(deps).run(doc_id) is DocumentStatus.COMPLETED
    with Session(engine) as session:
        assert page_repo.count_pages(session, doc_id) == 120
        codes = {i.rule_code for i in issue_repo.list_issues(session, doc_id)}
        llm = next(
            h for h in hist_repo.list_history(session, doc_id) if h.stage == "llm_extraction"
        )
    assert "LLM_INPUT_TRUNCATED" in codes
    assert llm.details["input_truncated"] is True and llm.details["input_chars"] <= 2000
    assert len(deps.provider.calls[0]) < 2000 + 3000  # type: ignore[attr-defined]  # prompt = template + budget


def test_unexpected_provider_error_is_typed(
    engine: Engine, pipe_settings: Settings, tmp_path: Path, clean_db: None
) -> None:
    doc_id = _register(engine, pipe_settings, digital_pdf(tmp_path / "inv.pdf"))
    script: list[object] = [LLMError("HTTP 400 bad model", retryable=False)]
    assert (
        DocumentPipeline(_deps(engine, pipe_settings, script)).run(doc_id) is DocumentStatus.FAILED
    )
    with Session(engine) as session:
        doc = doc_repo.get_document_or_raise(session, doc_id)
    assert doc.error_message is not None and doc.error_message.startswith("llm_provider_error")
