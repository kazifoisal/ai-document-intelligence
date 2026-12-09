"""Validated input models for the repository layer.

These are the *persistence boundary*: anything written to the database passes
through one of these models first, so integrity rules (no floats for money,
honest nulls with reasons, OCR-only confidences, vector shape) are enforced in
one place, in addition to the database CHECK constraints.
"""

from __future__ import annotations

import math
import uuid
from datetime import date
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import Settings
from app.domain.enums import DocumentStatus, ExtractionMethod, IssueSeverity
from app.domain.money import DecimalAmount

# Fields of an extraction that must each carry a confidence entry.
EXTRACTED_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
    "line_items",
)

NonEmptyStr = Annotated[str, Field(min_length=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def _strip_nul(text: str) -> str:
    """PostgreSQL TEXT cannot store NUL bytes (common in PDF text layers); remove them."""
    return text.replace("\x00", "")


class Pagination(_Strict):
    """Bounded limit/offset pagination."""

    limit: int = Field(ge=1)
    offset: int = Field(default=0, ge=0)

    @classmethod
    def from_settings(cls, settings: Settings, limit: int | None = None, offset: int = 0) -> Self:
        """Build pagination using configured defaults; reject limits above the configured max."""
        resolved = settings.db_list_default_limit if limit is None else limit
        if resolved > settings.db_list_max_limit:
            raise ValueError(
                f"limit {resolved} exceeds DB_LIST_MAX_LIMIT={settings.db_list_max_limit}"
            )
        return cls(limit=resolved, offset=offset)


class DocumentCreate(_Strict):
    """A newly uploaded, already-validated file."""

    original_filename: str = Field(min_length=1, max_length=255)
    stored_path: NonEmptyStr
    mime_type: str = Field(min_length=1, max_length=127)
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    status: DocumentStatus = DocumentStatus.QUEUED
    owner_id: uuid.UUID | None = None

    @field_validator("sha256")
    @classmethod
    def _lowercase_sha(cls, value: str) -> str:
        return value.lower()

    @model_validator(mode="after")
    def _initial_status(self) -> Self:
        if self.status is not DocumentStatus.QUEUED:
            raise ValueError("new documents must start in status 'queued'")
        return self


class PageCreate(_Strict):
    """Text extracted from one page/sheet."""

    page_number: int = Field(ge=1)
    extracted_text: str
    extraction_method: ExtractionMethod
    ocr_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("extracted_text")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return _strip_nul(value)

    @model_validator(mode="after")
    def _confidence_only_for_ocr(self) -> Self:
        if self.extraction_method is not ExtractionMethod.OCR and self.ocr_confidence is not None:
            raise ValueError("ocr_confidence is only allowed for extraction_method='ocr'")
        return self


class LineItem(_Strict):
    """One invoice line. Amounts are exact decimals, serialized to JSON as strings."""

    description: str | None = None
    quantity: DecimalAmount = None
    unit_price: DecimalAmount = None
    amount: DecimalAmount = None


class FieldConfidence(_Strict):
    """Confidence in one extracted field, with evidence snippet and optional null/warning reason."""

    confidence: float = Field(ge=0.0, le=1.0)
    evidence: str | None = None
    reason: str | None = None


class ExtractionCreate(_Strict):
    """A structured extraction result (from the LLM or a manual correction).

    Honesty contract (Rule 1): every field in ``EXTRACTED_FIELDS`` must have a
    ``field_confidences`` entry, and every null field must explain *why* it is null.
    """

    invoice_number: str | None = Field(default=None, max_length=128)
    invoice_date: date | None = None
    supplier_name: str | None = Field(default=None, max_length=255)
    customer_name: str | None = Field(default=None, max_length=255)
    subtotal: DecimalAmount = None
    tax: DecimalAmount = None
    total: DecimalAmount = None
    currency: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    field_confidences: dict[str, FieldConfidence]
    raw_llm_prompt: str | None = None
    raw_llm_output: str | None = None
    is_manual_correction: bool = False
    corrected_by: str | None = Field(default=None, max_length=255)

    @field_validator("currency")
    @classmethod
    def _iso_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha() or not normalized.isascii():
            raise ValueError(f"currency must be a 3-letter ISO 4217 code, got {value!r}")
        return normalized

    @field_validator("raw_llm_prompt", "raw_llm_output")
    @classmethod
    def _clean_raw(cls, value: str | None) -> str | None:
        return None if value is None else _strip_nul(value)

    @model_validator(mode="after")
    def _honesty_contract(self) -> Self:
        unknown = set(self.field_confidences) - set(EXTRACTED_FIELDS)
        if unknown:
            raise ValueError(f"field_confidences has unknown fields: {sorted(unknown)}")
        missing = [f for f in EXTRACTED_FIELDS if f not in self.field_confidences]
        if missing:
            raise ValueError(f"field_confidences is missing entries for: {missing}")
        for name in EXTRACTED_FIELDS:
            value: Any = getattr(self, name)
            is_empty = value is None or (name == "line_items" and len(value) == 0)
            reason = self.field_confidences[name].reason
            if is_empty and not (reason and reason.strip()):
                raise ValueError(f"field '{name}' is empty, so its confidence entry needs a reason")
        if self.is_manual_correction and not (self.corrected_by and self.corrected_by.strip()):
            raise ValueError("manual corrections must record corrected_by")
        if not self.is_manual_correction and self.corrected_by is not None:
            raise ValueError("corrected_by is only allowed on manual corrections")
        return self


class ValidationIssueCreate(_Strict):
    """A rule violation found during validation."""

    rule_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
    severity: IssueSeverity
    field: str | None = Field(default=None, max_length=128)
    message: NonEmptyStr


class EmbeddingCreate(_Strict):
    """A text chunk and its embedding vector."""

    chunk_index: int = Field(ge=0)
    page_number: int | None = Field(default=None, ge=1)
    chunk_text: NonEmptyStr
    embedding: list[float] = Field(min_length=1)
    embedding_model: str = Field(min_length=1, max_length=255)

    @field_validator("chunk_text")
    @classmethod
    def _clean_chunk(cls, value: str) -> str:
        cleaned = _strip_nul(value)
        if not cleaned.strip():
            raise ValueError("chunk_text must not be blank")
        return cleaned

    @field_validator("embedding")
    @classmethod
    def _finite_vector(cls, value: list[float]) -> list[float]:
        if not all(math.isfinite(x) for x in value):
            raise ValueError("embedding contains NaN or infinite values")
        return value
