"""Pydantic output schemas and dataclasses for invoice extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domain.errors import ErrorCode
from app.extraction.providers import LLMResponse
from app.repositories.inputs import ExtractionCreate


class LLMField(BaseModel):
    """One extracted field as returned by the LLM, with confidence and verbatim evidence."""

    model_config = ConfigDict(extra="forbid")

    value: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: str | None = None
    reason: str | None = None


class LLMLineItem(BaseModel):
    """One invoice line item as returned by the LLM."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    evidence: str | None = None


class LLMInvoice(BaseModel):
    """Response schema sent to the LLM provider (JSON-schema constrained)."""

    model_config = ConfigDict(extra="forbid")

    invoice_number: LLMField
    invoice_date: LLMField
    supplier_name: LLMField
    customer_name: LLMField
    subtotal: LLMField
    tax: LLMField
    total: LLMField
    currency: LLMField
    line_items: list[LLMLineItem]
    line_items_confidence: float = Field(ge=0.0, le=1.0)
    line_items_evidence: str | None = None
    line_items_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PageText:
    """Single extracted document page supplied to boundary detection and chunking."""

    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class InvoiceSegment:
    """Contiguous range of pages belonging to a single logical invoice inside a document."""

    index: int
    page_start: int
    page_end: int
    pages: list[PageText]
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class PromptInput:
    """Document or chunk text prepared for the extraction prompt."""

    text: str
    truncated: bool
    pages_included: int
    extra_hints: str | None = None


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    """Outcome of one LLM extraction attempt (recorded in ``processing_history``)."""

    attempt: int
    succeeded: bool
    will_retry: bool
    error_code: ErrorCode | None
    error: str | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    started_at: datetime
    finished_at: datetime
    input_chars: int | None = None
    pages_included: int | None = None
    input_truncated: bool = False


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    """Successful extraction for one invoice plus audit metadata."""

    extraction: ExtractionCreate
    response: LLMResponse | None
    attempts: int
    nulls_from_parsing: list[str]
    source: str = "llm"
    hallucination_flagged_fields: list[str] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    source_text: str = ""
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class DocumentExtractionResult:
    """All invoice extractions produced for a document (one per detected invoice)."""

    invoices: list[ExtractionOutcome]
    truncated: bool
    pages_included: int
    source_texts: list[str]


class ExtractionFailedError(Exception):
    """All attempts failed (or a non-retryable error occurred)."""

    def __init__(self, code: ErrorCode, message: str, attempts: int) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.message = message
        self.attempts = attempts
