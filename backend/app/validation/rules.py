"""Individual validation rule classes using Decimal arithmetic and typed Settings."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import ClassVar

from app.core.config import Settings
from app.domain.enums import IssueSeverity
from app.repositories.inputs import ExtractionCreate, ValidationIssueCreate
from app.validation.base import (
    ValidationContext,
    ValidationRule,
    amount_in_text,
    normalize_text,
    value_in_text,
)

_NUMERIC_FIELD_NAMES = frozenset({"subtotal", "tax", "total"})


def _is_numeric_field(name: str) -> bool:
    return name in _NUMERIC_FIELD_NAMES or name.startswith("line_items[")


def _source_kind(mime_type: str | None, filename: str | None) -> str:
    mime = (mime_type or "").lower()
    ext = (filename or "").rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
    if mime == "application/pdf" or ext == "pdf":
        return "PDF"
    if (
        mime in {
            "text/csv",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        or ext in {"csv", "xls", "xlsx"}
    ):
        return "Excel/CSV"
    if mime.startswith("image/") or ext in {"png", "jpg", "jpeg", "tif", "tiff"}:
        return "Image"
    return "Document"


class MissingRequiredFieldRule(ValidationRule):
    """Flag any field listed in ``VALIDATION_REQUIRED_FIELDS`` that is null or empty."""

    code: ClassVar[str] = "MISSING_REQUIRED_FIELD"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "required field is null or empty"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        for name in settings.validation_required_fields_list:
            value = getattr(ext, name)
            if value is None or value == []:
                reason = ext.field_confidences[name].reason
                issues.append(self._issue(f"required field is null ({reason})", name))
        return issues


class InvalidNumericRule(ValidationRule):
    """Flag negative values (unless allowed), unparsable numbers, and absurd magnitudes."""

    code: ClassVar[str] = "INVALID_NUMERIC"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "numeric field is negative, unparsable, or exceeds plausible bounds"

    def _check_amount(
        self,
        name: str,
        value: Decimal | None,
        settings: Settings,
        issues: list[ValidationIssueCreate],
        *,
        allow_negative: bool,
        max_abs: Decimal,
    ) -> None:
        if value is None:
            return
        if not allow_negative and value < Decimal("0"):
            issues.append(self._issue(f"{name} ({value}) must not be negative", name))
        elif abs(value) > max_abs:
            issues.append(
                self._issue(f"{name} ({value}) exceeds maximum plausible bound ({max_abs})", name)
            )

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        reported: set[str] = set()

        for name in ctx.unparsable_fields:
            if _is_numeric_field(name):
                issues.append(
                    self._issue(f"non-numeric or unparsable value for {name}", name)
                )
                reported.add(name)

        for name, raw in ctx.raw_field_values.items():
            if _is_numeric_field(name) and name not in reported:
                base = name.split("[", 1)[0]
                if base in _NUMERIC_FIELD_NAMES and getattr(ext, base) is None:
                    issues.append(
                        self._issue(f"non-numeric value {raw!r} for {name}", name)
                    )
                    reported.add(name)

        for name in ("subtotal", "tax", "total"):
            self._check_amount(
                name,
                getattr(ext, name),
                settings,
                issues,
                allow_negative=settings.validation_allow_negative_amounts,
                max_abs=settings.validation_max_amount,
            )

        for index, item in enumerate(ext.line_items):
            self._check_amount(
                f"line_items[{index}].quantity",
                item.quantity,
                settings,
                issues,
                allow_negative=False,
                max_abs=settings.validation_max_quantity,
            )
            self._check_amount(
                f"line_items[{index}].unit_price",
                item.unit_price,
                settings,
                issues,
                allow_negative=settings.validation_allow_negative_amounts,
                max_abs=settings.validation_max_amount,
            )
            self._check_amount(
                f"line_items[{index}].amount",
                item.amount,
                settings,
                issues,
                allow_negative=settings.validation_allow_negative_amounts,
                max_abs=settings.validation_max_amount,
            )
        return issues


class InvalidDateRule(ValidationRule):
    """Flag unparsable dates, future dates beyond tolerance, and implausibly old dates."""

    code: ClassVar[str] = "INVALID_DATE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "invoice_date is unparsable, in the future, or implausibly old"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if "invoice_date" in ctx.unparsable_fields:
            reason = ext.field_confidences["invoice_date"].reason or "unparsable date"
            return [self._issue(f"invoice_date is invalid ({reason})", "invoice_date")]

        raw_date = ctx.raw_field_values.get("invoice_date")
        if ext.invoice_date is None and raw_date and raw_date.strip():
            return [
                self._issue(
                    f"invoice_date {raw_date!r} could not be parsed cleanly", "invoice_date"
                )
            ]

        if ext.invoice_date is None:
            return []

        future_limit = ctx.today + timedelta(days=settings.validation_allow_future_date_days)
        if ext.invoice_date > future_limit:
            return [
                self._issue(
                    f"invoice_date {ext.invoice_date} is after {future_limit}", "invoice_date"
                )
            ]

        past_limit = ctx.today - timedelta(days=settings.validation_max_past_date_days)
        if ext.invoice_date.year < settings.validation_min_invoice_year or (
            ext.invoice_date < past_limit
        ):
            return [
                self._issue(
                    f"invoice_date {ext.invoice_date} is implausibly old "
                    f"(min year {settings.validation_min_invoice_year}, earliest {past_limit})",
                    "invoice_date",
                )
            ]
        return []


class LineItemMathRule(ValidationRule):
    """Check ``quantity * unit_price == amount`` within ``VALIDATION_AMOUNT_TOLERANCE``."""

    code: ClassVar[str] = "LINE_ITEM_MATH"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "line item quantity * unit_price differs from amount"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        tol = settings.validation_amount_tolerance
        issues: list[ValidationIssueCreate] = []
        for index, item in enumerate(ext.line_items):
            if (
                item.quantity is not None
                and item.unit_price is not None
                and item.amount is not None
            ):
                expected = item.quantity * item.unit_price
                diff = abs(expected - item.amount)
                if diff > tol:
                    issues.append(
                        self._issue(
                            f"line {index + 1}: {item.quantity} x {item.unit_price} = {expected},"
                            f" amount is {item.amount} (diff {diff}, tolerance {tol})",
                            f"line_items[{index}]",
                        )
                    )
        return issues


class SubtotalMismatchRule(ValidationRule):
    """Check ``sum(line_items.amount) == subtotal`` within ``VALIDATION_AMOUNT_TOLERANCE``."""

    code: ClassVar[str] = "SUBTOTAL_MISMATCH"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "line item amounts do not sum to subtotal"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        tol = settings.validation_amount_tolerance
        amounts = [item.amount for item in ext.line_items]
        if ext.subtotal is not None and amounts and all(a is not None for a in amounts):
            line_sum = sum((a for a in amounts if a is not None), Decimal("0"))
            diff = abs(line_sum - ext.subtotal)
            if diff > tol:
                return [
                    self._issue(
                        f"line items sum to {line_sum}, subtotal is {ext.subtotal} "
                        f"(diff {diff}, tolerance {tol})",
                        "subtotal",
                    )
                ]
        return []


class TotalMismatchRule(ValidationRule):
    """Check ``subtotal + tax == total`` within ``VALIDATION_AMOUNT_TOLERANCE``."""

    code: ClassVar[str] = "TOTAL_MISMATCH"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = "subtotal + tax differs from total"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        tol = settings.validation_amount_tolerance
        if ext.subtotal is not None and ext.tax is not None and ext.total is not None:
            diff = abs(ext.subtotal + ext.tax - ext.total)
            if diff > tol:
                return [
                    self._issue(
                        f"subtotal ({ext.subtotal}) + tax ({ext.tax}) = {ext.subtotal + ext.tax}, "
                        f"but total is {ext.total} (diff {diff}, tolerance {tol})",
                        "total",
                    )
                ]
        return []


class TaxRateSuspiciousRule(ValidationRule):
    """Flag effective ``tax / subtotal`` outside ``[VALIDATION_TAX_RATE_MIN, MAX]``."""

    code: ClassVar[str] = "TAX_RATE_SUSPICIOUS"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "effective tax rate is outside configured range"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if ext.subtotal is None or ext.tax is None:
            return []
        if ext.subtotal == Decimal("0"):
            if ext.tax > Decimal("0"):
                return [
                    self._issue(
                        f"positive tax ({ext.tax}) charged on zero subtotal", "tax"
                    )
                ]
            return []
        if ext.subtotal < Decimal("0"):
            return []
        rate = ext.tax / ext.subtotal
        if not settings.validation_tax_rate_min <= rate <= settings.validation_tax_rate_max:
            return [
                self._issue(
                    f"tax rate {rate:.4f} outside [{settings.validation_tax_rate_min}, "
                    f"{settings.validation_tax_rate_max}]",
                    "tax",
                )
            ]
        return []


class DuplicateInvoiceRule(ValidationRule):
    """Detect exact duplicates, identical SHA-256 files, and supplier+date+total matches."""

    code: ClassVar[str] = "DUPLICATE_INVOICE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "document duplicates an existing invoice or file"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        seen_docs: set[object] = set()

        if ctx.duplicates:
            seen_docs.update(d.document_id for d in ctx.duplicates)
            ids = ", ".join(str(d.document_id) for d in ctx.duplicates)
            issues.append(
                self._issue(
                    f"same invoice_number and supplier as document(s): {ids}",
                    "invoice_number",
                )
            )

        sha_peers = [
            doc_id for doc_id in ctx.sha256_duplicates if doc_id != ctx.document_id
        ]
        if sha_peers:
            seen_docs.update(sha_peers)
            ids = ", ".join(str(doc_id) for doc_id in sha_peers)
            issues.append(
                self._issue(f"identical file sha256 to document(s): {ids}", None)
            )

        tol = settings.validation_amount_tolerance
        near_matches = []
        for cand in ctx.near_duplicates:
            if cand.document_id in seen_docs or cand.document_id == ctx.document_id:
                continue
            if ext.currency and cand.currency and ext.currency != cand.currency:
                continue
            if (
                ext.total is not None
                and cand.total is not None
                and abs(ext.total - cand.total) > tol
            ):
                continue
            near_matches.append(cand)

        if near_matches:
            ids = ", ".join(str(c.document_id) for c in near_matches)
            issues.append(
                self._issue(
                    f"near-duplicate on supplier + date + total matching document(s): {ids}",
                    "total",
                )
            )
        return issues


class LowConfidenceFieldRule(ValidationRule):
    """Flag non-null fields whose confidence falls below ``EXTRACTION_CONFIDENCE_CUTOFF``."""

    code: ClassVar[str] = "LOW_CONFIDENCE_FIELD"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "extracted field confidence below cutoff"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        for name, entry in ext.field_confidences.items():
            value = getattr(ext, name)
            if value is None or value == []:
                continue
            if entry.confidence < settings.extraction_confidence_cutoff:
                issues.append(
                    self._issue(
                        f"confidence {entry.confidence:.2f} < cutoff "
                        f"{settings.extraction_confidence_cutoff}",
                        name,
                    )
                )
        return issues


class BelowReviewConfidenceRule(ValidationRule):
    """Informational notice when confidence is between cutoff and review warning threshold."""

    code: ClassVar[str] = "BELOW_REVIEW_CONFIDENCE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.INFO
    message: ClassVar[str] = "extracted field confidence below review warning threshold"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        for name, entry in ext.field_confidences.items():
            value = getattr(ext, name)
            if value is None or value == []:
                continue
            if (
                settings.extraction_confidence_cutoff
                <= entry.confidence
                < settings.extraction_low_confidence_warning
            ):
                issues.append(
                    self._issue(
                        f"confidence {entry.confidence:.2f} < "
                        f"{settings.extraction_low_confidence_warning}",
                        name,
                    )
                )
        return issues


class LowOcrConfidenceRule(ValidationRule):
    """Flag pages whose mean OCR confidence falls below ``OCR_MIN_CONFIDENCE_WARNING``."""

    code: ClassVar[str] = "LOW_OCR_CONFIDENCE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "OCR page confidence below threshold"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if not ctx.low_ocr_pages:
            return []
        pages = ", ".join(str(p) for p in ctx.low_ocr_pages[:50])
        return [
            self._issue(
                f"OCR confidence below {settings.ocr_min_confidence_warning} on page(s): {pages}"
            )
        ]


class CrossDocMismatchRule(ValidationRule):
    """Reconcile same-invoice-number documents (PDF vs PDF, PDF vs Excel/CSV)."""

    code: ClassVar[str] = "CROSS_DOC_MISMATCH"
    severity: ClassVar[IssueSeverity] = IssueSeverity.ERROR
    message: ClassVar[str] = (
        "extracted fields conflict with another document sharing invoice_number"
    )

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if not ctx.cross_doc_matches:
            return []
        issues: list[ValidationIssueCreate] = []
        current_kind = _source_kind(ctx.document_mime_type, ctx.document_filename)
        tol = settings.validation_amount_tolerance

        for peer in ctx.cross_doc_matches:
            if peer.document_id == ctx.document_id:
                continue
            peer_kind = _source_kind(peer.mime_type, peer.original_filename)
            pair_label = f"{current_kind} vs {peer_kind} ({peer.original_filename})"

            currency_conflict = (
                ext.currency is not None
                and peer.currency is not None
                and ext.currency != peer.currency
            )
            if currency_conflict:
                issues.append(
                    self._issue(
                        f"{pair_label}: currency {ext.currency} != {peer.currency}",
                        "currency",
                    )
                )

            if (
                not currency_conflict
                and ext.total is not None
                and peer.total is not None
            ):
                diff = abs(ext.total - peer.total)
                if diff > tol:
                    issues.append(
                        self._issue(
                            f"{pair_label}: total {ext.total} != {peer.total} "
                            f"(diff {diff}, tolerance {tol})",
                            "total",
                        )
                    )

            if (
                ext.invoice_date is not None
                and peer.invoice_date is not None
                and ext.invoice_date != peer.invoice_date
            ):
                issues.append(
                    self._issue(
                        f"{pair_label}: invoice_date {ext.invoice_date} != {peer.invoice_date}",
                        "invoice_date",
                    )
                )

            if (
                ext.supplier_name is not None
                and peer.supplier_name is not None
                and normalize_text(ext.supplier_name) != normalize_text(peer.supplier_name)
            ):
                issues.append(
                    self._issue(
                        f"{pair_label}: supplier_name {ext.supplier_name!r} != "
                        f"{peer.supplier_name!r}",
                        "supplier_name",
                    )
                )
        return issues


class ValueNotInSourceRule(ValidationRule):
    """Flag key fields whose extracted value cannot be located in the document source text."""

    code: ClassVar[str] = "VALUE_NOT_IN_SOURCE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "extracted value does not appear in source text"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if not settings.validation_source_grounding_enabled or not ctx.source_text.strip():
            return []
        issues: list[ValidationIssueCreate] = []
        if ext.invoice_number and not value_in_text(ext.invoice_number, ctx.source_text):
            issues.append(
                self._issue(
                    "extracted invoice_number does not appear in the document text",
                    "invoice_number",
                )
            )
        if ext.supplier_name and not value_in_text(ext.supplier_name, ctx.source_text):
            issues.append(
                self._issue(
                    "extracted supplier_name does not appear in the document text",
                    "supplier_name",
                )
            )
        if ext.total is not None and not amount_in_text(ext.total, ctx.source_text):
            issues.append(
                self._issue(
                    f"extracted total {ext.total} does not appear in the document text",
                    "total",
                )
            )
        return issues


class UnparsableLlmValueRule(ValidationRule):
    """Flag non-numeric, non-date LLM values (such as currency) nulled during parsing."""

    code: ClassVar[str] = "UNPARSABLE_LLM_VALUE"
    severity: ClassVar[IssueSeverity] = IssueSeverity.WARNING
    message: ClassVar[str] = "model returned an unparsable value; stored as null"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        issues: list[ValidationIssueCreate] = []
        for name in ctx.unparsable_fields:
            if _is_numeric_field(name) or name == "invoice_date":
                continue
            issues.append(
                self._issue(
                    "model returned a value that could not be parsed; stored as null", name
                )
            )
        return issues


class LlmInputTruncatedRule(ValidationRule):
    """Informational flag when the document exceeded ``LLM_MAX_INPUT_CHARS``."""

    code: ClassVar[str] = "LLM_INPUT_TRUNCATED"
    severity: ClassVar[IssueSeverity] = IssueSeverity.INFO
    message: ClassVar[str] = "document text truncated to LLM input budget"

    def evaluate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        if not ctx.llm_input_truncated:
            return []
        return [
            self._issue(
                f"document text exceeded LLM_MAX_INPUT_CHARS={settings.llm_max_input_chars}; "
                "only the first part was sent to the model"
            )
        ]
