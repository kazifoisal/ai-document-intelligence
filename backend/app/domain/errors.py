"""Typed processing errors with stable, machine-readable codes.

The ``code`` is what lands in ``documents.error_message`` (prefix) and
``processing_history.error``, so failures can be grouped with plain SQL.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Every explicit failure reason the pipeline can produce."""

    EMPTY_FILE = "empty_file"
    FILE_TOO_LARGE = "file_too_large"
    UNSUPPORTED_FILE_TYPE = "unsupported_file_type"
    CORRUPTED_FILE = "corrupted_file"
    PASSWORD_PROTECTED_PDF = "password_protected_pdf"
    PAGE_LIMIT_EXCEEDED = "page_limit_exceeded"
    EMPTY_DOCUMENT = "empty_document"
    IMAGE_TOO_LARGE = "image_too_large"
    SPREADSHEET_PARSE_ERROR = "spreadsheet_parse_error"
    OCR_FAILED = "ocr_failed"
    FILE_MISSING = "file_missing"
    EMBEDDING_FAILED = "embedding_failed"
    LLM_NOT_CONFIGURED = "llm_not_configured"
    LLM_TIMEOUT = "llm_timeout"
    LLM_RATE_LIMITED = "llm_rate_limited"
    LLM_INVALID_JSON = "llm_invalid_json"
    LLM_PROVIDER_ERROR = "llm_provider_error"
    QUEUE_UNAVAILABLE = "queue_unavailable"
    INTERNAL_ERROR = "internal_error"


class DocumentProcessingError(Exception):
    """A document cannot be processed for a known, explainable reason."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.message = message

    def as_error_text(self) -> str:
        """Render as ``"<code>: <message>"`` for storage."""
        return f"{self.code.value}: {self.message}"
