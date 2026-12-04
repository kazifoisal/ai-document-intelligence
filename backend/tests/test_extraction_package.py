"""Tests for app/extraction/: providers, schemas, repair retries, post-processing,
multi-invoice chunking, spreadsheet heuristics-first extraction, and hallucination guard.

All LLM calls use test doubles (tests/fakes.py) — never live network calls.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors as genai_errors

from app.core.config import Settings
from app.core.redaction import build_redactor
from app.domain.enums import ExtractionMethod
from app.domain.errors import ErrorCode
from app.extraction import (
    AttemptRecord,
    ExtractionFailedError,
    GeminiProvider,
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    PageText,
    PromptInput,
    build_prompt,
    build_provider,
    chunk_segment,
    detect_invoice_boundaries,
    extract_document_invoices,
    extract_spreadsheet,
    extract_spreadsheet_heuristic,
    normalize_currency,
    normalize_date,
    parse_locale_decimal,
    run_extraction,
)
from app.pipelines.spreadsheet_pipeline import SheetPage
from app.repositories.inputs import PageCreate
from tests.fakes import ScriptedProvider, field, invoice_payload


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


class TestProviders:
    def test_build_provider_from_settings_and_unsupported_error(self) -> None:
        settings = _settings(llm_provider="gemini", gemini_model="gemini-3.5-flash-lite")
        provider = build_provider(settings)
        assert isinstance(provider, GeminiProvider)
        assert provider.name == "gemini"
        assert provider.model == "gemini-3.5-flash-lite"

        bad = _settings().model_copy(update={"llm_provider": "openai"})
        with pytest.raises(LLMConfigurationError, match="unsupported"):
            build_provider(bad)

    def test_gemini_maps_errors_to_typed_llm_errors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def make_provider(exc: Exception) -> GeminiProvider:
            class FakeModels:
                def generate_content(self, **_kw: object) -> object:
                    raise exc

            class FakeClient:
                def __init__(self, **_kw: object) -> None:
                    self.models = FakeModels()

            monkeypatch.setattr("app.extraction.providers.genai.Client", FakeClient)
            return GeminiProvider(_settings(gemini_api_key="test-key-0123456789"))

        bad_429 = genai_errors.ClientError(429, {"error": {"message": "quota"}}, None)
        with pytest.raises(LLMRateLimitError):
            make_provider(bad_429).generate_json(
                "hi",
                SimpleNamespace(model_json_schema=lambda: {}),  # type: ignore[arg-type]
            )

        bad_403 = genai_errors.ClientError(403, {"error": {"message": "denied"}}, None)
        with pytest.raises(LLMConfigurationError):
            make_provider(bad_403).generate_json(
                "hi",
                SimpleNamespace(model_json_schema=lambda: {}),  # type: ignore[arg-type]
            )

        with pytest.raises(LLMTimeoutError):
            make_provider(httpx.ReadTimeout("slow")).generate_json(
                "hi",
                SimpleNamespace(model_json_schema=lambda: {}),  # type: ignore[arg-type]
            )

        class FakeEmptyModels:
            def generate_content(self, **_kw: object) -> object:
                return SimpleNamespace(text="", candidates=[], usage_metadata=None)

        class FakeEmptyClient:
            def __init__(self, **_kw: object) -> None:
                self.models = FakeEmptyModels()

        monkeypatch.setattr("app.extraction.providers.genai.Client", FakeEmptyClient)
        empty_provider = GeminiProvider(_settings(gemini_api_key="test-key-0123456789"))
        with pytest.raises(LLMInvalidResponseError):
            empty_provider.generate_json(
                "hi",
                SimpleNamespace(model_json_schema=lambda: {}),  # type: ignore[arg-type]
            )


class TestPromptAndRepairRetry:
    def test_prompt_requires_nulls_never_guess_and_evidence(self) -> None:
        prompt = build_prompt(PromptInput(text="Invoice INV-1", truncated=False, pages_included=1))
        assert "Never guess" in prompt
        assert "evidence" in prompt
        assert "null" in prompt

    def test_malformed_json_triggers_repair_retry_with_context(self) -> None:
        settings = _settings(
            llm_max_retries=2,
            llm_retry_backoff_seconds=0.5,
            llm_retry_backoff_max_seconds=2.0,
        )
        attempts: list[AttemptRecord] = []
        sleeps: list[float] = []
        bad_json = '{"invoice_number": {"value": "INV-1"'  # truncated malformed JSON
        provider = ScriptedProvider([bad_json, invoice_payload()])

        outcome = run_extraction(
            provider,
            PromptInput(
                text="Invoice INV-2026-0042 ACME Industrial GmbH Total 119.00 EUR",
                truncated=False,
                pages_included=1,
            ),
            settings,
            attempts.append,
            sleep=sleeps.append,
        )

        assert outcome.attempts == 2
        assert len(provider.calls) == 2
        repair_prompt = provider.calls[1]
        assert "failed schema or JSON validation" in repair_prompt
        assert bad_json in repair_prompt
        assert attempts[0].error_code is ErrorCode.LLM_INVALID_JSON
        assert attempts[0].will_retry is True
        assert attempts[1].succeeded is True
        assert sleeps == [0.5]

    def test_exhausted_repair_retries_fail_cleanly(self) -> None:
        settings = _settings(llm_max_retries=1, llm_retry_backoff_seconds=0.1)
        provider = ScriptedProvider(["not-json", "{also-bad"])
        with pytest.raises(ExtractionFailedError) as exc_info:
            run_extraction(
                provider,
                PromptInput(text="Invoice", truncated=False, pages_included=1),
                settings,
                lambda _a: None,
                sleep=lambda _s: None,
            )
        assert exc_info.value.code is ErrorCode.LLM_INVALID_JSON
        assert exc_info.value.attempts == 2

    def test_missing_fields_preserve_null_zero_confidence_and_reason(self) -> None:
        settings = _settings()
        payload = invoice_payload(
            customer_name=field(None, 0.0, "No customer printed"),
            tax=field(None, 0.0, "Tax excluded"),
            line_items=[],
            line_items_confidence=0.0,
            line_items_reason="No line item breakdown",
        )
        outcome = run_extraction(
            ScriptedProvider([payload]),
            PromptInput(
                text="Invoice INV-2026-0042 Total 119.00 EUR",
                truncated=False,
                pages_included=1,
            ),
            settings,
            lambda _a: None,
            sleep=lambda _s: None,
        )
        ext = outcome.extraction
        assert ext.customer_name is None
        assert ext.field_confidences["customer_name"].confidence == 0.0
        assert ext.field_confidences["customer_name"].reason == "No customer printed"
        assert ext.tax is None
        assert ext.line_items == []


class TestPostProcessingAndGuard:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1,234.56", Decimal("1234.56")),
            ("1.234,56", Decimal("1234.56")),
            ("1 234,56", Decimal("1234.56")),
            ("1'234.50", Decimal("1234.50")),
            ("€ 99,95", Decimal("99.95")),
            ("(250.00)", Decimal("-250.00")),
            ("0,125", Decimal("0.125")),
            ("1,234,567", Decimal("1234567")),
            ("1.234.567,89", Decimal("1234567.89")),
        ],
    )
    def test_locale_aware_decimal_parsing(self, raw: str, expected: Decimal) -> None:
        val, err = parse_locale_decimal(raw)
        assert val == expected and err is None

    @pytest.mark.parametrize("raw", ["twelve", "1,2,3.4", "1.23456"])
    def test_invalid_decimal_returns_none_with_reason(self, raw: str) -> None:
        val, err = parse_locale_decimal(raw)
        assert val is None and err is not None

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("2026-11-15", date(2026, 11, 15)),
            ("2026/11/15", date(2026, 11, 15)),
            ("15/11/2026", date(2026, 11, 15)),
            ("11/25/2026", date(2026, 11, 25)),
            ("15.11.2026", date(2026, 11, 15)),
            ("15 Nov 2026", date(2026, 11, 15)),
            ("Nov 15, 2026", date(2026, 11, 15)),
            ("05/05/2026", date(2026, 5, 5)),
        ],
    )
    def test_unambiguous_date_normalization(self, raw: str, expected: date) -> None:
        val, err = normalize_date(raw)
        assert val == expected and err is None

    @pytest.mark.parametrize("raw", ["05/06/2026", "03-04-2026", "01.02.26"])
    def test_ambiguous_dates_return_null_with_reason(self, raw: str) -> None:
        val, err = normalize_date(raw)
        assert val is None and err is not None and "ambiguous" in err

    def test_currency_normalization_and_ambiguity(self) -> None:
        assert normalize_currency("€") == ("EUR", None)
        assert normalize_currency("Euro") == ("EUR", None)
        assert normalize_currency("£") == ("GBP", None)
        assert normalize_currency(" usd ") == ("USD", None)
        assert normalize_currency("US$") == ("USD", None)
        cur, err = normalize_currency("$")
        assert cur is None and err is not None and "ambiguous" in err

    def test_hallucination_guard_lowers_confidence_when_evidence_absent(self) -> None:
        settings = _settings(
            extraction_hallucination_confidence_penalty=0.35,
            extraction_ungrounded_confidence_cap=0.35,
        )
        src = (
            "INVOICE\nInvoice Number: INV-2026-0042\n"
            "Supplier: ACME Industrial GmbH\nTotal: 119.00 EUR"
        )
        payload = invoice_payload(
            invoice_number=field("INV-2026-0042", 0.96, None, "Invoice Number: INV-2026-0042"),
            supplier_name=field(
                "ACME Industrial GmbH", 0.95, None, "Printed at bottom: Fake Banner"
            ),
            total=field("119.00", 0.94, None, "Total: 119.00 EUR"),
        )
        outcome = run_extraction(
            ScriptedProvider([payload]),
            PromptInput(text=src, truncated=False, pages_included=1),
            settings,
            lambda _a: None,
            sleep=lambda _s: None,
        )
        assert "supplier_name" in outcome.hallucination_flagged_fields
        assert "invoice_number" not in outcome.hallucination_flagged_fields
        sup_conf = outcome.extraction.field_confidences["supplier_name"]
        assert sup_conf.confidence < settings.extraction_confidence_cutoff
        assert sup_conf.reason and "hallucination guard" in sup_conf.reason
        assert outcome.extraction.field_confidences["invoice_number"].confidence == 0.96


class TestMultiInvoiceAndChunking:
    def test_multi_invoice_pdf_detects_boundaries_and_extracts_separately(self) -> None:
        settings = _settings()
        pages = [
            PageText(1, "INVOICE\nInvoice Number: INV-101\nSupplier: Alpha AG\nWidget 100.00"),
            PageText(
                2,
                "Invoice INV-101 (continued)\nSubtotal: 100.00\nTax: 19.00\nTotal: 119.00 EUR",
            ),
            PageText(3, "INVOICE\nInvoice Number: INV-102\nSupplier: Beta LLC\nTotal: 250.00 USD"),
            PageText(4, "Page 1 of 1\nTAX INVOICE\nInvoice Number: INV-103\nTotal: 500.00 GBP"),
        ]
        segments, truncated = detect_invoice_boundaries(pages, settings)
        assert not truncated
        assert [(s.page_start, s.page_end) for s in segments] == [(1, 2), (3, 3), (4, 4)]

        p1 = invoice_payload(
            invoice_number=field("INV-101", 0.95, None, "Invoice Number: INV-101"),
            supplier_name=field("Alpha AG", 0.95, None, "Supplier: Alpha AG"),
        )
        p2 = invoice_payload(
            invoice_number=field("INV-102", 0.95, None, "Invoice Number: INV-102"),
            supplier_name=field("Beta LLC", 0.95, None, "Supplier: Beta LLC"),
            total=field("250.00", 0.95, None, "Total: 250.00 USD"),
            currency=field("USD", 0.95, None, "USD"),
        )
        p3 = invoice_payload(
            invoice_number=field("INV-103", 0.95, None, "Invoice Number: INV-103"),
            total=field("500.00", 0.95, None, "Total: 500.00 GBP"),
            currency=field("GBP", 0.95, None, "GBP"),
        )
        result = extract_document_invoices(
            pages,
            ScriptedProvider([p1, p2, p3]),
            settings,
            lambda _a: None,
            sleep=lambda _s: None,
        )
        assert [inv.extraction.invoice_number for inv in result.invoices] == [
            "INV-101",
            "INV-102",
            "INV-103",
        ]
        assert [(inv.page_start, inv.page_end) for inv in result.invoices] == [
            (1, 2),
            (3, 3),
            (4, 4),
        ]

    def test_long_single_invoice_chunks_and_merges_without_duplicate_lines(self) -> None:
        settings = _settings(
            llm_max_input_chars=1000,
            extraction_max_chunks_per_invoice=3,
            extraction_chunk_overlap_pages=0,
        )
        big_line = "Line item details " + ("x" * 700)
        pages = [
            PageText(1, f"INVOICE\nInvoice Number: INV-LONG\nSupplier: Alpha\n{big_line}"),
            PageText(
                2,
                f"Totals section\nSubtotal: 200.00\nTax: 38.00\nTotal: 238.00 EUR\n{big_line}",
            ),
        ]
        chunks, _ = chunk_segment(detect_invoice_boundaries(pages, settings)[0][0], settings)
        assert len(chunks) == 2

        chunk1_payload = invoice_payload(
            invoice_number=field("INV-LONG", 0.96, None, "Invoice Number: INV-LONG"),
            supplier_name=field("Alpha", 0.95, None, "Supplier: Alpha"),
            subtotal=field(None, 0.0, "Not on page 1"),
            tax=field(None, 0.0, "Not on page 1"),
            total=field(None, 0.0, "Not on page 1"),
        )
        chunk2_payload = invoice_payload(
            invoice_number=field(None, 0.0, "On page 1"),
            supplier_name=field(None, 0.0, "On page 1"),
            subtotal=field("200.00", 0.95, None, "Subtotal: 200.00"),
            tax=field("38.00", 0.95, None, "Tax: 38.00"),
            total=field("238.00", 0.96, None, "Total: 238.00 EUR"),
        )
        result = extract_document_invoices(
            pages,
            ScriptedProvider([chunk1_payload, chunk2_payload]),
            settings,
            lambda _a: None,
            sleep=lambda _s: None,
        )
        assert len(result.invoices) == 1
        ext = result.invoices[0].extraction
        assert ext.invoice_number == "INV-LONG"
        assert ext.total == Decimal("238.00")
        assert len(ext.line_items) == 1  # deduplicated identical Widget A across chunks
        assert ext.raw_llm_prompt
        assert "--- Chunk 1 ---" in ext.raw_llm_prompt
        assert "--- Chunk 2 ---" in ext.raw_llm_prompt

    def test_redaction_strips_secrets_from_prompt_and_output(self) -> None:
        settings = _settings(gemini_api_key="AQ.SuperSecretGeminiKeyForRedactionTest12345")
        redactor = build_redactor(settings)
        outcome = run_extraction(
            ScriptedProvider([invoice_payload()]),
            PromptInput(
                text=(
                    "Invoice INV-2026-0042 AQ.SuperSecretGeminiKeyForRedactionTest12345 "
                    "Total 119.00"
                ),
                truncated=False,
                pages_included=1,
            ),
            settings,
            lambda _a: None,
            sleep=lambda _s: None,
        )
        prompt_redacted = redactor.redact(outcome.extraction.raw_llm_prompt)
        output_redacted = redactor.redact(outcome.extraction.raw_llm_output)
        assert prompt_redacted is not None and "AQ.SuperSecret" not in prompt_redacted
        assert "[REDACTED]" in prompt_redacted
        assert output_redacted is not None


class TestSpreadsheetExtractor:
    def test_heuristics_extract_workbook_without_calling_llm(self) -> None:
        settings = _settings()
        sheet = SheetPage(
            page=PageCreate(
                page_number=1,
                extracted_text=(
                    "Sheet: Invoice\n"
                    "Invoice Number | INV-XL-01\n"
                    "Invoice Date | 2026-11-10\n"
                    "Supplier | Nordik GmbH\n"
                    "Customer | Acme AB\n"
                    "Currency | EUR\n"
                    "Description | Qty | Unit Price | Amount\n"
                    "Server Rack | 2 | 500.00 | 1000.00\n"
                    "Subtotal | 1000.00\n"
                    "Tax | 190.00\n"
                    "Total | 1190.00"
                ),
                extraction_method=ExtractionMethod.SPREADSHEET,
            ),
            sheet_name="Invoice",
            headers=["Description", "Qty", "Unit Price", "Amount"],
            preamble_rows=[
                ["Invoice Number", "INV-XL-01"],
                ["Invoice Date", "2026-11-10"],
                ["Supplier", "Nordik GmbH"],
                ["Customer", "Acme AB"],
                ["Currency", "EUR"],
            ],
            structured_rows=[
                {
                    "Description": "Server Rack",
                    "Qty": "2",
                    "Unit Price": "500.00",
                    "Amount": "1000.00",
                },
                {"Description": "Subtotal", "Qty": "1000.00", "Unit Price": None, "Amount": None},
                {"Description": "Tax", "Qty": "190.00", "Unit Price": None, "Amount": None},
                {"Description": "Total", "Qty": "1190.00", "Unit Price": None, "Amount": None},
            ],
            rows=4,
            empty_rows_skipped=2,
            merged_cells_expanded=0,
            truncated=False,
        )
        heuristic = extract_spreadsheet_heuristic([sheet], settings)
        assert heuristic.complete is True
        assert heuristic.missing_required == []

        provider = ScriptedProvider([])  # empty script: would fail immediately if LLM were called
        outcome = extract_spreadsheet([sheet], provider, settings, lambda _a: None)
        assert outcome.source == "spreadsheet_heuristic"
        assert outcome.attempts == 0
        assert provider.calls == []
        assert outcome.extraction.invoice_number == "INV-XL-01"
        assert outcome.extraction.total == Decimal("1190.00")
        assert outcome.extraction.currency == "EUR"
        assert len(outcome.extraction.line_items) == 1
        assert outcome.extraction.line_items[0].description == "Server Rack"

    def test_incomplete_spreadsheet_falls_back_to_llm_with_column_hints(self) -> None:
        settings = _settings()
        sheet = SheetPage(
            page=PageCreate(
                page_number=1,
                extracted_text=(
                    "Sheet: Data\nRefCode | Vendor | Sum\nX9 | ACME Industrial GmbH | 119.00"
                ),
                extraction_method=ExtractionMethod.SPREADSHEET,
            ),
            sheet_name="Data",
            headers=["RefCode", "Vendor", "Sum"],
            preamble_rows=[],
            structured_rows=[{"RefCode": "X9", "Vendor": "ACME Industrial GmbH", "Sum": "119.00"}],
            rows=1,
            empty_rows_skipped=0,
            merged_cells_expanded=0,
            truncated=False,
        )
        provider = ScriptedProvider([invoice_payload()])
        outcome = extract_spreadsheet(
            [sheet], provider, settings, lambda _a: None, sleep=lambda _s: None
        )
        assert outcome.source == "llm_spreadsheet_fallback"
        assert outcome.attempts == 1
        assert len(provider.calls) == 1
        assert "Spreadsheet header hints" in provider.calls[0]
