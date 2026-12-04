"""Spreadsheet pipeline: XLSX, XLS, CSV (all sheets, headers, merged cells, empty rows)."""

from __future__ import annotations

import csv
import io
import statistics
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl
import xlrd

from app.core.config import Settings
from app.domain.enums import ExtractionMethod
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.pipelines.file_router import CSV, XLS, XLSX, FileKind, detect_file_kind
from app.repositories.inputs import PageCreate

_CELL_SEPARATOR = " | "
_DELIM_SAMPLE_LINES = 20


@dataclass(frozen=True, slots=True)
class SheetPage:
    """Normalized structured representation and text rendering of one sheet."""

    page: PageCreate
    sheet_name: str
    headers: list[str]
    structured_rows: list[dict[str, str | None]]
    preamble_rows: list[list[str]]
    rows: int
    empty_rows_skipped: int
    merged_cells_expanded: int
    truncated: bool
    encoding: str | None = None
    delimiter: str | None = None

    @property
    def text(self) -> str:
        """Convenience alias for the sheet's rendered text."""
        return self.page.extracted_text


StructuredSheet = SheetPage


def _is_numeric_like(value: str) -> bool:
    cleaned = value.strip().replace(",", "").replace(" ", "")
    if not cleaned:
        return False
    try:
        float(cleaned)
    except ValueError:
        return False
    return True


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0 and value.microsecond == 0:
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def detect_csv_encoding(raw: bytes, encodings: Sequence[str]) -> str:
    """Detect the first encoding in ``encodings`` that cleanly decodes ``raw``."""
    if not raw:
        raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "CSV file is empty")
    if b"\x00" in raw:
        raise DocumentProcessingError(
            ErrorCode.SPREADSHEET_PARSE_ERROR, "CSV contains NUL binary bytes"
        )
    last_err: Exception | None = None
    for enc in encodings:
        try:
            raw.decode(enc)
        except (UnicodeDecodeError, LookupError) as exc:
            last_err = exc
            continue
        return enc
    raise DocumentProcessingError(
        ErrorCode.SPREADSHEET_PARSE_ERROR,
        f"CSV encoding not supported ({last_err})",
    )


def detect_csv_delimiter(
    text: str,
    delimiters: str,
    *,
    sample_lines: int = _DELIM_SAMPLE_LINES,
) -> str:
    """Detect CSV delimiter using ``csv.Sniffer`` with median-per-line fallback."""
    lines = [ln for ln in text.splitlines() if ln.strip()][: max(1, sample_lines)]
    if not lines:
        return ","
    sample = "\n".join(lines)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=delimiters)
        if dialect.delimiter:
            return str(dialect.delimiter)
    except csv.Error:
        pass

    best_delim = ","
    best_score = 0.0
    for delim in delimiters:
        counts = [ln.count(delim) for ln in lines]
        med = statistics.median(counts)
        if med >= 1 and med > best_score:
            best_score = float(med)
            best_delim = delim
    return best_delim


def detect_header_row(rows: Sequence[Sequence[str]], scan_limit: int) -> int:
    """Select the most likely header row index among the first ``scan_limit`` rows."""
    if not rows:
        return 0
    limit = min(len(rows), max(1, scan_limit))
    best_index = 0
    best_score: tuple[int, int, int] = (-1, -1, 0)

    for idx in range(limit):
        row = rows[idx]
        non_empty = [cell.strip() for cell in row if cell.strip()]
        if not non_empty:
            continue
        distinct = set(non_empty)
        # Skip single-value banner rows (e.g. a merged title repeated across columns)
        if len(distinct) == 1 and len(non_empty) > 1:
            continue
        non_numeric = sum(1 for cell in non_empty if not _is_numeric_like(cell))
        score = (len(distinct), non_numeric, -idx)
        if score > best_score:
            best_score = score
            best_index = idx
    return best_index


def _normalize_headers(raw_header: Sequence[str], width: int) -> list[str]:
    counts: dict[str, int] = {}
    headers: list[str] = []
    for idx in range(width):
        base = raw_header[idx].strip() if idx < len(raw_header) else ""
        if not base:
            base = f"column_{idx + 1}"
        seen = counts.get(base, 0) + 1
        counts[base] = seen
        headers.append(base if seen == 1 else f"{base}_{seen}")
    return headers


