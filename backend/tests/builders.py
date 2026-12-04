"""Shared builders for repository input models (test-only data)."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from app.repositories.inputs import EXTRACTED_FIELDS, DocumentCreate, ExtractionCreate


def full_confidences(**overrides: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Confidence entries for every extracted field (with reasons, so nulls are allowed)."""
    base: dict[str, dict[str, Any]] = {
        name: {"confidence": 0.9, "reason": "test fixture"} for name in EXTRACTED_FIELDS
    }
    base.update(overrides)
    return base


def extraction_input(**overrides: Any) -> ExtractionCreate:
    """A valid ExtractionCreate; override any field via keyword arguments."""
    data: dict[str, Any] = {
        "invoice_number": "INV-001",
        "supplier_name": "ACME GmbH",
        "customer_name": "Globex Ltd",
        "subtotal": "100.00",
        "tax": "19.00",
        "total": "119.00",
        "currency": "EUR",
        "line_items": [
            {"description": "Widget", "quantity": "2", "unit_price": "50.00", "amount": "100.00"}
        ],
        "field_confidences": full_confidences(),
    }
    data.update(overrides)
    return ExtractionCreate.model_validate(data)


def document_input(**overrides: Any) -> DocumentCreate:
    """A valid DocumentCreate with a unique stored path and hash."""
    token = uuid.uuid4().hex
    data: dict[str, Any] = {
        "original_filename": "invoice.pdf",
        "stored_path": f"/data/uploads/{token}.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
    }
    data.update(overrides)
    return DocumentCreate.model_validate(data)
