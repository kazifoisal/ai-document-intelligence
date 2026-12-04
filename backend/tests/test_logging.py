"""Tests for structured logging and Rule 4 document-content redaction."""

from __future__ import annotations

from app.core.logging import (
    REDACTED_PLACEHOLDER,
    configure_logging,
    get_logger,
    redact_sensitive_fields,
)


def test_redact_sensitive_fields_strips_document_contents_and_secrets() -> None:
    """Sensitive document text and credential keys must always be redacted."""
    event = {
        "event": "stage_completed",
        "document_id": "doc-123",
        "raw_text": "Confidential invoice body $12,345",
        "extracted_text": "Line item details",
        "gemini_api_key": "secret-key",
        "stage": "ocr_extraction",
    }
    sanitized = redact_sensitive_fields(None, "info", dict(event))

    assert sanitized["document_id"] == "doc-123"
    assert sanitized["stage"] == "ocr_extraction"
    assert sanitized["raw_text"] == REDACTED_PLACEHOLDER
    assert sanitized["extracted_text"] == REDACTED_PLACEHOLDER
    assert sanitized["gemini_api_key"] == REDACTED_PLACEHOLDER


def test_configure_logging_returns_bound_logger() -> None:
    """Configuring JSON and console logging must succeed cleanly."""
    configure_logging(log_level="INFO", log_format="json")
    logger = get_logger("tests.logging")
    assert logger is not None

    configure_logging(log_level="DEBUG", log_format="console")
    logger_console = get_logger("tests.logging.console")
    assert logger_console is not None
