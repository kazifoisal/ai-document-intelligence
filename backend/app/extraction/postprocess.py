"""Deterministic post-processing: locale numbers, date/currency normalization, and grounding."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.config import Settings
from app.domain.money import parse_decimal
from app.extraction.validation_rules import amount_in_text, value_in_text

_WHITESPACE = re.compile(r"\s+")
_EDGE_PUNCT = re.compile(r"[:;|,\-]+")
_STRICT_US_GROUPED = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_STRICT_EU_GROUPED = re.compile(r"^\d{1,3}(?:\.\d{3})+$")
_THOUSANDS_SUFFIX = re.compile(r"^\d{3}$")

_CURRENCY_TOKEN_RE = re.compile(
    r"(?:USD|EUR|GBP|CAD|AUD|NZD|CHF|JPY|CNY|RMB|INR|SEK|NOK|DKK|PLN|CZK|HUF|RON|BRL|MXN|SGD|HKD|KRW|ZAR|TRY|AED|SAR|THB|MYR|IDR|PHP|ILS|"
    r"US\$|CA\$|AU\$|A\$|C\$|SFr\.?|CHF|€|£|\$|¥|₹)",
    re.IGNORECASE,
)

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "januar": 1,
    "janvier": 1,
    "feb": 2,
    "february": 2,
    "februar": 2,
    "fevrier": 2,
    "février": 2,
    "mar": 3,
    "march": 3,
    "maerz": 3,
    "märz": 3,
    "mars": 3,
    "apr": 4,
    "april": 4,
    "avril": 4,
    "may": 5,
    "mai": 5,
    "jun": 6,
    "june": 6,
    "juni": 6,
    "juin": 6,
    "jul": 7,
    "july": 7,
    "juli": 7,
    "juillet": 7,
    "aug": 8,
    "august": 8,
    "aout": 8,
    "août": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "septembre": 9,
    "oct": 10,
    "october": 10,
    "oktober": 10,
    "octobre": 10,
    "nov": 11,
    "november": 11,
    "novembre": 11,
    "dec": 12,
    "december": 12,
    "dezember": 12,
    "decembre": 12,
    "décembre": 12,
}

_ISO_DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
_DMY_OR_MDY_RE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})$")
_DAY_MONTH_YEAR_RE = re.compile(r"^(\d{1,2})[\s.,\-]+([^\W\d_]+)[\s.,\-]+(\d{2}|\d{4})$")
_MONTH_DAY_YEAR_RE = re.compile(
    r"^([^\W\d_]+)[\s.,\-]+(\d{1,2})(?:st|nd|rd|th)?[\s.,\-]+(\d{2}|\d{4})$"
)

ISO_4217_CODES: frozenset[str] = frozenset(
    {
        "AED",
        "ARS",
        "AUD",
        "BGN",
        "BRL",
        "CAD",
        "CHF",
        "CLP",
        "CNY",
        "COP",
        "CZK",
        "DKK",
        "EGP",
        "EUR",
        "GBP",
        "HKD",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "JPY",
        "KRW",
        "MXN",
        "MYR",
        "NGN",
        "NOK",
        "NZD",
        "PEN",
        "PHP",
        "PLN",
        "RON",
        "SAR",
        "SEK",
        "SGD",
        "THB",
        "TRY",
        "TWD",
        "USD",
        "VND",
        "ZAR",
    }
)

_UNAMBIGUOUS_CURRENCIES: dict[str, str] = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "pound": "GBP",
    "pounds": "GBP",
    "sterling": "GBP",
    "us$": "USD",
    "usd$": "USD",
    "u.s.$": "USD",
    "us dollar": "USD",
    "us dollars": "USD",
    "u.s. dollar": "USD",
    "u.s. dollars": "USD",
    "ca$": "CAD",
    "cad$": "CAD",
    "canadian dollar": "CAD",
    "canadian dollars": "CAD",
    "au$": "AUD",
    "aud$": "AUD",
    "australian dollar": "AUD",
    "australian dollars": "AUD",
    "sfr": "CHF",
    "sfr.": "CHF",
    "swiss franc": "CHF",
    "swiss francs": "CHF",
    "yen": "JPY",
    "japanese yen": "JPY",
    "yuan": "CNY",
    "rmb": "CNY",
    "₹": "INR",
    "inr": "INR",
    "rupee": "INR",
    "rupees": "INR",
}

_AMBIGUOUS_CURRENCY_TOKENS: frozenset[str] = frozenset({"$", "¥", "kr"})


def _normalize_grouped_number(body: str) -> str | None:
    """Normalize US (``1,234.56``) and European (``1.234,56``) separators without floats."""
    has_comma = "," in body
    has_dot = "." in body
    if not has_comma and not has_dot:
        return body

    if has_comma and has_dot:
        last_comma = body.rfind(",")
        last_dot = body.rfind(".")
        if last_dot > last_comma:
            int_part, dec_part = body[:last_dot], body[last_dot + 1 :]
            if not _STRICT_US_GROUPED.match(int_part) or not dec_part.isdigit():
                return None
            return f"{int_part.replace(',', '')}.{dec_part}"
        int_part, dec_part = body[:last_comma], body[last_comma + 1 :]
        if not _STRICT_EU_GROUPED.match(int_part) or not dec_part.isdigit():
            return None
        return f"{int_part.replace('.', '')}.{dec_part}"

    if has_comma:
        parts = body.split(",")
        if len(parts) == 2:
            left, right = parts
            if not left.isdigit() or not right.isdigit():
                return None
            if len(right) == 3 and 1 <= len(left) <= 3 and left != "0":
                return f"{left}{right}"
            return f"{left}.{right}"
        if _STRICT_US_GROUPED.match(body):
            return body.replace(",", "")
        return None

    parts = body.split(".")
    if len(parts) == 2:
        left, right = parts
        if not left.isdigit() or not right.isdigit():
            return None
        return body
    if _STRICT_EU_GROUPED.match(body):
        return body.replace(".", "")
    return None


def parse_locale_decimal(raw: str | None) -> tuple[Decimal | None, str | None]:
    """Parse US/EU formatted numeric strings into an exact ``Decimal``."""
    if raw is None:
        return None, None
    text = raw.strip()
    if not text:
        return None, None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    text = _CURRENCY_TOKEN_RE.sub("", text).strip()
    if text.startswith("-"):
        negative = not negative
        text = text[1:].strip()
    elif text.startswith("+"):
        text = text[1:].strip()

    body = text.replace("\u00a0", "").replace(" ", "").replace("'", "").replace("_", "")
    if not body or not any(ch.isdigit() for ch in body):
        return None, f"unparsable amount from model: {raw[:40]!r}"

    normalized = _normalize_grouped_number(body)
    if normalized is None:
        return None, f"unparsable amount from model: {raw[:40]!r}"

    signed = f"-{normalized}" if negative else normalized
    try:
        return parse_decimal(signed), None
    except ValueError:
        return None, f"unparsable amount from model: {raw[:40]!r}"


def _expand_year(year_str: str) -> int:
    year = int(year_str)
    if len(year_str) == 2:
        return 2000 + year
    return year


def _safe_date(year: int, month: int, day: int, raw: str) -> tuple[date | None, str | None]:
    try:
        return date(year, month, day), None
    except ValueError:
        return None, f"invalid calendar date from model: {raw[:40]!r}"


def normalize_date(raw: str | None) -> tuple[date | None, str | None]:
    """Parse unambiguous dates into ``datetime.date``; return null + reason on ambiguity."""
    if raw is None:
        return None, None
    text = _WHITESPACE.sub(" ", raw.strip())
    if not text:
        return None, None

    iso_match = _ISO_DATE_RE.match(text)
    if iso_match:
        y, m, d = (int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        return _safe_date(y, m, d, text)

    dmy_match = _DMY_OR_MDY_RE.match(text)
    if dmy_match:
        first, second = int(dmy_match.group(1)), int(dmy_match.group(2))
        year = _expand_year(dmy_match.group(3))
        if first > 12 and 1 <= second <= 12:
            return _safe_date(year, second, first, text)
        if second > 12 and 1 <= first <= 12:
            return _safe_date(year, first, second, text)
        if first == second and 1 <= first <= 12:
            return _safe_date(year, first, second, text)
        if 1 <= first <= 12 and 1 <= second <= 12:
            return None, f"ambiguous date (day/month order unclear): {raw[:40]!r}"
        return None, f"invalid calendar date from model: {raw[:40]!r}"

    day_mon = _DAY_MONTH_YEAR_RE.match(text)
    if day_mon:
        day = int(day_mon.group(1))
        month = _MONTHS.get(day_mon.group(2).casefold())
        year = _expand_year(day_mon.group(3))
        if month is not None:
            return _safe_date(year, month, day, text)

    mon_day = _MONTH_DAY_YEAR_RE.match(text)
    if mon_day:
        month = _MONTHS.get(mon_day.group(1).casefold())
        day = int(mon_day.group(2))
        year = _expand_year(mon_day.group(3))
        if month is not None:
            return _safe_date(year, month, day, text)

    return None, f"unparsable date from model: {raw[:40]!r}"


def normalize_currency(raw: str | None) -> tuple[str | None, str | None]:
    """Normalize ISO codes and unambiguous currency symbols/names to uppercase ISO 4217."""
    if raw is None:
        return None, None
    cleaned = _WHITESPACE.sub(" ", raw.strip())
    if not cleaned:
        return None, None

    lowered = cleaned.casefold()
    if lowered in _AMBIGUOUS_CURRENCY_TOKENS:
        return None, f"ambiguous currency symbol {cleaned[:10]!r} (cannot assume ISO 4217)"
    if lowered in _UNAMBIGUOUS_CURRENCIES:
        return _UNAMBIGUOUS_CURRENCIES[lowered], None

    upper = cleaned.upper()
    if len(upper) == 3 and upper.isascii() and upper.isalpha() and upper in ISO_4217_CODES:
        return upper, None

    # Handle inputs like "EUR (€)" or "USD ($)" where an explicit 3-letter ISO code is present.
    for token in re.findall(r"\b[A-Za-z]{3}\b", upper):
        if token in ISO_4217_CODES:
            return token, None

    return None, f"model returned non-ISO currency {cleaned[:20]!r}"


def evidence_in_source(evidence: str, source_text: str) -> bool:
    """Return True if ``evidence`` is present verbatim (up to whitespace/edge punctuation)."""
    needle = _WHITESPACE.sub(" ", evidence).strip().casefold()
    if not needle or not source_text.strip():
        return False
    haystack = _WHITESPACE.sub(" ", source_text).strip().casefold()
    if needle in haystack:
        return True
    relaxed_needle = _WHITESPACE.sub(" ", _EDGE_PUNCT.sub(" ", needle)).strip()
    relaxed_hay = _WHITESPACE.sub(" ", _EDGE_PUNCT.sub(" ", haystack)).strip()
    return bool(relaxed_needle) and relaxed_needle in relaxed_hay


def _value_is_grounded(name: str, value: Any, source_text: str) -> bool:
    if isinstance(value, Decimal):
        return amount_in_text(value, source_text)
    if isinstance(value, date):
        variants = (
            value.isoformat(),
            f"{value.day:02d}/{value.month:02d}/{value.year}",
            f"{value.month:02d}/{value.day:02d}/{value.year}",
            f"{value.day}/{value.month}/{value.year}",
            f"{value.month}/{value.day}/{value.year}",
            f"{value.day:02d}.{value.month:02d}.{value.year}",
            value.strftime("%d %b %Y"),
            value.strftime("%b %d, %Y"),
            value.strftime("%B %d, %Y"),
        )
        return any(value_in_text(v, source_text) for v in variants)
    if name == "currency" and isinstance(value, str):
        if value_in_text(value, source_text):
            return True
        symbol_hints = {"EUR": ("€", "euro"), "GBP": ("£", "sterling"), "INR": ("₹", "rupee")}
        return any(sym in source_text.casefold() for sym in symbol_hints.get(value, ()))
    if name == "line_items" and isinstance(value, list):
        return any(
            (item.get("description") and value_in_text(str(item["description"]), source_text))
            or (
                isinstance(item.get("amount"), Decimal)
                and amount_in_text(item["amount"], source_text)
            )
            for item in value
        )
    if isinstance(value, str):
        return value_in_text(value, source_text)
    return True


def _downgrade_confidence(
    entry: dict[str, Any], reason: str, settings: Settings
) -> None:
    orig = float(entry.get("confidence", 0.0))
    lowered = min(
        orig * settings.extraction_hallucination_confidence_penalty,
        settings.extraction_ungrounded_confidence_cap,
    )
    entry["confidence"] = round(max(0.0, min(1.0, lowered)), 4)
    existing = (entry.get("reason") or "").strip()
    if existing and reason not in existing:
        entry["reason"] = f"{existing}; {reason}"
    else:
        entry["reason"] = existing or reason


def apply_hallucination_guard(
    data: dict[str, Any],
    confidences: dict[str, dict[str, Any]],
    source_text: str,
    settings: Settings,
) -> list[str]:
    """Lower confidence when evidence snippet or extracted value is absent from source text."""
    if not source_text.strip():
        return []
    flagged: list[str] = []
    for name, entry in confidences.items():
        value = data.get(name)
        is_empty = value is None or (name == "line_items" and not value)
        if is_empty:
            continue
        raw_ev = entry.get("evidence")
        evidence = raw_ev.strip() if isinstance(raw_ev, str) else ""
        if evidence:
            if not evidence_in_source(evidence, source_text):
                _downgrade_confidence(
                    entry,
                    "evidence snippet not found in source text (hallucination guard)",
                    settings,
                )
                flagged.append(name)
        elif not _value_is_grounded(name, value, source_text):
            _downgrade_confidence(
                entry,
                "no evidence snippet and value not found in source text (hallucination guard)",
                settings,
            )
            flagged.append(name)
    return flagged
