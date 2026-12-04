"""Integration tests for the extractions repository (versions, money, redaction, duplicates)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.redaction import SecretRedactor
from app.repositories import documents as doc_repo
from app.repositories import extractions as ext_repo
from app.repositories.errors import InvalidArgumentError, NotFoundError
from tests.builders import document_input, extraction_input, full_confidences

pytestmark = pytest.mark.integration


def test_versions_increment_and_latest_wins(session: Session, redactor: SecretRedactor) -> None:
    doc = doc_repo.create_document(session, document_input())
    v1 = ext_repo.create_extraction(session, doc.id, extraction_input(total="119.00"), redactor)
    v2 = ext_repo.create_extraction(
        session,
        doc.id,
        extraction_input(total="120.00", is_manual_correction=True, corrected_by="reviewer@x"),
        redactor,
    )
    assert (v1.version, v2.version) == (1, 2)
    latest = ext_repo.get_latest_extraction(session, doc.id)
    assert latest is not None and latest.id == v2.id
    assert latest.is_manual_correction and latest.corrected_by == "reviewer@x"
    assert [e.version for e in ext_repo.list_extractions(session, doc.id)] == [1, 2]
    v1_again = ext_repo.get_extraction_version(session, doc.id, 1)
    assert v1_again is not None and v1_again.total == Decimal("119.00")


def test_extraction_for_missing_document_raises(session: Session, redactor: SecretRedactor) -> None:
    with pytest.raises(NotFoundError):
        ext_repo.create_extraction(session, uuid.uuid4(), extraction_input(), redactor)


def test_money_roundtrip_is_exact(session: Session, redactor: SecretRedactor) -> None:
    doc = doc_repo.create_document(session, document_input())
    ext = ext_repo.create_extraction(
        session,
        doc.id,
        extraction_input(subtotal="0.1", tax="0.2", total="0.3"),
        redactor,
    )
    session.expire_all()
    loaded = ext_repo.get_extraction_version(session, doc.id, ext.version)
    assert loaded is not None
    assert isinstance(loaded.total, Decimal)
    assert loaded.subtotal + loaded.tax == loaded.total  # type: ignore[operator]  # exact, unlike 0.1+0.2 in float
    big = ext_repo.create_extraction(
        session, doc.id, extraction_input(total="99999999999999.9999"), redactor
    )
    session.expire_all()
    assert big.total == Decimal("99999999999999.9999")


def test_line_items_and_confidences_stored_as_json_strings(
    session: Session, redactor: SecretRedactor
) -> None:
    doc = doc_repo.create_document(session, document_input())
    ext = ext_repo.create_extraction(session, doc.id, extraction_input(), redactor)
    raw = session.execute(
        text(
            "SELECT jsonb_typeof(line_items->0->'amount') AS amount_type, "
            "line_items->0->>'amount' AS amount, "
            "field_confidences->'total'->>'confidence' AS conf "
            "FROM extractions WHERE id = :id"
        ),
        {"id": ext.id},
    ).one()
    assert raw.amount_type == "string"
    assert raw.amount == "100.00"
    assert float(raw.conf) == pytest.approx(0.9)


def test_null_fields_keep_reason(session: Session, redactor: SecretRedactor) -> None:
    doc = doc_repo.create_document(session, document_input())
    conf = full_confidences(
        invoice_date={"confidence": 0.0, "reason": "No date printed on document"}
    )
    ext = ext_repo.create_extraction(
        session, doc.id, extraction_input(invoice_date=None, field_confidences=conf), redactor
    )
    session.expire_all()
    assert ext.invoice_date is None
    assert ext.field_confidences["invoice_date"]["reason"] == "No date printed on document"


def test_raw_llm_prompt_and_output_are_redacted_before_storage(
    session: Session, redactor: SecretRedactor
) -> None:
    doc = doc_repo.create_document(session, document_input())
    prompt = (
        "System: use key gemini-key-under-test-0123456789. "
        "Header: Authorization: Bearer abc.def.ghi. "
        "Document text: Invoice INV-001 total 119.00 EUR"
    )
    output = '{"note": "api_key=leaky-value-123", "total": "119.00"}'
    ext = ext_repo.create_extraction(
        session,
        doc.id,
        extraction_input(raw_llm_prompt=prompt, raw_llm_output=output),
        redactor,
    )
    stored = session.execute(
        text("SELECT raw_llm_prompt, raw_llm_output FROM extractions WHERE id = :id"),
        {"id": ext.id},
    ).one()
    assert "gemini-key-under-test-0123456789" not in stored.raw_llm_prompt
    assert "abc.def.ghi" not in stored.raw_llm_prompt
    assert "Invoice INV-001 total 119.00 EUR" in stored.raw_llm_prompt  # content preserved
    assert "leaky-value-123" not in stored.raw_llm_output
    assert "[REDACTED]" in stored.raw_llm_prompt and "[REDACTED]" in stored.raw_llm_output


def test_find_duplicate_invoices_uses_latest_versions(
    session: Session, redactor: SecretRedactor
) -> None:
    a = doc_repo.create_document(session, document_input())
    b = doc_repo.create_document(session, document_input())
    c = doc_repo.create_document(session, document_input())
    ext_repo.create_extraction(session, a.id, extraction_input(invoice_number="DUP-1"), redactor)
    ext_repo.create_extraction(
        session,
        b.id,
        extraction_input(invoice_number="DUP-1", supplier_name="  acme gmbh "),
        redactor,
    )
    # c had DUP-1 but was corrected to another number -> must not be reported.
    ext_repo.create_extraction(session, c.id, extraction_input(invoice_number="DUP-1"), redactor)
    ext_repo.create_extraction(
        session,
        c.id,
        extraction_input(invoice_number="OTHER-9", is_manual_correction=True, corrected_by="r"),
        redactor,
    )

    dups = ext_repo.find_duplicate_invoices(
        session, invoice_number="DUP-1", supplier_name="ACME GmbH", exclude_document_id=a.id
    )
    assert [d.document_id for d in dups] == [b.id]
    assert dups[0].total == Decimal("119.00")

    other_supplier = ext_repo.find_duplicate_invoices(
        session, invoice_number="DUP-1", supplier_name="Initech"
    )
    assert other_supplier == []
    with pytest.raises(InvalidArgumentError):
        ext_repo.find_duplicate_invoices(session, invoice_number=" ", supplier_name=None)


def test_db_rejects_duplicate_version(session: Session, redactor: SecretRedactor) -> None:
    doc = doc_repo.create_document(session, document_input())
    ext_repo.create_extraction(session, doc.id, extraction_input(), redactor)
    with (
        pytest.raises(IntegrityError, match="uq_extractions_document_version"),
        session.begin_nested(),
    ):
        session.execute(
            text("INSERT INTO extractions (document_id, version) VALUES (:d, 1)"),
            {"d": doc.id},
        )
