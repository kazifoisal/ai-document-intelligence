"""Structured logging setup with defensive document-content redaction.

Rule 4: Never log document contents.
Rule 7: Use structured logging across all backend modules.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

REDACTED_LOG_KEYS: frozenset[str] = frozenset(
    {
        "raw_text",
        "document_content",
        "document_text",
        "extracted_text",
        "file_bytes",
        "raw_bytes",
        "page_text",
        "ocr_text",
        "prompt_text",
        "chunk_content",
        "api_key",
        "gemini_api_key",
        "jwt_secret_key",
        "password",
        "authorization",
    }
)

REDACTED_PLACEHOLDER = "[REDACTED]"


def redact_sensitive_fields(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Strip document contents and secret keys if ever passed to a log call."""
    for key in list(event_dict.keys()):
        if key.lower() in REDACTED_LOG_KEYS:
            event_dict[key] = REDACTED_PLACEHOLDER
    return event_dict


def configure_logging(log_level: str = "INFO", log_format: str = "json") -> None:
    """Configure standard logging and structlog processors for the process."""
    level = getattr(logging, log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_sensitive_fields,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if log_format == "json"
        else structlog.dev.ConsoleRenderer()
    )

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structured logger bound to the given module name."""
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
