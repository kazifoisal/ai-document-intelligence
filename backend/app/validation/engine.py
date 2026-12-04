"""Validation engine runner combining registered rule classes."""

from __future__ import annotations

from collections.abc import Sequence

from app.core.config import Settings
from app.domain.enums import IssueSeverity
from app.repositories.inputs import ExtractionCreate, ValidationIssueCreate
from app.validation.base import ValidationContext, ValidationRule
from app.validation.rules import (
    BelowReviewConfidenceRule,
    CrossDocMismatchRule,
    DuplicateInvoiceRule,
    InvalidDateRule,
    InvalidNumericRule,
    LineItemMathRule,
    LlmInputTruncatedRule,
    LowConfidenceFieldRule,
    LowOcrConfidenceRule,
    MissingRequiredFieldRule,
    SubtotalMismatchRule,
    TaxRateSuspiciousRule,
    TotalMismatchRule,
    UnparsableLlmValueRule,
    ValueNotInSourceRule,
)

DEFAULT_RULES: tuple[ValidationRule, ...] = (
    MissingRequiredFieldRule(),
    InvalidNumericRule(),
    InvalidDateRule(),
    LineItemMathRule(),
    SubtotalMismatchRule(),
    TotalMismatchRule(),
    TaxRateSuspiciousRule(),
    LowConfidenceFieldRule(),
    BelowReviewConfidenceRule(),
    ValueNotInSourceRule(),
    DuplicateInvoiceRule(),
    CrossDocMismatchRule(),
    LowOcrConfidenceRule(),
    UnparsableLlmValueRule(),
    LlmInputTruncatedRule(),
)


class ValidationEngine:
    """Runs an ordered sequence of ``ValidationRule`` instances against an extraction."""

    def __init__(self, rules: Sequence[ValidationRule] = DEFAULT_RULES) -> None:
        self.rules = tuple(rules)

    def validate(
        self, ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
    ) -> list[ValidationIssueCreate]:
        """Run every registered rule and collect all raised issues in order."""
        issues: list[ValidationIssueCreate] = []
        for rule in self.rules:
            issues.extend(rule.evaluate(ext, ctx, settings))
        return issues

    def needs_review(
        self,
        issues: Sequence[ValidationIssueCreate],
        ext: ExtractionCreate | None = None,
        settings: Settings | None = None,
    ) -> bool:
        """Return True if any error/warning was raised or any non-null field is low-confidence."""
        if any(i.severity in (IssueSeverity.ERROR, IssueSeverity.WARNING) for i in issues):
            return True
        if ext is not None and settings is not None:
            for name, entry in ext.field_confidences.items():
                val = getattr(ext, name)
                cutoff = settings.extraction_confidence_cutoff
                if val not in (None, []) and entry.confidence < cutoff:
                    return True
        return False


_DEFAULT_ENGINE = ValidationEngine()


def validate_extraction(
    ext: ExtractionCreate, ctx: ValidationContext, settings: Settings
) -> list[ValidationIssueCreate]:
    """Run all default validation rules and return every raised issue."""
    return _DEFAULT_ENGINE.validate(ext, ctx, settings)


def needs_review(
    issues: Sequence[ValidationIssueCreate],
    ext: ExtractionCreate | None = None,
    settings: Settings | None = None,
) -> bool:
    """Return True when the document should transition to ``needs_review``."""
    return _DEFAULT_ENGINE.needs_review(issues, ext=ext, settings=settings)
