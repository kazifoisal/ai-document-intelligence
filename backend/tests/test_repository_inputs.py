"""Unit tests for persistence-boundary validation (no database required)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.domain.enums import ALLOWED_STATUS_TRANSITIONS, DocumentStatus, ExtractionMethod
from app.repositories.inputs import EmbeddingCreate, PageCreate, Pagination
from tests.builders import document_input, extraction_input, full_confidences


class TestExtractionHonestyContract:
    def test_valid_extraction_line_items_serialize_money_as_strings(self) -> None:
        data = extraction_input()
        dumped = [item.model_dump(mode="json") for item in data.line_items]
        assert dumped[0]["amount"] == "100.00"
        assert isinstance(dumped[0]["unit_price"], str)
        assert data.total == Decimal("119.00")

    def test_float_money_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="float"):
            extraction_input(total=119.0)

    def test_float_inside_line_item_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="float"):
            extraction_input(line_items=[{"description": "x", "amount": 1.5}])

    def test_null_field_without_reason_is_rejected(self) -> None:
        conf = full_confidences(customer_name={"confidence": 0.0, "reason": None})
        with pytest.raises(ValidationError, match="customer_name"):
            extraction_input(customer_name=None, field_confidences=conf)

    def test_null_field_with_reason_is_accepted(self) -> None:
        conf = full_confidences(customer_name={"confidence": 0.0, "reason": "Not on document"})
        data = extraction_input(customer_name=None, field_confidences=conf)
        assert data.customer_name is None

    def test_empty_line_items_require_reason(self) -> None:
        conf = full_confidences(line_items={"confidence": 0.2, "reason": "  "})
        with pytest.raises(ValidationError, match="line_items"):
            extraction_input(line_items=[], field_confidences=conf)

    def test_missing_confidence_entry_is_rejected(self) -> None:
        conf = full_confidences()
        del conf["tax"]
        with pytest.raises(ValidationError, match="missing entries"):
            extraction_input(field_confidences=conf)

    def test_unknown_confidence_field_is_rejected(self) -> None:
        conf = full_confidences(po_number={"confidence": 0.5, "reason": "x"})
        with pytest.raises(ValidationError, match="unknown fields"):
            extraction_input(field_confidences=conf)

    def test_confidence_out_of_range_is_rejected(self) -> None:
        conf = full_confidences(total={"confidence": 1.2, "reason": None})
        with pytest.raises(ValidationError):
            extraction_input(field_confidences=conf)

    def test_currency_is_normalized_and_validated(self) -> None:
        assert extraction_input(currency=" usd ").currency == "USD"
        with pytest.raises(ValidationError, match="ISO 4217"):
            extraction_input(currency="EURO")

    def test_manual_correction_requires_author(self) -> None:
        with pytest.raises(ValidationError, match="corrected_by"):
            extraction_input(is_manual_correction=True)
        with pytest.raises(ValidationError, match="only allowed on manual"):
            extraction_input(corrected_by="alice")
        assert extraction_input(is_manual_correction=True, corrected_by="alice").corrected_by

    def test_nul_bytes_are_stripped_from_raw_llm_text(self) -> None:
        data = extraction_input(raw_llm_prompt="a\x00b", raw_llm_output="c\x00")
        assert data.raw_llm_prompt == "ab"
        assert data.raw_llm_output == "c"


class TestPageAndDocumentInputs:
    def test_ocr_confidence_only_for_ocr_pages(self) -> None:
        with pytest.raises(ValidationError, match="only allowed"):
            PageCreate(
                page_number=1,
                extracted_text="x",
                extraction_method=ExtractionMethod.DIGITAL,
                ocr_confidence=0.9,
            )
        page = PageCreate(
            page_number=1,
            extracted_text="x",
            extraction_method=ExtractionMethod.OCR,
            ocr_confidence=0.9,
        )
        assert page.ocr_confidence == 0.9

    def test_page_text_nul_bytes_removed(self) -> None:
        page = PageCreate(
            page_number=1, extracted_text="a\x00b", extraction_method=ExtractionMethod.DIGITAL
        )
        assert page.extracted_text == "ab"

    def test_document_sha_is_lowercased_and_validated(self) -> None:
        assert document_input(sha256="A" * 64).sha256 == "a" * 64
        with pytest.raises(ValidationError):
            document_input(sha256="xyz")

    def test_new_document_must_be_queued(self) -> None:
        with pytest.raises(ValidationError, match="queued"):
            document_input(status=DocumentStatus.COMPLETED)

    def test_embedding_rejects_nan(self) -> None:
        with pytest.raises(ValidationError):
            EmbeddingCreate(
                chunk_index=0, chunk_text="x", embedding=[float("nan")], embedding_model="m"
            )


class TestPaginationAndTransitions:
    def test_pagination_defaults_and_max_from_settings(self) -> None:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            db_list_default_limit=25,
            db_list_max_limit=100,
        )
        assert Pagination.from_settings(settings).limit == 25
        with pytest.raises(ValueError, match="DB_LIST_MAX_LIMIT"):
            Pagination.from_settings(settings, limit=101)

    def test_every_status_has_a_transition_entry(self) -> None:
        assert set(ALLOWED_STATUS_TRANSITIONS) == set(DocumentStatus)
        for current, targets in ALLOWED_STATUS_TRANSITIONS.items():
            assert current not in targets, f"{current} must not transition to itself"

    def test_failed_documents_can_only_be_requeued(self) -> None:
        assert ALLOWED_STATUS_TRANSITIONS[DocumentStatus.FAILED] == {DocumentStatus.QUEUED}
