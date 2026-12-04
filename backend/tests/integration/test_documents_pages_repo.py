"""Integration tests for document and page repositories."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.enums import DocumentStatus, ExtractionMethod
from app.repositories import documents as doc_repo
from app.repositories import pages as page_repo
from app.repositories.errors import (
    InvalidArgumentError,
    InvalidStatusTransitionError,
    NotFoundError,
)
from app.repositories.inputs import PageCreate, Pagination
from tests.builders import document_input

pytestmark = pytest.mark.integration


class TestDocuments:
    def test_create_and_get(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input(original_filename="a.pdf"))
        loaded = doc_repo.get_document_or_raise(session, doc.id)
        assert loaded.status == DocumentStatus.QUEUED
        assert loaded.original_filename == "a.pdf"
        assert loaded.created_at is not None

    def test_get_missing_raises(self, session: Session) -> None:
        with pytest.raises(NotFoundError):
            doc_repo.get_document_or_raise(session, uuid.uuid4())

    def test_find_by_sha256_returns_all_copies(self, session: Session) -> None:
        sha = "ab" * 32
        first = doc_repo.create_document(session, document_input(sha256=sha))
        second = doc_repo.create_document(session, document_input(sha256=sha.upper()))
        found = doc_repo.find_documents_by_sha256(session, sha)
        # created_at ties inside one transaction (now() is transaction time), so compare as a set.
        assert {d.id for d in found} == {first.id, second.id}

    def test_list_filters_by_status_and_paginates(self, session: Session) -> None:
        settings = Settings(_env_file=None)  # type: ignore[call-arg]
        docs = [doc_repo.create_document(session, document_input()) for _ in range(3)]
        doc_repo.update_document_status(session, docs[0].id, DocumentStatus.PROCESSING)
        processing = doc_repo.list_documents(
            session, Pagination.from_settings(settings), status=DocumentStatus.PROCESSING
        )
        assert [d.id for d in processing] == [docs[0].id]
        page = doc_repo.list_documents(session, Pagination(limit=2))
        assert len(page) == 2

    def test_happy_path_transitions(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        doc_repo.update_document_status(session, doc.id, DocumentStatus.PROCESSING)
        doc_repo.update_document_status(session, doc.id, DocumentStatus.NEEDS_REVIEW, page_count=3)
        final = doc_repo.update_document_status(session, doc.id, DocumentStatus.COMPLETED)
        assert final.status == DocumentStatus.COMPLETED
        assert final.page_count == 3

    def test_invalid_transition_rejected(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with pytest.raises(InvalidStatusTransitionError):
            doc_repo.update_document_status(session, doc.id, DocumentStatus.COMPLETED)

    def test_failed_requires_error_and_retry_clears_it(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        doc_repo.update_document_status(session, doc.id, DocumentStatus.PROCESSING)
        with pytest.raises(InvalidArgumentError):
            doc_repo.update_document_status(session, doc.id, DocumentStatus.FAILED)
        failed = doc_repo.update_document_status(
            session, doc.id, DocumentStatus.FAILED, error_message="password_protected_pdf"
        )
        assert failed.error_message == "password_protected_pdf"
        requeued = doc_repo.update_document_status(session, doc.id, DocumentStatus.QUEUED)
        assert requeued.error_message is None

    def test_db_check_rejects_failed_without_error(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with (
            pytest.raises(IntegrityError, match="ck_documents_failed_requires_error"),
            session.begin_nested(),
        ):
            session.execute(
                text("UPDATE documents SET status = 'failed' WHERE id = :id"), {"id": doc.id}
            )

    def test_db_check_rejects_unknown_status(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with (
            pytest.raises(IntegrityError, match="ck_documents_status_valid"),
            session.begin_nested(),
        ):
            session.execute(
                text("UPDATE documents SET status = 'archived' WHERE id = :id"),
                {"id": doc.id},
            )

    def test_delete_cascades_to_children(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        page_repo.upsert_pages(
            session,
            doc.id,
            [
                PageCreate(
                    page_number=1, extracted_text="x", extraction_method=ExtractionMethod.DIGITAL
                )
            ],
        )
        assert doc_repo.delete_document(session, doc.id) is True
        assert page_repo.count_pages(session, doc.id) == 0
        assert doc_repo.delete_document(session, doc.id) is False


def _pages(numbers: range, method: ExtractionMethod = ExtractionMethod.DIGITAL) -> list[PageCreate]:
    return [
        PageCreate(
            page_number=n,
            extracted_text=f"page {n} invoice total",
            extraction_method=method,
            ocr_confidence=0.8 if method is ExtractionMethod.OCR else None,
        )
        for n in numbers
    ]


class TestPages:
    def test_upsert_is_idempotent(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        assert page_repo.upsert_pages(session, doc.id, _pages(range(1, 6))) == 5
        # Retry of the same batch, now via OCR: overwrites, does not duplicate.
        page_repo.upsert_pages(session, doc.id, _pages(range(1, 6), ExtractionMethod.OCR))
        assert page_repo.count_pages(session, doc.id) == 5
        first = page_repo.get_pages(session, doc.id, Pagination(limit=1))[0]
        assert first.extraction_method == ExtractionMethod.OCR
        assert first.ocr_confidence == 0.8

    def test_duplicate_page_in_batch_rejected(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with pytest.raises(InvalidArgumentError):
            page_repo.upsert_pages(session, doc.id, _pages(range(1, 2)) * 2)

    def test_iter_page_batches_is_ordered_and_bounded(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        page_repo.upsert_pages(session, doc.id, _pages(range(1, 24)))
        batches = list(page_repo.iter_page_batches(session, doc.id, batch_size=10))
        assert [len(b) for b in batches] == [10, 10, 3]
        assert [p.page_number for b in batches for p in b] == list(range(1, 24))

    def test_tsvector_generated_and_searchable(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        page_repo.upsert_pages(session, doc.id, _pages(range(1, 3)))
        hits = session.scalar(
            text(
                "SELECT count(*) FROM document_pages WHERE document_id = :id "
                "AND text_search @@ websearch_to_tsquery('english', 'invoices')"
            ),
            {"id": doc.id},
        )
        assert hits == 2  # stemming: "invoices" matches "invoice"

    def test_db_rejects_confidence_on_digital_page(self, session: Session) -> None:
        doc = doc_repo.create_document(session, document_input())
        with (
            pytest.raises(IntegrityError, match="ocr_confidence_only_for_ocr"),
            session.begin_nested(),
        ):
            session.execute(
                text(
                    "INSERT INTO document_pages (document_id, page_number, extracted_text, "
                    "extraction_method, ocr_confidence) VALUES (:d, 1, 'x', 'digital', 0.5)"
                ),
                {"d": doc.id},
            )
