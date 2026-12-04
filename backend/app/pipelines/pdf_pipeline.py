"""Bounded-memory PDF pipeline: PyMuPDF digital text per page with sparse/garbled OCR fallback."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf

from app.core.config import Settings
from app.domain.enums import ExtractionMethod
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.pipelines.image_pipeline import OcrEngine
from app.repositories.inputs import PageCreate

_GARBLED_CATEGORIES: frozenset[str] = frozenset({"Cc", "Cs", "Co", "Cn"})


@dataclass(frozen=True, slots=True)
class PdfProgress:
    """Progress update emitted after each page batch."""

    batch_number: int
    processed_pages: int
    total_pages: int
    digital_pages: int
    ocr_pages: int
    percent: float


def is_text_sparse_or_garbled(text: str, settings: Settings) -> tuple[bool, str | None]:
    """Return ``(True, reason)`` if digital page text should fall back to OCR."""
    non_ws = "".join(text.split())
    if len(non_ws) < settings.pdf_min_digital_text_chars_per_page:
        return True, "sparse_text"

    total = len(non_ws)
    garbled = sum(
        1
        for ch in non_ws
        if ch == "\ufffd" or unicodedata.category(ch) in _GARBLED_CATEGORIES or not ch.isprintable()
    )
    if garbled / total > settings.pdf_max_garbled_char_ratio:
        return True, "garbled_glyphs"

    alnum = sum(1 for ch in non_ws if ch.isalnum())
    if alnum / total < settings.pdf_min_alnum_ratio:
        return True, "low_alnum_ratio"

    return False, None


@contextmanager
def open_pdf(path: Path, settings: Settings) -> Iterator[pymupdf.Document]:
    """Open a PDF lazily and reject missing, empty, corrupted, encrypted, or over-long files."""
    if not path.is_file():
        raise DocumentProcessingError(ErrorCode.FILE_MISSING, "PDF file not found")
    if path.stat().st_size == 0:
        raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "PDF file is empty")

    try:
        doc = pymupdf.open(str(path), filetype="pdf")
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise DocumentProcessingError(
            ErrorCode.CORRUPTED_FILE, f"PDF could not be opened ({type(exc).__name__})"
        ) from exc

    try:
        if doc.needs_pass:
            raise DocumentProcessingError(
                ErrorCode.PASSWORD_PROTECTED_PDF, "PDF requires a password to open"
            )
        if doc.page_count == 0:
            raise DocumentProcessingError(ErrorCode.EMPTY_DOCUMENT, "PDF has no pages")
        if doc.page_count > settings.max_pdf_pages:
            raise DocumentProcessingError(
                ErrorCode.PAGE_LIMIT_EXCEEDED,
                f"PDF has {doc.page_count} pages; MAX_PDF_PAGES={settings.max_pdf_pages}",
            )
        yield doc
    finally:
        doc.close()


def _ocr_page(page: pymupdf.Page, ocr: OcrEngine, dpi: int) -> tuple[str, float | None]:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    try:
        image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    finally:
        del pix  # release the rendered bitmap immediately
    try:
        result = ocr.recognize(image, source_dpi=float(dpi))
    finally:
        del image
    return result.text, result.confidence


def iter_pdf_page_batches(
    doc: pymupdf.Document,
    settings: Settings,
    ocr: OcrEngine,
    on_progress: Callable[[PdfProgress], None] | None = None,
) -> Iterator[list[PageCreate]]:
    """Yield pages in batches of ``PDF_PAGE_BATCH_SIZE`` with bounded memory.

    Per page: extract digital text via PyMuPDF; if the text is sparse or garbled
    according to ``Settings`` thresholds, fall back to OpenCV + Tesseract OCR for
    that page only. Emits ``on_progress`` after each completed batch.
    """
    batch_size = settings.pdf_page_batch_size
    total_pages = int(doc.page_count)
    digital_count = 0
    ocr_count = 0

    for batch_number, start in enumerate(range(0, total_pages, batch_size), start=1):
        batch: list[PageCreate] = []
        end = min(start + batch_size, total_pages)
        for index in range(start, end):
            try:
                page = doc.load_page(index)
                text = page.get_text("text")
                fallback, _reason = is_text_sparse_or_garbled(text, settings)
                if not fallback:
                    digital_count += 1
                    batch.append(
                        PageCreate(
                            page_number=index + 1,
                            extracted_text=text,
                            extraction_method=ExtractionMethod.DIGITAL,
                        )
                    )
                else:
                    ocr_text, confidence = _ocr_page(page, ocr, settings.ocr_dpi)
                    ocr_count += 1
                    batch.append(
                        PageCreate(
                            page_number=index + 1,
                            extracted_text=ocr_text,
                            extraction_method=ExtractionMethod.OCR,
                            ocr_confidence=confidence,
                        )
                    )
            except DocumentProcessingError:
                raise
            except (RuntimeError, ValueError) as exc:
                raise DocumentProcessingError(
                    ErrorCode.CORRUPTED_FILE,
                    f"page {index + 1} could not be read ({type(exc).__name__})",
                ) from exc

        pymupdf.TOOLS.store_shrink(100)
        if on_progress is not None:
            on_progress(
                PdfProgress(
                    batch_number=batch_number,
                    processed_pages=end,
                    total_pages=total_pages,
                    digital_pages=digital_count,
                    ocr_pages=ocr_count,
                    percent=round((end / total_pages) * 100.0, 2) if total_pages else 100.0,
                )
            )
        yield batch


def process_pdf(
    path: Path,
    settings: Settings,
    ocr: OcrEngine | None = None,
    on_progress: Callable[[PdfProgress], None] | None = None,
) -> Iterator[list[PageCreate]]:
    """Open ``path`` and stream extracted ``PageCreate`` batches."""
    engine = ocr or OcrEngine(settings)
    with open_pdf(path, settings) as doc:
        yield from iter_pdf_page_batches(doc, settings, engine, on_progress=on_progress)
