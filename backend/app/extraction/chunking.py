"""Long-document chunking and multi-invoice boundary detection."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.extraction.providers import LLMResponse
from app.extraction.schemas import (
    ExtractionOutcome,
    InvoiceSegment,
    PageText,
    PromptInput,
)
from app.repositories.inputs import EXTRACTED_FIELDS, ExtractionCreate, FieldConfidence, LineItem

_HEADER_SCAN_CHARS = 1500
_WHITESPACE = re.compile(r"\s+")

_PAGE_ONE_RESET_RE = re.compile(
    r"(?:page|p\.?|seite|pág\.?)\s*1\s*(?:of|/|von|sur)\s*\d+\b",
    re.IGNORECASE,
)
_INVOICE_BANNER_RE = re.compile(
    r"^\s*(?:tax\s+invoice|commercial\s+invoice|proforma\s+invoice|invoice|rechnung|facture)\b",
    re.IGNORECASE | re.MULTILINE,
)
_CONTINUED_RE = re.compile(r"\b(?:continued|cont\.|fortsetzung|suite)\b", re.IGNORECASE)
_INVOICE_NO_RE = re.compile(
    r"\b(?:invoice\s*(?:number|no\.?|#)|inv\s*(?:no\.?|#)|rechnungsnummer|facture\s*n[°o]\.?)"
    r"\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/_.]{1,63})",
    re.IGNORECASE,
)
_TOTAL_MARKER_RE = re.compile(
    r"\b(?:grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s*:|gesamtbetrag)\b",
    re.IGNORECASE,
)

_LATER_WINS_FIELDS = frozenset({"subtotal", "tax", "total"})


@dataclass(slots=True)
class _SegmentBuilder:
    index: int
    page_start: int
    page_end: int
    retained_chars: int = 0
    truncated: bool = False
    has_total_line: bool = False
    invoice_number: str | None = None
    pages: list[PageText] = field(default_factory=list)


def _extract_top_invoice_number(top_text: str) -> str | None:
    match = _INVOICE_NO_RE.search(top_text)
    if not match:
        return None
    candidate = match.group(1).strip()
    if candidate.casefold() in {"date", "total", "number", "page"}:
        return None
    return candidate


def _is_new_invoice_boundary(current: _SegmentBuilder, page: PageText) -> tuple[bool, str | None]:
    top = page.text[:_HEADER_SCAN_CHARS]
    if not top.strip():
        return False, None

    page_inv = _extract_top_invoice_number(top)
    if (
        _CONTINUED_RE.search(top[:400])
        and page_inv
        and current.invoice_number
        and page_inv.casefold() == current.invoice_number.casefold()
    ):
        return False, page_inv

    if _PAGE_ONE_RESET_RE.search(top):
        return True, page_inv

    if (
        page_inv is not None
        and current.invoice_number is not None
        and page_inv.casefold() != current.invoice_number.casefold()
    ):
        return True, page_inv

    has_banner = bool(_INVOICE_BANNER_RE.search(top[:400]))
    if has_banner and current.has_total_line:
        same_inv = (
            page_inv is not None
            and current.invoice_number is not None
            and page_inv.casefold() == current.invoice_number.casefold()
        )
        if not same_inv:
            return True, page_inv

    return False, page_inv


def detect_invoice_boundaries(
    pages: Iterable[PageText], settings: Settings
) -> tuple[list[InvoiceSegment], bool]:
    """Split a stream of pages into logical invoice segments with bounded memory.

    Returns ``(segments, segments_truncated)``.
    """
    max_segment_chars = settings.llm_max_input_chars * settings.extraction_max_chunks_per_invoice
    builders: list[_SegmentBuilder] = []
    segments_truncated = False

    for page in pages:
        top = page.text[:_HEADER_SCAN_CHARS]
        if not builders:
            builder = _SegmentBuilder(
                index=1,
                page_start=page.page_number,
                page_end=page.page_number,
                invoice_number=_extract_top_invoice_number(top),
            )
            builders.append(builder)
        else:
            current = builders[-1]
            is_boundary = False
            page_inv: str | None = None
            if settings.extraction_multi_invoice_enabled:
                is_boundary, page_inv = _is_new_invoice_boundary(current, page)

            if is_boundary:
                if len(builders) >= settings.extraction_max_invoices_per_document:
                    segments_truncated = True
                    current.truncated = True
                    continue
                builder = _SegmentBuilder(
                    index=len(builders) + 1,
                    page_start=page.page_number,
                    page_end=page.page_number,
                    invoice_number=page_inv,
                )
                builders.append(builder)
            else:
                builder = current
                builder.page_end = page.page_number
                if builder.invoice_number is None and page_inv is not None:
                    builder.invoice_number = page_inv

        if _TOTAL_MARKER_RE.search(page.text):
            builder.has_total_line = True

        block_len = len(page.text) + 32
        if builder.retained_chars < max_segment_chars:
            builder.pages.append(page)
            builder.retained_chars += block_len
        else:
            builder.truncated = True

    segments = [
        InvoiceSegment(
            index=b.index,
            page_start=b.page_start,
            page_end=b.page_end,
            pages=b.pages,
            truncated=b.truncated,
        )
        for b in builders
    ]
    return segments, segments_truncated


def _format_page_block(page: PageText) -> str:
    return f"--- Page {page.page_number} ---\n{page.text.strip()}\n"


def chunk_segment(
    segment: InvoiceSegment, settings: Settings
) -> tuple[list[PromptInput], bool]:
    """Pack one invoice segment into page-aligned chunks within ``LLM_MAX_INPUT_CHARS``."""
    budget = settings.llm_max_input_chars
    max_chunks = settings.extraction_max_chunks_per_invoice
    overlap = settings.extraction_chunk_overlap_pages

    if not segment.pages:
        return [], segment.truncated

    # Fast path for oversized single-page text (e.g. massive CSV/page): slice to budget cleanly.
    if len(segment.pages) == 1:
        block = _format_page_block(segment.pages[0])
        if len(block) <= budget:
            chunk = PromptInput(text=block, truncated=segment.truncated, pages_included=1)
            return [chunk], segment.truncated
        chunks: list[PromptInput] = []
        offset = 0
        total_len = len(block)
        while offset < total_len and len(chunks) < max_chunks:
            piece = block[offset : offset + budget]
            truncated_here = segment.truncated or (offset + budget < total_len)
            chunks.append(PromptInput(text=piece, truncated=truncated_here, pages_included=1))
            offset += budget
        overflow = offset < total_len or segment.truncated
        return chunks, overflow

    chunks = []
    idx = 0
    n_pages = len(segment.pages)
    truncated = segment.truncated

    while idx < n_pages and len(chunks) < max_chunks:
        chunk_start = idx
        parts: list[str] = []
        used = 0
        pages_here = 0
        chunk_truncated = False

        while idx < n_pages:
            block = _format_page_block(segment.pages[idx])
            if used == 0 and len(block) > budget:
                parts.append(block[:budget])
                used = budget
                pages_here = 1
                idx += 1
                chunk_truncated = True
                truncated = True
                break
            if used + len(block) > budget:
                break
            parts.append(block)
            used += len(block)
            pages_here += 1
            idx += 1

        chunks.append(
            PromptInput(
                text="".join(parts),
                truncated=chunk_truncated or truncated,
                pages_included=pages_here,
            )
        )
        if idx < n_pages and overlap > 0 and idx - chunk_start > overlap:
            idx -= overlap

    if idx < n_pages:
        truncated = True
        if chunks:
            last = chunks[-1]
            chunks[-1] = PromptInput(
                text=last.text,
                truncated=True,
                pages_included=last.pages_included,
            )
    return chunks, truncated


def _line_item_key(item: LineItem) -> tuple[str | None, str | None, str | None, str | None]:
    desc = _WHITESPACE.sub(" ", item.description).strip().casefold() if item.description else None
    return (
        desc,
        str(item.quantity) if item.quantity is not None else None,
        str(item.unit_price) if item.unit_price is not None else None,
        str(item.amount) if item.amount is not None else None,
    )


def merge_chunk_extractions(outcomes: Sequence[ExtractionOutcome]) -> ExtractionOutcome:
    """Combine chunk extractions belonging to a single multi-page invoice."""
    if len(outcomes) == 1:
        return outcomes[0]
    if not outcomes:
        raise ValueError("merge_chunk_extractions requires at least one ExtractionOutcome")

    merged_data: dict[str, Any] = {}
    merged_conf: dict[str, FieldConfidence] = {}

    for field_name in EXTRACTED_FIELDS:
        if field_name == "line_items":
            continue
        prefer_later = field_name in _LATER_WINS_FIELDS
        best_val: Any = None
        best_fc: FieldConfidence | None = None
        for out in outcomes:
            ext = out.extraction
            val = getattr(ext, field_name)
            fc = ext.field_confidences[field_name]
            if val is None:
                if best_val is None and best_fc is None:
                    best_fc = fc
                continue
            if best_val is None:
                best_val = val
                best_fc = fc
                continue
            assert best_fc is not None
            if (prefer_later and fc.confidence >= best_fc.confidence) or (
                not prefer_later and fc.confidence > best_fc.confidence
            ):
                best_val = val
                best_fc = fc
        merged_data[field_name] = best_val
        assert best_fc is not None
        merged_conf[field_name] = best_fc

    seen_items: set[tuple[str | None, str | None, str | None, str | None]] = set()
    items: list[LineItem] = []
    item_confs: list[float] = []
    item_reasons: list[str] = []
    item_evidences: list[str] = []
    for out in outcomes:
        ext = out.extraction
        fc = ext.field_confidences["line_items"]
        if ext.line_items:
            item_confs.append(fc.confidence)
            if fc.evidence:
                item_evidences.append(fc.evidence)
        elif fc.reason:
            item_reasons.append(fc.reason)
        for item in ext.line_items:
            key = _line_item_key(item)
            if key not in seen_items:
                seen_items.add(key)
                items.append(item)

    merged_data["line_items"] = items
    if items:
        merged_conf["line_items"] = FieldConfidence(
            confidence=round(sum(item_confs) / len(item_confs), 4) if item_confs else 0.0,
            evidence="; ".join(dict.fromkeys(item_evidences))[:200] if item_evidences else None,
            reason=None,
        )
    else:
        merged_conf["line_items"] = FieldConfidence(
            confidence=0.0,
            evidence=None,
            reason=item_reasons[0] if item_reasons else "no line items found across chunks",
        )

    raw_prompts = [
        f"--- Chunk {idx} ---\n{out.extraction.raw_llm_prompt}"
        for idx, out in enumerate(outcomes, start=1)
        if out.extraction.raw_llm_prompt
    ]
    raw_outputs = [
        f"--- Chunk {idx} ---\n{out.extraction.raw_llm_output}"
        for idx, out in enumerate(outcomes, start=1)
        if out.extraction.raw_llm_output
    ]
    merged_ext = ExtractionCreate(
        **merged_data,
        field_confidences=merged_conf,
        raw_llm_prompt="\n\n".join(raw_prompts) if raw_prompts else None,
        raw_llm_output="\n\n".join(raw_outputs) if raw_outputs else None,
    )

    last_resp = next((o.response for o in reversed(outcomes) if o.response is not None), None)
    combined_resp: LLMResponse | None = None
    if last_resp is not None:
        in_toks = [
            o.response.input_tokens
            for o in outcomes
            if o.response and o.response.input_tokens is not None
        ]
        out_toks = [
            o.response.output_tokens
            for o in outcomes
            if o.response and o.response.output_tokens is not None
        ]
        latencies = [o.response.latency_ms for o in outcomes if o.response is not None]
        combined_resp = LLMResponse(
            text=merged_ext.raw_llm_output or last_resp.text,
            model=last_resp.model,
            input_tokens=sum(in_toks) if in_toks else None,
            output_tokens=sum(out_toks) if out_toks else None,
            latency_ms=sum(latencies),
        )

    nulls = list(dict.fromkeys(n for o in outcomes for n in o.nulls_from_parsing))
    flagged = list(dict.fromkeys(f for o in outcomes for f in o.hallucination_flagged_fields))
    total_attempts = sum(o.attempts for o in outcomes)
    source_text = "\n".join(o.source_text for o in outcomes if o.source_text)
    page_starts = [o.page_start for o in outcomes if o.page_start is not None]
    page_ends = [o.page_end for o in outcomes if o.page_end is not None]

    return ExtractionOutcome(
        extraction=merged_ext,
        response=combined_resp,
        attempts=total_attempts,
        nulls_from_parsing=nulls,
        source=outcomes[0].source,
        hallucination_flagged_fields=flagged,
        page_start=min(page_starts) if page_starts else None,
        page_end=max(page_ends) if page_ends else None,
        source_text=source_text,
        truncated=any(o.truncated for o in outcomes),
    )
