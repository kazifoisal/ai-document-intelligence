"""Core abstractions, context models, and text/number grounding helpers for validation."""

from __future__ import annotations

import re
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import ClassVar

from app.core.config import Settings
from app.domain.enums import IssueSeverity
from app.repositories.inputs import ExtractionCreate, ValidationIssueCreate

_NUMBER_TOKEN = re.compile(r"-?\d[\d.,'\u00a0 ]*\d|-?\d")
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class DuplicateCandidate:
    """Latest extraction of another document that shares an invoice identity."""

    document_id: uuid.UUID
    extraction_id: uuid.UUID
    version: int
    invoice_number: str
    supplier_name: str | None
    invoice_date: date | None
    total: Decimal | None


@dataclass(frozen=True, slots=True)
class NearDuplicateCandidate:
    """Latest extraction of another document matching supplier + date + approximate total."""

    document_id: uuid.UUID
    extraction_id: uuid.UUID
    version: int
    invoice_number: str | None
    supplier_name: str | None
    invoice_date: date | None
    total: Decimal | None
    currency: str | None


@dataclass(frozen=True, slots=True)
class CrossDocCandidate:
    """Latest extraction of another document matched by invoice number for reconciliation."""

    document_id: uuid.UUID
    extraction_id: uuid.UUID
    version: int
    original_filename: str
    mime_type: str
    invoice_number: str | None
    supplier_name: str | None
    invoice_date: date | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None


@dataclass(frozen=True, slots=True)
class ValidationContext:
    """All external facts needed by validation rules beyond the extraction itself."""

    source_text: str
    today: date
    duplicates: Sequence[DuplicateCandidate] = ()
    low_ocr_pages: Sequence[int] = ()
    unparsable_fields: Sequence[str] = ()
    llm_input_truncated: bool = False
    document_id: uuid.UUID | None = None
    document_mime_type: str | None = None
    document_filename: str | None = None
    sha256_duplicates: Sequence[uuid.UUID] = ()
    near_duplicates: Sequence[NearDuplicateCandidate] = ()
    cross_doc_matches: Sequence[CrossDocCandidate] = ()
    raw_field_values: Mapping[str, str] = field(default_factory=dict)


class ValidationRule(ABC):
    """Base class for deterministic validation rules evaluated by ``ValidationEngine``."""

    code: ClassVar[str]
    severity: ClassVar[IssueSeverity]
    message: ClassVar[str]

    def _issue(
        self, message: str | None = None, field: str | None = None
    ) -> ValidationIssueCreate:
        """Build a typed ``ValidationIssueCreate`` using this rule's code and severity."""
        return ValidationIssueCreate(
            rule_code=self.code,
            severity=self.severity,
            field=field,
            message=message or self.message,
        )

    @abstractmethod
    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        """Return all issues raised by this rule (possibly empty)."""


def normalize_text(text: str) -> str:
    """Collapse whitespace and casefold for deterministic text comparison."""
    return _WHITESPACE.sub(" ", text).strip().casefold()


def _number_variants(token: str) -> set[Decimal]:
    """Interpret a number token under both decimal-separator conventions."""
    cleaned = token.replace("\u00a0", "").replace(" ", "").replace("'", "")
    variants: set[Decimal] = set()
    for thousands, decimal_sep in ((",", "."), (".", ",")):
        candidate = cleaned.replace(thousands, "").replace(decimal_sep, ".")
        try:
            variants.add(Decimal(candidate))
        except InvalidOperation:
            continue
    return variants


def amount_in_text(amount: Decimal, text: str) -> bool:
    """Return True if ``amount`` appears as a number token in ``text``."""
    for token in _NUMBER_TOKEN.findall(text):
        if any(v == amount for v in _number_variants(token)):
            return True
    return False


def value_in_text(value: str, text: str) -> bool:
    """Case/whitespace-insensitive containment; also tries without inner spaces."""
    needle = normalize_text(value)
    haystack = normalize_text(text)
    return needle in haystack or needle.replace(" ", "") in haystack.replace(" ", "")
