"""Magic-byte file detection and pipeline routing (never trusts filename extensions).

Supported kinds and how they are recognised:

- PDF: ``%PDF-`` within the first 1024 bytes.
- PNG / JPEG / TIFF: fixed binary signatures (including BigTIFF).
- XLSX: a ZIP whose central directory contains ``xl/workbook.xml`` and ``[Content_Types].xml``.
- XLS: an OLE2 compound file that ``xlrd`` can open with at least one sheet.
- CSV: no binary signature exists, so content heuristics: decodes as text under configured
  encodings, no NUL bytes, printable ratio >= 0.95, and ``csv.Sniffer`` finds a delimiter
  from ``SPREADSHEET_CSV_DELIMITERS`` yielding >= 2 consistent columns.
"""

from __future__ import annotations

import csv
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from app.core.config import Settings
from app.domain.errors import DocumentProcessingError, ErrorCode


class FileCategory(StrEnum):
    """Which processing pipeline handles a file."""

    PDF = "pdf"
    IMAGE = "image"
    SPREADSHEET = "spreadsheet"


@dataclass(frozen=True, slots=True)
class FileKind:
    """A detected file type."""

    mime_type: str
    extension: str
    category: FileCategory


@dataclass(frozen=True, slots=True)
class RoutedFile:
    """Validated file routed to its target pipeline."""

    path: Path
    kind: FileKind
    pipeline: FileCategory
    size_bytes: int


PDF = FileKind("application/pdf", "pdf", FileCategory.PDF)
PNG = FileKind("image/png", "png", FileCategory.IMAGE)
JPEG = FileKind("image/jpeg", "jpg", FileCategory.IMAGE)
TIFF = FileKind("image/tiff", "tiff", FileCategory.IMAGE)
CSV = FileKind("text/csv", "csv", FileCategory.SPREADSHEET)
XLSX = FileKind(
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsx",
    FileCategory.SPREADSHEET,
)
XLS = FileKind("application/vnd.ms-excel", "xls", FileCategory.SPREADSHEET)

KINDS_BY_MIME: dict[str, FileKind] = {
    k.mime_type: k for k in (PDF, PNG, JPEG, TIFF, CSV, XLSX, XLS)
}

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_JPEG_SIG = b"\xff\xd8\xff"
_TIFF_SIGS = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
_ZIP_SIG = b"PK\x03\x04"
_OLE2_SIG = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_PRINTABLE_RATIO = 0.95
_DEFAULT_CSV_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
_DEFAULT_CSV_DELIMITERS = ",;|\t"


def _is_xlsx(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return False
    return "xl/workbook.xml" in names and "[Content_Types].xml" in names


def _is_xls(path: Path) -> bool:
    import xlrd  # local import: only needed for OLE2 files

    try:
        book = xlrd.open_workbook(str(path), on_demand=True)
    except Exception:  # noqa: BLE001 - any failure means "not a readable xls"
        return False
    try:
        return bool(book.nsheets > 0)
    finally:
        book.release_resources()


def _decode_text(sample: bytes, encodings: Sequence[str]) -> str | None:
    for encoding in encodings:
        try:
            return sample.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def _looks_like_csv(
    sample: bytes,
    encodings: Sequence[str] = _DEFAULT_CSV_ENCODINGS,
    delimiters: str = _DEFAULT_CSV_DELIMITERS,
    printable_ratio: float = _PRINTABLE_RATIO,
) -> bool:
    if not sample or b"\x00" in sample:
        return False
    text = _decode_text(sample, encodings)
    if text is None:
        return False
    # Drop a possibly cut-off last line when sniffing a fixed-size prefix.
    if "\n" in text:
        text = text[: text.rfind("\n")]
    if not text.strip():
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    if printable / len(text) < printable_ratio:
        return False
    try:
        dialect = csv.Sniffer().sniff(text, delimiters=delimiters)
    except csv.Error:
        return False
    rows = [r for r in csv.reader(text.splitlines(), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        return False
    widths = {len(r) for r in rows}
    return min(widths) >= 2 and len(widths) <= 2


def detect_file_kind(
    path: Path,
    sniff_bytes: int,
    settings: Settings | None = None,
) -> FileKind | None:
    """Detect the type of the file at ``path`` from magic bytes/content, or ``None``."""
    with path.open("rb") as handle:
        head = handle.read(sniff_bytes)
    if not head:
        return None
    if b"%PDF-" in head[:1024]:
        return PDF
    if head.startswith(_PNG_SIG):
        return PNG
    if head.startswith(_JPEG_SIG):
        return JPEG
    if head.startswith(_TIFF_SIGS):
        return TIFF
    if head.startswith(_ZIP_SIG):
        return XLSX if _is_xlsx(path) else None
    if head.startswith(_OLE2_SIG):
        return XLS if _is_xls(path) else None

    encodings = settings.spreadsheet_csv_encodings_list if settings else _DEFAULT_CSV_ENCODINGS
    delimiters = settings.spreadsheet_csv_delimiters if settings else _DEFAULT_CSV_DELIMITERS
    printable_ratio = settings.csv_min_printable_ratio if settings else _PRINTABLE_RATIO
    if _looks_like_csv(
        head,
        encodings=encodings,
        delimiters=delimiters,
        printable_ratio=printable_ratio,
    ):
        return CSV
    return None


def route_file(path: Path, settings: Settings) -> RoutedFile:
    """Validate ``path`` via magic bytes and route it to its pipeline.

    Raises:
        DocumentProcessingError: ``file_missing``, ``empty_file``, or ``unsupported_file_type``.
    """
    if not path.is_file():
        raise DocumentProcessingError(ErrorCode.FILE_MISSING, "stored file not found")
    size = path.stat().st_size
    if size == 0:
        raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "file is empty")

    kind = detect_file_kind(path, settings.upload_sniff_bytes, settings=settings)
    if kind is None or kind.mime_type not in settings.allowed_mime_types_list:
        raise DocumentProcessingError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            "file content is not an allowed PDF, image (PNG/JPEG/TIFF), or spreadsheet "
            "(XLSX/XLS/CSV)",
        )
    return RoutedFile(path=path, kind=kind, pipeline=kind.category, size_bytes=size)
