"""Thorough parametrized tests for the class-based backend/app/validation/ rules engine."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.core.config import Settings
from app.domain.enums import IssueSeverity
from app.validation import (
    DEFAULT_RULES,
    CrossDocCandidate,
    CrossDocMismatchRule,
    DuplicateCandidate,
    DuplicateInvoiceRule,
    InvalidDateRule,
    InvalidNumericRule,
    LineItemMathRule,
    LowConfidenceFieldRule,
    LowOcrConfidenceRule,
    MissingRequiredFieldRule,
    NearDuplicateCandidate,
    SubtotalMismatchRule,
    TaxRateSuspiciousRule,
    TotalMismatchRule,
    ValidationContext,
    ValidationEngine,
    ValidationRule,
    needs_review,
    validate_extraction,
)
from tests.builders import extraction_input, full_confidences

TODAY = date(2026, 12, 4)
SOURCE = (
    "INVOICE\n"
    "Invoice Number: INV-2026-0042\n"
    "Invoice Date: 2026-11-15\n"
    "Supplier: ACME Industrial GmbH\n"
    "Bill To: Globex Corporation\n"
    "Widget A 2 x 50.00 = 100.00\n"
    "Subtotal: 100.00\n"
    "VAT 19%: 19.00\n"
    "Total: 119.00 EUR\n"
)


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, validation_source_grounding_enabled=False, **overrides)


def _ctx(**overrides: Any) -> ValidationContext:
    kwargs: dict[str, Any] = {"source_text": SOURCE, "today": TODAY}
    kwargs.update(overrides)
    return ValidationContext(**kwargs)


class TestValidationEngineStructure:
    def test_every_default_rule_exposes_class_metadata(self) -> None:
        assert len(DEFAULT_RULES) >= 12
        for rule in DEFAULT_RULES:
            assert isinstance(rule, ValidationRule)
            assert rule.code and rule.code.isupper()
            assert isinstance(rule.severity, IssueSeverity)
            assert rule.message.strip()

    def test_custom_subset_engine_and_needs_review_contracts(self) -> None:
        settings = _settings()
        engine = ValidationEngine([TotalMismatchRule()])
        ext = extraction_input(invoice_date=date(2026, 11, 15))
        assert engine.validate(ext, _ctx(), settings) == []
        assert engine.needs_review([], ext, settings) is False

        low_conf = full_confidences(supplier_name={"confidence": 0.45, "reason": "faded stamp"})
        low_ext = extraction_input(invoice_date=date(2026, 11, 15), field_confidences=low_conf)
        # Even if a custom rule subset omitted LowConfidenceFieldRule, low conf triggers review.
        assert engine.needs_review([], low_ext, settings) is True

    def test_info_only_issues_do_not_trigger_needs_review(self) -> None:
        settings = _settings()
        ext = extraction_input(invoice_date=date(2026, 11, 15))
        issues = validate_extraction(ext, _ctx(llm_input_truncated=True), settings)
        assert len(issues) == 1 and issues[0].severity is IssueSeverity.INFO
        assert needs_review(issues, ext, settings) is False


class TestRequiredNumericAndDateRules:
    @pytest.mark.parametrize(
        "missing_field", ["invoice_number", "invoice_date", "supplier_name", "total"]
    )
    def test_missing_required_fields_flag_error(self, missing_field: str) -> None:
        settings = _settings()
        conf = full_confidences(**{missing_field: {"confidence": 0.0, "reason": "absent"}})
        overrides: dict[str, Any] = {
            "invoice_date": date(2026, 11, 15),
            missing_field: None,
            "field_confidences": conf,
        }
        ext = extraction_input(**overrides)
        issues = MissingRequiredFieldRule().evaluate(ext, _ctx(), settings)
        assert [(i.rule_code, i.severity, i.field) for i in issues] == [
            ("MISSING_REQUIRED_FIELD", IssueSeverity.ERROR, missing_field)
        ]
        assert needs_review(issues, ext, settings) is True

    @pytest.mark.parametrize(
        ("field_name", "value", "allow_neg", "expected_error"),
        [
            ("subtotal", "-10.00", False, True),
            ("tax", "-1.90", False, True),
            ("total", "-119.00", False, True),
            ("total", "-119.00", True, False),
            ("total", "1000000000.01", False, True),
            ("total", "999999999.99", False, False),
        ],
    )
    def test_invalid_numeric_top_level_amounts(
        self, field_name: str, value: str, allow_neg: bool, expected_error: bool
    ) -> None:
        settings = _settings(
            validation_allow_negative_amounts=allow_neg,
            validation_max_amount=Decimal("1000000000"),
        )
        ext = extraction_input(invoice_date=date(2026, 11, 15), **{field_name: value})
        issues = InvalidNumericRule().evaluate(ext, _ctx(), settings)
        assert bool(issues) is expected_error
        if expected_error:
            assert issues[0].rule_code == "INVALID_NUMERIC"
            assert issues[0].severity is IssueSeverity.ERROR

    @pytest.mark.parametrize(
        ("qty", "price", "amount", "expected_count"),
        [
            ("-1", "10.00", "10.00", 1),
            ("1000001", "1.00", "1000001.00", 1),
            ("2", "-5.00", "-10.00", 2),
            ("2", "50.00", "100.00", 0),
        ],
    )
    def test_invalid_numeric_line_items_and_raw_strings(
        self, qty: str, price: str, amount: str, expected_count: int
    ) -> None:
        settings = _settings(validation_max_quantity=Decimal("1000000"))
        ext = extraction_input(
            invoice_date=date(2026, 11, 15),
            line_items=[
                {"description": "Item", "quantity": qty, "unit_price": price, "amount": amount}
            ],
        )
        issues = InvalidNumericRule().evaluate(ext, _ctx(), settings)
        assert len(issues) == expected_count

        conf = full_confidences(total={"confidence": 0.0, "reason": "bad number"})
        raw_ext = extraction_input(
            invoice_date=date(2026, 11, 15), total=None, field_confidences=conf
        )
        non_num = InvalidNumericRule().evaluate(
            raw_ext, _ctx(raw_field_values={"total": "N/A"}), settings
        )
        assert len(non_num) == 1 and non_num[0].rule_code == "INVALID_NUMERIC"

    @pytest.mark.parametrize(
        ("inv_date", "unparsable", "expect_invalid"),
        [
            (TODAY + timedelta(days=1), [], False),
            (TODAY + timedelta(days=2), [], True),
            (date(1989, 12, 31), [], True),
            (TODAY - timedelta(days=3651), [], True),
            (TODAY - timedelta(days=30), [], False),
            (None, ["invoice_date"], True),
        ],
    )
    def test_invalid_date_cases(
        self, inv_date: date | None, unparsable: list[str], expect_invalid: bool
    ) -> None:
        settings = _settings(
            validation_allow_future_date_days=1,
            validation_min_invoice_year=1990,
            validation_max_past_date_days=3650,
        )
        conf = (
            full_confidences(invoice_date={"confidence": 0.0, "reason": "ambiguous 05/06/2026"})
            if inv_date is None
            else full_confidences()
        )
        ext = extraction_input(invoice_date=inv_date, field_confidences=conf)
        issues = InvalidDateRule().evaluate(ext, _ctx(unparsable_fields=unparsable), settings)
        assert bool(issues) is expect_invalid
        if expect_invalid:
            assert issues[0].rule_code == "INVALID_DATE"
            assert issues[0].severity is IssueSeverity.ERROR


class TestArithmeticRoundingAndTaxRules:
    @pytest.mark.parametrize(
        ("qty", "price", "amount", "tol", "expect_error"),
        [
            ("3", "33.3333", "100.00", "0.02", False),  # 99.9999 vs 100.00 -> diff 0.0001 <= 0.02
            ("1.5", "10.005", "15.01", "0.02", False),  # 15.0075 vs 15.01 -> diff 0.0025 <= 0.02
            ("2", "50.01", "100.00", "0.02", False),  # exact boundary diff 0.02 == 0.02
            ("2", "50.0101", "100.00", "0.02", True),  # diff 0.0202 > 0.02
            ("2", "50.00", "110.00", "0.02", True),
        ],
    )
    def test_line_item_math_decimal_rounding(
        self, qty: str, price: str, amount: str, tol: str, expect_error: bool
    ) -> None:
        settings = _settings(validation_amount_tolerance=Decimal(tol))
        ext = extraction_input(
            invoice_date=date(2026, 11, 15),
            line_items=[
                {"description": "Item", "quantity": qty, "unit_price": price, "amount": amount}
            ],
        )
        issues = LineItemMathRule().evaluate(ext, _ctx(), settings)
        assert bool(issues) is expect_error

    @pytest.mark.parametrize(
        ("line_amounts", "subtotal", "tol", "expect_error"),
        [
            (["33.33", "33.33", "33.33"], "100.00", "0.02", False),  # 99.99 vs 100.00 (0.01)
            (["0.1", "0.2"], "0.3", "0.00", False),  # exact Decimal 0.1+0.2 == 0.3
            (["50.00", "40.00"], "100.00", "0.02", True),
        ],
    )
    def test_subtotal_mismatch(
        self, line_amounts: list[str], subtotal: str, tol: str, expect_error: bool
    ) -> None:
        settings = _settings(validation_amount_tolerance=Decimal(tol))
        items = [
            {"description": f"L{i}", "quantity": "1", "unit_price": amt, "amount": amt}
            for i, amt in enumerate(line_amounts)
        ]
        ext = extraction_input(invoice_date=date(2026, 11, 15), subtotal=subtotal, line_items=items)
        issues = SubtotalMismatchRule().evaluate(ext, _ctx(), settings)
        assert bool(issues) is expect_error
        if expect_error:
            assert issues[0].rule_code == "SUBTOTAL_MISMATCH"

    @pytest.mark.parametrize(
        ("subtotal", "tax", "total", "tol", "expect_error"),
        [
            ("0.1", "0.2", "0.3", "0.00", False),
            ("100.00", "0.00", "100.00", "0.02", False),  # zero tax
            ("100.00", "19.00", "119.02", "0.02", False),  # boundary tolerance
            ("100.00", "19.00", "119.03", "0.02", True),
        ],
    )
    def test_total_mismatch(
        self, subtotal: str, tax: str, total: str, tol: str, expect_error: bool
    ) -> None:
        settings = _settings(validation_amount_tolerance=Decimal(tol))
        ext = extraction_input(
            invoice_date=date(2026, 11, 15), subtotal=subtotal, tax=tax, total=total
        )
        issues = TotalMismatchRule().evaluate(ext, _ctx(), settings)
        assert bool(issues) is expect_error

    @pytest.mark.parametrize(
        ("subtotal", "tax", "min_rate", "max_rate", "expect_warning"),
        [
            ("100.00", "0.00", "0.0", "0.35", False),  # zero-rated VAT / exempt
            ("0.00", "0.00", "0.0", "0.35", False),  # zero invoice must not divide by zero
            ("0.00", "5.00", "0.0", "0.35", True),  # positive tax on zero subtotal
            ("100.00", "19.00", "0.0", "0.35", False),
            ("100.00", "35.00", "0.0", "0.35", False),
            ("100.00", "36.00", "0.0", "0.35", True),
            ("100.00", "2.00", "0.05", "0.25", True),
        ],
    )
    def test_tax_rate_suspicious_including_zero_tax(
        self, subtotal: str, tax: str, min_rate: str, max_rate: str, expect_warning: bool
    ) -> None:
        settings = _settings(
            validation_tax_rate_min=Decimal(min_rate),
            validation_tax_rate_max=Decimal(max_rate),
        )
        ext = extraction_input(invoice_date=date(2026, 11, 15), subtotal=subtotal, tax=tax)
        issues = TaxRateSuspiciousRule().evaluate(ext, _ctx(), settings)
        assert bool(issues) is expect_warning
        if expect_warning:
            assert issues[0].rule_code == "TAX_RATE_SUSPICIOUS"
            assert issues[0].severity is IssueSeverity.WARNING


class TestDuplicatesConfidenceAndCrossDoc:
    def test_duplicate_detection_exact_sha256_and_near_with_multicurrency(self) -> None:
        settings = _settings(validation_amount_tolerance=Decimal("0.02"))
        cur_id = uuid.uuid4()
        dup_id = uuid.uuid4()
        sha_id = uuid.uuid4()
        near_same_cur = uuid.uuid4()
        near_diff_cur = uuid.uuid4()

        ext = extraction_input(
            invoice_date=date(2026, 11, 15),
            supplier_name="ACME Industrial GmbH",
            total="119.00",
            currency="EUR",
        )
        ctx = _ctx(
            document_id=cur_id,
            duplicates=[
                DuplicateCandidate(
                    dup_id,
                    uuid.uuid4(),
                    1,
                    "INV-2026-0042",
                    "ACME Industrial GmbH",
                    date(2026, 11, 15),
                    Decimal("119.00"),
                )
            ],
            sha256_duplicates=[sha_id, cur_id],
            near_duplicates=[
                # Already reported via exact duplicate -> should not double report under near
                NearDuplicateCandidate(
                    dup_id,
                    uuid.uuid4(),
                    1,
                    "INV-2026-0042",
                    "ACME Industrial GmbH",
                    date(2026, 11, 15),
                    Decimal("119.00"),
                    "EUR",
                ),
                # Same currency, diff 0.01 <= tol -> flagged as near-duplicate
                NearDuplicateCandidate(
                    near_same_cur,
                    uuid.uuid4(),
                    1,
                    "INV-ALT",
                    "ACME Industrial GmbH",
                    date(2026, 11, 15),
                    Decimal("119.01"),
                    "EUR",
                ),
                # Different currency USD vs EUR -> must NOT match as near-duplicate
                NearDuplicateCandidate(
                    near_diff_cur,
                    uuid.uuid4(),
                    1,
                    "INV-USD",
                    "ACME Industrial GmbH",
                    date(2026, 11, 15),
                    Decimal("119.00"),
                    "USD",
                ),
            ],
        )
        issues = DuplicateInvoiceRule().evaluate(ext, ctx, settings)
        assert len(issues) == 3
        assert all(i.rule_code == "DUPLICATE_INVOICE" for i in issues)
        joined = "\n".join(i.message for i in issues)
        assert str(dup_id) in joined
        assert str(sha_id) in joined
        assert str(near_same_cur) in joined
        assert str(near_diff_cur) not in joined

    @pytest.mark.parametrize(
        ("cutoff", "confidence", "expect_flag"),
        [(0.70, 0.69, True), (0.70, 0.70, False), (0.85, 0.80, True)],
    )
    def test_low_confidence_field_and_ocr(
        self, cutoff: float, confidence: float, expect_flag: bool
    ) -> None:
        settings = _settings(
            extraction_confidence_cutoff=cutoff, extraction_low_confidence_warning=0.90
        )
        conf = full_confidences(supplier_name={"confidence": confidence, "reason": "blur"})
        ext = extraction_input(invoice_date=date(2026, 11, 15), field_confidences=conf)

        low_issues = LowConfidenceFieldRule().evaluate(ext, _ctx(), settings)
        assert bool(low_issues) is expect_flag
        assert needs_review(low_issues, ext, settings) is expect_flag

        ocr_issues = LowOcrConfidenceRule().evaluate(ext, _ctx(low_ocr_pages=[1, 3]), settings)
        assert len(ocr_issues) == 1 and ocr_issues[0].rule_code == "LOW_OCR_CONFIDENCE"
        assert needs_review(ocr_issues, ext, settings) is True

    @pytest.mark.parametrize(
        (
            "peer_filename",
            "peer_mime",
            "peer_total",
            "peer_date",
            "peer_supplier",
            "peer_cur",
            "expected_fields",
        ),
        [
            # Exact match between PDF and Excel/CSV -> 0 issues
            (
                "ledger.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "119.01",
                date(2026, 11, 15),
                "acme industrial gmbh",
                "EUR",
                [],
            ),
            # PDF vs PDF with total + date + supplier differences -> 3 separate issues
            (
                "copy.pdf",
                "application/pdf",
                "125.00",
                date(2026, 11, 16),
                "Other Vendor AG",
                "EUR",
                ["total", "invoice_date", "supplier_name"],
            ),
            # PDF vs CSV multi-currency mismatch (EUR vs USD) -> currency flagged cleanly
            (
                "export.csv",
                "text/csv",
                "119.00",
                date(2026, 11, 15),
                "ACME Industrial GmbH",
                "USD",
                ["currency"],
            ),
        ],
    )
    def test_cross_doc_reconciliation_reports_each_difference(
        self,
        peer_filename: str,
        peer_mime: str,
        peer_total: str,
        peer_date: date,
        peer_supplier: str,
        peer_cur: str,
        expected_fields: list[str],
    ) -> None:
        settings = _settings(validation_amount_tolerance=Decimal("0.02"))
        ext = extraction_input(
            invoice_date=date(2026, 11, 15),
            supplier_name="ACME Industrial GmbH",
            total="119.00",
            currency="EUR",
        )
        peer = CrossDocCandidate(
            document_id=uuid.uuid4(),
            extraction_id=uuid.uuid4(),
            version=1,
            original_filename=peer_filename,
            mime_type=peer_mime,
            invoice_number="INV-2026-0042",
            supplier_name=peer_supplier,
            invoice_date=peer_date,
            subtotal=Decimal("100.00"),
            tax=Decimal("19.00"),
            total=Decimal(peer_total),
            currency=peer_cur,
        )
        ctx = _ctx(
            document_id=uuid.uuid4(),
            document_filename="invoice.pdf",
            document_mime_type="application/pdf",
            cross_doc_matches=[peer],
        )
        issues = CrossDocMismatchRule().evaluate(ext, ctx, settings)
        assert [i.field for i in issues] == expected_fields
        assert all(i.rule_code == "CROSS_DOC_MISMATCH" for i in issues)
        assert all(i.severity is IssueSeverity.ERROR for i in issues)
        if issues:
            assert needs_review(issues, ext, settings) is True
