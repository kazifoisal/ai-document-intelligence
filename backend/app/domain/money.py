"""Exact decimal handling for money and quantities. Floats are rejected outright.

Binary floating point cannot represent most decimal fractions exactly
(``0.1 + 0.2 != 0.3``), so a float reaching the money path is treated as a bug,
not silently converted. Values with more decimal places than the column scale
are rejected rather than rounded, because rounding would alter extracted data.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated

from pydantic import BeforeValidator

MONEY_PRECISION = 18
MONEY_SCALE = 4


def parse_decimal(value: object) -> Decimal | None:
    """Convert ``Decimal | int | str | None`` to an exact ``Decimal`` that fits NUMERIC(18, 4).

    Raises:
        ValueError: for floats/bools, unparsable strings, NaN/Infinity, more than
            ``MONEY_SCALE`` decimal places, or more than ``MONEY_PRECISION`` digits.
    """
    if value is None:
        return None
    if isinstance(value, bool | float):
        raise ValueError(
            "float/bool values are not accepted for decimal amounts; pass Decimal, int or str"
        )
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        try:
            parsed = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError(f"not a valid decimal string: {value!r}") from exc
    else:
        raise ValueError(f"unsupported type for decimal amount: {type(value).__name__}")

    if not parsed.is_finite():
        raise ValueError("decimal amount must be finite")

    sign_digits_exp = parsed.as_tuple()
    exponent = sign_digits_exp.exponent
    assert isinstance(exponent, int)  # finite decimals always have an int exponent
    if exponent < -MONEY_SCALE:
        raise ValueError(f"decimal amount has more than {MONEY_SCALE} decimal places: {parsed}")
    integer_digits = len(sign_digits_exp.digits) + exponent
    if integer_digits > MONEY_PRECISION - MONEY_SCALE:
        raise ValueError(
            f"decimal amount exceeds {MONEY_PRECISION - MONEY_SCALE} integer digits: {parsed}"
        )
    return parsed


DecimalAmount = Annotated[Decimal | None, BeforeValidator(parse_decimal)]