def _normalize_rows(
    non_empty_rows: list[list[str]],
    header_scan_rows: int,
) -> tuple[list[list[str]], list[str], list[dict[str, str | None]]]:
    if not non_empty_rows:
        return [], [], []

    header_idx = detect_header_row(non_empty_rows, header_scan_rows)
    preamble = non_empty_rows[:header_idx]
    header_raw = non_empty_rows[header_idx]
    data_rows = non_empty_rows[header_idx + 1 :]

    width = max([len(header_raw), *(len(r) for r in data_rows)], default=len(header_raw))
    headers = _normalize_headers(header_raw, width)

    structured: list[dict[str, str | None]] = []
    for row in data_rows:
        record: dict[str, str | None] = {}
        for col_idx, col_name in enumerate(headers):
            val = row[col_idx].strip() if col_idx < len(row) else ""
            record[col_name] = val if val else None
        structured.append(record)
    return preamble, headers, structured


def _dedup_banner(row: Sequence[str]) -> list[str]:
    cells = [c.strip() for c in row]
    while cells and not cells[-1]:
        cells.pop()
    non_empty = [c for c in cells if c]
    if non_empty and len(set(non_empty)) == 1 and len(cells) > 1:
        return [non_empty[0]]
    return cells


def _render_sheet(
    sheet_name: str,
    preamble_rows: Sequence[Sequence[str]],
    headers: Sequence[str],
    structured_rows: Sequence[dict[str, str | None]],
) -> str:
    """Render a normalized sheet as ``Sheet: <name>`` plus pipe-separated rows."""
    lines = [f"Sheet: {sheet_name}"]
    for row in preamble_rows:
        cells = _dedup_banner(row)
        if any(cells):
            lines.append(_CELL_SEPARATOR.join(cells))
    if headers:
        lines.append(_CELL_SEPARATOR.join(headers))
    for record in structured_rows:
        cells = [record.get(h) or "" for h in headers]
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            lines.append(_CELL_SEPARATOR.join(cells))
    return "\n".join(lines)


def _trim_row(cells: list[str]) -> list[str]:
    trimmed = list(cells)
    while trimmed and not trimmed[-1]:
        trimmed.pop()
    return trimmed


def _build_sheet_page(
    *,
    page_number: int,
    sheet_name: str,
    non_empty_rows: list[list[str]],
    empty_rows_skipped: int,
    merged_cells_expanded: int,
    truncated: bool,
    settings: Settings,
    encoding: str | None = None,
    delimiter: str | None = None,
) -> SheetPage:
    preamble, headers, structured = _normalize_rows(
        non_empty_rows, settings.spreadsheet_header_scan_rows
    )
    text = _render_sheet(sheet_name, preamble, headers, structured)
    return SheetPage(
        page=PageCreate(
            page_number=page_number,
            extracted_text=text,
            extraction_method=ExtractionMethod.SPREADSHEET,
        ),
        sheet_name=sheet_name,
        headers=headers,
        structured_rows=structured,
        preamble_rows=preamble,
        rows=len(non_empty_rows),
        empty_rows_skipped=empty_rows_skipped,
        merged_cells_expanded=merged_cells_expanded,
        truncated=truncated,
        encoding=encoding,
        delimiter=delimiter,
    )


def _parse_csv(path: Path, settings: Settings) -> SheetPage:
    raw = path.read_bytes()
    encoding = detect_csv_encoding(raw, settings.spreadsheet_csv_encodings_list)
    decoded = raw.decode(encoding)
    delimiter = detect_csv_delimiter(
        decoded,
        settings.spreadsheet_csv_delimiters,
        sample_lines=settings.spreadsheet_csv_sniff_lines,
    )

    max_rows = settings.spreadsheet_max_rows_per_sheet
    non_empty_rows: list[list[str]] = []
    empty_skipped = 0
    truncated = False

    reader = csv.reader(io.StringIO(decoded), delimiter=delimiter)
    for row in reader:
        cleaned = _trim_row([cell.strip() for cell in row])
        if not any(cleaned):
            empty_skipped += 1
            continue
        if len(non_empty_rows) >= max_rows:
            truncated = True
            break
        non_empty_rows.append(cleaned)

    return _build_sheet_page(
        page_number=1,
        sheet_name="csv",
        non_empty_rows=non_empty_rows,
        empty_rows_skipped=empty_skipped,
        merged_cells_expanded=0,
        truncated=truncated,
        settings=settings,
        encoding=encoding,
        delimiter=delimiter,
    )


