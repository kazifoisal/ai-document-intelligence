"""Unit tests for exact decimal parsing (money is never float)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.money import parse_decimal


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        (Decimal("12.34"), Decimal("12.34")),
        (10, Decimal("10")),
        ("  1234.5678 ", Decimal("1234.5678")),
        ("-50.00", Decimal("-50.00")),
        ("99999999999999.9999", Decimal("99999999999999.9999")),
    ],
)
def test_valid_values(raw: object, expected: Decimal | None) -> None:
    assert parse_decimal(raw) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (12.34, "float"),
        (True, "float/bool"),
        ("1,234.50", "not a valid decimal"),
        ("abc", "not a valid decimal"),
        ("NaN", "finite"),
        ("Infinity", "finite"),
        ("1.23456", "more than 4 decimal places"),
        ("100000000000000", "integer digits"),
        ([1], "unsupported type"),
    ],
)
def test_invalid_values_are_rejected_not_coerced(raw: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_decimal(raw)
