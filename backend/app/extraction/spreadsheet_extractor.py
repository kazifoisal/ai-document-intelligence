"""Spreadsheet invoice extraction: column/key-value heuristics first, LLM second."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.extraction.llm_extraction import run_extraction
from app.extraction.postprocess import normalize_currency, normalize_date, parse_locale_decimal
from app.extraction.providers import LLMProvider
from app.extraction.schemas import AttemptRecord, ExtractionOutcome, PromptInput
from app.pipelines.spreadsheet_pipeline import SheetPage
from app.repositories.inputs import EXTRACTED_FIELDS, ExtractionCreate, FieldConfidence, LineItem

_NORMALIZE_KEY_RE = re.compile(r"[^a-z0-9]+")

_METADATA_ALIASES: dict[str, tuple[str, ...]] = {
    "invoice_number": (
        "invoice number",
        "invoice no",
        "invoice #",
        "inv no",
        "inv number",
        "inv #",
        "invoice_number",
        "invoice id",
        "rechnungsnummer",
        "facture no",
    ),
    "invoice_date": (
        "invoice date",
        "inv date",
        "date",
        "issue date",
        "billing date",
        "invoice_date",
        "rechnungsdatum",
        "date facture",
    ),
    "supplier_name": (
        "supplier",
        "supplier name",
        "vendor",
        "vendor name",
        "seller",
        "from",
        "issuer",
        "supplier_name",
        "lieferant",
    ),
    "customer_name": (
        "customer",
        "customer name",
        "buyer",
        "bill to",
        "billed to",
        "client",
        "client name",
        "customer_name",
        "kunde",
    ),
    "subtotal": (
        "subtotal",
        "sub total",
        "sub-total",
        "net amount",
        "net total",
        "amount before tax",
        "zwischensumme",
    ),
    "tax": (
        "tax",
        "vat",
        "gst",
        "hst",
        "sales tax",
        "tax amount",
        "vat amount",
        "mwst",
        "tva",
    ),
    "total": (
        "total",
        "grand total",
        "total amount",
        "amount due",
        "invoice total",
        "balance due",
        "gesamtbetrag",
    ),
    "currency": (
        "currency",
        "curr",
        "currency code",
        "iso currency",
        "waehrung",
        "devise",
    ),
}

_LINE_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "description": (
        "description",
        "item",
        "item description",
        "product",
        "service",
        "line description",
        "name",
        "details",
        "beschreibung",
    ),
    "quantity": ("quantity", "qty", "qnty", "count", "units", "hours", "menge"),
    "unit_price": (
        "unit price",
        "unit_price",
        "price",
        "rate",
        "unit cost",
        "einzelpreis",
    ),
    "amount": (
        "amount",
        "line total",
        "line amount",
        "extended price",
        "net price",
        "total",
        "betrag",
    ),
}


@dataclass(frozen=True, slots=True)
class SpreadsheetHeuristicResult:
    """Outcome of heuristic spreadsheet column and key-value extraction."""

    extraction: ExtractionCreate | None
    complete: bool
    missing_required: list[str]
    column_mapping: dict[str, str]
    hints_text: str
    source_text: str
    nulls_from_parsing: list[str] = field(default_factory=list)


def _norm_key(raw: str) -> str:
    return _NORMALIZE_KEY_RE.sub(" ", raw.casefold()).strip()


def _match_alias(raw: str, aliases: dict[str, tuple[str, ...]]) -> tuple[str, float] | None:
    norm = _norm_key(raw)
    if not norm:
        return None
    for target, candidates in aliases.items():
        if any(norm == c for c in candidates):
            return target, 0.95
    for target, candidates in aliases.items():
        if any(len(c) >= 4 and (c in norm or norm in c) for c in candidates):
            return target, 0.85
    return None


@dataclass(slots=True)
class _CandidateValue:
    field_name: str
    raw_value: str
    confidence: float
    evidence: str
    parsed_value: Any
    parse_error: str | None = None


def _parse_typed_field(
    field_name: str, raw_value: str
) -> tuple[Any, str | None]:
    cleaned = raw_value.strip()
    if not cleaned:
        return None, None
    if field_name in {"subtotal", "tax", "total"}:
        return parse_locale_decimal(cleaned)
    if field_name == "invoice_date":
        return normalize_date(cleaned)
    if field_name == "currency":
        return normalize_currency(cleaned)
    if field_name == "invoice_number":
        return (cleaned[:128], None) if len(cleaned) <= 128 else (None, "value exceeds 128 chars")
    if field_name in {"supplier_name", "customer_name"}:
        return (cleaned[:255], None) if len(cleaned) <= 255 else (None, "value exceeds 255 chars")
    return cleaned, None


def _build_kv_candidate(
    field_name: str, raw_value: str, confidence: float, evidence: str
) -> _CandidateValue:
    parsed, err = _parse_typed_field(field_name, raw_value)
    return _CandidateValue(
        field_name=field_name,
        raw_value=raw_value.strip(),
        confidence=confidence if parsed is not None else 0.0,
        evidence=evidence,
        parsed_value=parsed,
        parse_error=err,
    )


def _scan_sheet(
    sheet: SheetPage,
    candidates: dict[str, list[_CandidateValue]],
    column_mapping: dict[str, str],
    line_items: list[LineItem],
) -> None:
    """Inspect preamble rows, long/wide tables, and summary footer rows of one sheet."""
    # 1. Preamble key-value rows (before the detected header row)
    for row in sheet.preamble_rows:
        non_empty = [c.strip() for c in row if c.strip()]
        if len(non_empty) >= 2:
            matched = _match_alias(non_empty[0], _METADATA_ALIASES)
            if matched is not None:
                target, conf = matched
                column_mapping.setdefault(non_empty[0], target)
                ev = f"{non_empty[0]} | {non_empty[1]}"
                candidates[target].append(_build_kv_candidate(target, non_empty[1], conf, ev))

    headers = sheet.headers
    if not headers:
        return

    norm_headers = [_norm_key(h) for h in headers]

    # 2. Check for long-format row table: field | value [| qty | unit_price | amount]
    if "field" in norm_headers and "value" in norm_headers:
        field_col = headers[norm_headers.index("field")]
        value_col = headers[norm_headers.index("value")]
        qty_col = headers[norm_headers.index("qty")] if "qty" in norm_headers else None
        price_col = (
            headers[norm_headers.index("unit price")] if "unit price" in norm_headers else None
        )
        amt_col = headers[norm_headers.index("amount")] if "amount" in norm_headers else None

        column_mapping.setdefault(field_col, "long_format_field")
        column_mapping.setdefault(value_col, "long_format_value")

        for record in sheet.structured_rows:
            key_raw = (record.get(field_col) or "").strip()
            val_raw = (record.get(value_col) or "").strip()
            if not key_raw:
                continue
            if _norm_key(key_raw) in {"line item", "item", "line"}:
                qty, _ = parse_locale_decimal(record.get(qty_col)) if qty_col else (None, None)
                price, _ = (
                    parse_locale_decimal(record.get(price_col)) if price_col else (None, None)
                )
                amt, _ = parse_locale_decimal(record.get(amt_col)) if amt_col else (None, None)
                line_items.append(
                    LineItem(
                        description=val_raw or None,
                        quantity=qty,
                        unit_price=price,
                        amount=amt,
                    )
                )
                continue
            matched = _match_alias(key_raw, _METADATA_ALIASES)
            if matched is not None and val_raw:
                target, conf = matched
                column_mapping.setdefault(key_raw, target)
                ev = f"{key_raw} | {val_raw}"
                candidates[target].append(_build_kv_candidate(target, val_raw, conf, ev))
        return

    # 3. Map header columns to line-item columns and/or invoice metadata columns
    line_col_map: dict[str, tuple[str, float]] = {}
    meta_col_map: dict[str, tuple[str, float]] = {}

    for col in headers:
        line_match = _match_alias(col, _LINE_COLUMN_ALIASES)
        if line_match is not None:
            lfield, lconf = line_match
            # Avoid treating invoice-level "Total" column as a line amount unless description exists
            if lfield not in line_col_map or lconf > line_col_map[lfield][1]:
                line_col_map[lfield] = (col, lconf)
                column_mapping.setdefault(col, f"line_items.{lfield}")
        meta_match = _match_alias(col, _METADATA_ALIASES)
        if meta_match is not None:
            mfield, mconf = meta_match
            if mfield not in meta_col_map or mconf > meta_col_map[mfield][1]:
                meta_col_map[mfield] = (col, mconf)
                column_mapping.setdefault(col, mfield)

    first_col = headers[0]
    second_col = headers[1] if len(headers) > 1 else None
    has_line_table = "description" in line_col_map and any(
        k in line_col_map for k in ("amount", "unit_price", "quantity")
    )
    if has_line_table:
        line_cols = {col_name for col_name, _ in line_col_map.values()}
        meta_col_map = {
            field: col_info
            for field, col_info in meta_col_map.items()
            if col_info[0] not in line_cols
        }

    for record in sheet.structured_rows:
        # Check whether the row is a key-value footer line (e.g. "Subtotal | 100.00")
        first_val = (record.get(first_col) or "").strip()
        second_val = (record.get(second_col) or "").strip() if second_col else ""
        other_vals = [
            v
            for k, v in record.items()
            if k not in {first_col, second_col} and v and v.strip()
        ]
        if first_val and second_val and not other_vals:
            kv_match = _match_alias(first_val, _METADATA_ALIASES)
            if kv_match is not None:
                target, conf = kv_match
                column_mapping.setdefault(first_val, target)
                ev = f"{first_val} | {second_val}"
                candidates[target].append(_build_kv_candidate(target, second_val, conf, ev))
                continue

        # Capture wide tabular metadata columns
        for mfield, (col, conf) in meta_col_map.items():
            # Skip invoice-level total if mapped to the same column as line_items.amount
            line_amt_col = line_col_map.get("amount", ("", 0.0))[0]
            if mfield == "total" and has_line_table and line_amt_col == col:
                continue
            cell = (record.get(col) or "").strip()
            if cell:
                candidates[mfield].append(
                    _build_kv_candidate(mfield, cell, conf, f"{col}: {cell}")
                )

        # Capture structured line items
        if has_line_table:
            desc_col = line_col_map["description"][0]
            desc = (record.get(desc_col) or "").strip()
            qty_col = line_col_map["quantity"][0] if "quantity" in line_col_map else None
            qty_raw = record.get(qty_col) if qty_col else None
            price_raw = (
                record.get(line_col_map["unit_price"][0]) if "unit_price" in line_col_map else None
            )
            amt_raw = record.get(line_col_map["amount"][0]) if "amount" in line_col_map else None

            qty, _ = parse_locale_decimal(qty_raw)
            price, _ = parse_locale_decimal(price_raw)
            amt, _ = parse_locale_decimal(amt_raw)
            if desc and (qty is not None or price is not None or amt is not None):
                line_items.append(
                    LineItem(description=desc, quantity=qty, unit_price=price, amount=amt)
                )


def extract_spreadsheet_heuristic(
    sheets: Sequence[SheetPage], settings: Settings
) -> SpreadsheetHeuristicResult:
    """Attempt deterministic spreadsheet extraction from normalized ``SheetPage`` objects."""
    source_text = "\n\n".join(sheet.text for sheet in sheets if sheet.text.strip())
    candidates: dict[str, list[_CandidateValue]] = {
        f: [] for f in EXTRACTED_FIELDS if f != "line_items"
    }
    column_mapping: dict[str, str] = {}
    line_items: list[LineItem] = []

    for sheet in sheets:
        _scan_sheet(sheet, candidates, column_mapping, line_items)

    data: dict[str, Any] = {}
    conf: dict[str, FieldConfidence] = {}
    nulls_from_parsing: list[str] = []
    has_conflict = False

    for name, cands in candidates.items():
        if not cands:
            data[name] = None
            conf[name] = FieldConfidence(
                confidence=0.0,
                evidence=None,
                reason=f"no matching column or key-value row found for {name}",
            )
            continue

        valid = [c for c in cands if c.parsed_value is not None]
        if not valid:
            first_err = next((c.parse_error for c in cands if c.parse_error), None)
            if first_err is not None:
                nulls_from_parsing.append(name)
            data[name] = None
            conf[name] = FieldConfidence(
                confidence=0.0,
                evidence=None,
                reason=first_err or f"empty or unparsable value for {name}",
            )
            continue

        distinct_vals = {
            str(v.parsed_value).strip().casefold()
            if isinstance(v.parsed_value, str)
            else v.parsed_value
            for v in valid
        }
        if len(distinct_vals) > 1:
            has_conflict = True

        best = max(valid, key=lambda c: c.confidence)
        data[name] = best.parsed_value
        conf[name] = FieldConfidence(
            confidence=best.confidence,
            evidence=best.evidence,
            reason=None,
        )

    data["line_items"] = line_items
    if line_items:
        sample_desc = next((li.description for li in line_items if li.description), None)
        conf["line_items"] = FieldConfidence(
            confidence=0.90,
            evidence=sample_desc,
            reason=None,
        )
    else:
        conf["line_items"] = FieldConfidence(
            confidence=0.0,
            evidence=None,
            reason="no line item rows matched spreadsheet table heuristics",
        )

    missing_required = [
        req
        for req in settings.validation_required_fields_list
        if data.get(req) is None or data.get(req) == []
    ]
    min_conf = settings.extraction_spreadsheet_heuristic_min_confidence
    low_conf = any(
        data.get(name) not in (None, []) and conf[name].confidence < min_conf
        for name in EXTRACTED_FIELDS
    )
    complete = (
        not missing_required
        and not has_conflict
        and not low_conf
        and not nulls_from_parsing
    )

    hint_lines = [f"- {raw_col} -> {mapped}" for raw_col, mapped in sorted(column_mapping.items())]
    hints_text = "\n".join(hint_lines) if hint_lines else "none"

    extraction = ExtractionCreate(
        **data,
        field_confidences=conf,
        raw_llm_prompt=None,
        raw_llm_output=None,
    )
    return SpreadsheetHeuristicResult(
        extraction=extraction,
        complete=complete,
        missing_required=missing_required,
        column_mapping=column_mapping,
        hints_text=hints_text,
        source_text=source_text,
        nulls_from_parsing=nulls_from_parsing,
    )


def extract_spreadsheet(
    sheets: Sequence[SheetPage],
    provider: LLMProvider,
    settings: Settings,
    on_attempt: Callable[[AttemptRecord], None],
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ExtractionOutcome:
    """Extract invoice fields from sheets using heuristics first and LLM second."""
    heuristic = extract_spreadsheet_heuristic(sheets, settings)
    if (
        settings.extraction_spreadsheet_heuristics_enabled
        and heuristic.complete
        and heuristic.extraction is not None
    ):
        return ExtractionOutcome(
            extraction=heuristic.extraction,
            response=None,
            attempts=0,
            nulls_from_parsing=heuristic.nulls_from_parsing,
            source="spreadsheet_heuristic",
            hallucination_flagged_fields=[],
            page_start=1,
            page_end=len(sheets) or 1,
            source_text=heuristic.source_text,
            truncated=any(s.truncated for s in sheets),
        )

    budget = settings.llm_max_input_chars
    text = heuristic.source_text
    truncated = any(s.truncated for s in sheets) or len(text) > budget
    prompt_input = PromptInput(
        text=text[:budget],
        truncated=truncated,
        pages_included=len(sheets),
        extra_hints=f"Spreadsheet header hints (verify against rows):\n{heuristic.hints_text}",
    )
    outcome = run_extraction(
        provider, prompt_input, settings, on_attempt, sleep=sleep, now=now
    )
    return ExtractionOutcome(
        extraction=outcome.extraction,
        response=outcome.response,
        attempts=outcome.attempts,
        nulls_from_parsing=outcome.nulls_from_parsing,
        source="llm_spreadsheet_fallback",
        hallucination_flagged_fields=outcome.hallucination_flagged_fields,
        page_start=1,
        page_end=len(sheets) or 1,
        source_text=prompt_input.text,
        truncated=truncated,
    )