def _validate_xlsx_archive(path: Path, settings: Settings) -> None:
    """Reject XLSX archives with zip-slip paths or zip-bomb uncompressed expansion."""
    max_uncompressed_bytes = settings.spreadsheet_max_uncompressed_mb * 1024 * 1024
    max_ratio = settings.spreadsheet_max_compression_ratio
    try:
        with zipfile.ZipFile(path) as archive:
            total_uncompressed = 0
            for info in archive.infolist():
                normalized = info.filename.replace("\\", "/")
                if normalized.startswith("/") or ".." in Path(normalized).parts:
                    raise DocumentProcessingError(
                        ErrorCode.SPREADSHEET_PARSE_ERROR,
                        f"unsafe archive member path in XLSX: {info.filename!r}",
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > max_uncompressed_bytes:
                    raise DocumentProcessingError(
                        ErrorCode.FILE_TOO_LARGE,
                        f"XLSX uncompressed size exceeds SPREADSHEET_MAX_UNCOMPRESSED_MB="
                        f"{settings.spreadsheet_max_uncompressed_mb}",
                    )
                if info.file_size > 1_048_576:
                    ratio = info.file_size / max(1, info.compress_size)
                    if ratio > max_ratio:
                        raise DocumentProcessingError(
                            ErrorCode.FILE_TOO_LARGE,
                            f"XLSX compression ratio ({ratio:.1f}x) exceeds "
                            f"SPREADSHEET_MAX_COMPRESSION_RATIO={max_ratio}",
                        )
    except DocumentProcessingError:
        raise
    except (zipfile.BadZipFile, OSError) as exc:
        raise DocumentProcessingError(
            ErrorCode.SPREADSHEET_PARSE_ERROR, f"invalid XLSX archive: {exc}"
        ) from exc


def _iter_xlsx_sheets(path: Path, settings: Settings) -> Iterator[SheetPage]:
    _validate_xlsx_archive(path, settings)
    max_rows = settings.spreadsheet_max_rows_per_sheet
    wb = openpyxl.load_workbook(filename=str(path), data_only=True, read_only=False)
    try:
        names = list(wb.sheetnames)
        if not names:
            raise DocumentProcessingError(ErrorCode.EMPTY_DOCUMENT, "workbook has no sheets")
        if len(names) > settings.spreadsheet_max_sheets:
            raise DocumentProcessingError(
                ErrorCode.PAGE_LIMIT_EXCEEDED,
                f"workbook has {len(names)} sheets; SPREADSHEET_MAX_SHEETS="
                f"{settings.spreadsheet_max_sheets}",
            )

        for idx, name in enumerate(names):
            ws = wb[name]
            merged_map: dict[tuple[int, int], str] = {}
            for merged_range in ws.merged_cells.ranges:
                anchor = _format_cell(ws.cell(merged_range.min_row, merged_range.min_col).value)
                for r in range(merged_range.min_row, merged_range.max_row + 1):
                    for c in range(merged_range.min_col, merged_range.max_col + 1):
                        if (r, c) != (merged_range.min_row, merged_range.min_col):
                            merged_map[(r, c)] = anchor

            non_empty_rows: list[list[str]] = []
            empty_skipped = 0
            merged_expanded = 0
            truncated = False

            max_col = ws.max_column or 0
            max_row = ws.max_row or 0
            for r_idx in range(1, max_row + 1):
                cells: list[str] = []
                for c_idx in range(1, max_col + 1):
                    val = _format_cell(ws.cell(r_idx, c_idx).value)
                    if not val and (r_idx, c_idx) in merged_map:
                        val = merged_map[(r_idx, c_idx)]
                        if val:
                            merged_expanded += 1
                    cells.append(val)
                cleaned = _trim_row(cells)
                if not any(cleaned):
                    empty_skipped += 1
                    continue
                if len(non_empty_rows) >= max_rows:
                    truncated = True
                    break
                non_empty_rows.append(cleaned)

            yield _build_sheet_page(
                page_number=idx + 1,
                sheet_name=str(name),
                non_empty_rows=non_empty_rows,
                empty_rows_skipped=empty_skipped,
                merged_cells_expanded=merged_expanded,
                truncated=truncated,
                settings=settings,
            )
    finally:
        wb.close()


def _format_xlrd_cell(cell: xlrd.sheet.Cell, datemode: int) -> str:
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            dt = xlrd.xldate_as_datetime(float(cell.value), datemode)
            return _format_cell(dt)
        except Exception:  # noqa: BLE001
            return str(cell.value)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return "true" if bool(cell.value) else "false"
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        num = float(cell.value)
        return str(int(num)) if num.is_integer() else str(num)
    return str(cell.value).strip()


def _iter_xls_sheets(path: Path, settings: Settings) -> Iterator[SheetPage]:
    max_rows = settings.spreadsheet_max_rows_per_sheet
    try:
        book = xlrd.open_workbook(str(path), formatting_info=True)
    except NotImplementedError:
        book = xlrd.open_workbook(str(path), formatting_info=False)

    try:
        if book.nsheets == 0:
            raise DocumentProcessingError(ErrorCode.EMPTY_DOCUMENT, "workbook has no sheets")
        if book.nsheets > settings.spreadsheet_max_sheets:
            raise DocumentProcessingError(
                ErrorCode.PAGE_LIMIT_EXCEEDED,
                f"workbook has {book.nsheets} sheets; SPREADSHEET_MAX_SHEETS="
                f"{settings.spreadsheet_max_sheets}",
            )

        for idx in range(book.nsheets):
            sheet = book.sheet_by_index(idx)
            merged_map: dict[tuple[int, int], str] = {}
            for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", []):
                anchor = _format_xlrd_cell(sheet.cell(rlo, clo), book.datemode)
                for r in range(rlo, rhi):
                    for c in range(clo, chi):
                        if (r, c) != (rlo, clo):
                            merged_map[(r, c)] = anchor

            non_empty_rows: list[list[str]] = []
            empty_skipped = 0
            merged_expanded = 0
            truncated = False

            for r in range(sheet.nrows):
                cells: list[str] = []
                for c in range(sheet.ncols):
                    val = _format_xlrd_cell(sheet.cell(r, c), book.datemode)
                    if not val and (r, c) in merged_map:
                        val = merged_map[(r, c)]
                        if val:
                            merged_expanded += 1
                    cells.append(val)
                cleaned = _trim_row(cells)
                if not any(cleaned):
                    empty_skipped += 1
                    continue
                if len(non_empty_rows) >= max_rows:
                    truncated = True
                    break
                non_empty_rows.append(cleaned)

            yield _build_sheet_page(
                page_number=idx + 1,
                sheet_name=str(sheet.name),
                non_empty_rows=non_empty_rows,
                empty_rows_skipped=empty_skipped,
                merged_cells_expanded=merged_expanded,
                truncated=truncated,
                settings=settings,
            )
    finally:
        book.release_resources()


def iter_spreadsheet_pages(path: Path, kind: FileKind, settings: Settings) -> Iterator[SheetPage]:
    """Yield one normalized ``SheetPage`` per sheet, bounded by Settings row/sheet limits.

    Raises:
        DocumentProcessingError: ``file_missing``, ``empty_file``, ``empty_document``,
            ``page_limit_exceeded``, or ``spreadsheet_parse_error``.
    """
    if not path.is_file():
        raise DocumentProcessingError(ErrorCode.FILE_MISSING, "spreadsheet file not found")
    if path.stat().st_size == 0:
        raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "spreadsheet file is empty")

    try:
        if kind == CSV:
            yield _parse_csv(path, settings)
            return
        if kind == XLSX:
            yield from _iter_xlsx_sheets(path, settings)
            return
        if kind == XLS:
            yield from _iter_xls_sheets(path, settings)
            return
        raise DocumentProcessingError(
            ErrorCode.UNSUPPORTED_FILE_TYPE, f"not a spreadsheet: {kind.mime_type}"
        )
    except DocumentProcessingError:
        raise
    except Exception as exc:  # noqa: BLE001 - openpyxl/xlrd/csv raise varied error classes
        raise DocumentProcessingError(
            ErrorCode.SPREADSHEET_PARSE_ERROR,
            f"spreadsheet could not be parsed ({type(exc).__name__})",
        ) from exc


def process_spreadsheet(
    path: Path,
    settings: Settings,
    kind: FileKind | None = None,
) -> list[SheetPage]:
    """Detect spreadsheet type (if omitted) and extract all normalized sheets."""
    resolved = kind or detect_file_kind(path, settings.upload_sniff_bytes, settings=settings)
    if resolved is None:
        raise DocumentProcessingError(
            ErrorCode.SPREADSHEET_PARSE_ERROR,
            "file is not a valid XLSX, XLS, or CSV spreadsheet",
        )
    return list(iter_spreadsheet_pages(path, resolved, settings))
