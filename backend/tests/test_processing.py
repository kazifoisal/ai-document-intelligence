"""Tests for PDF/image/spreadsheet extraction, real Tesseract OCR, and chunking."""

from __future__ import annotations

import shutil
from pathlib import Path

import cv2
import numpy as np
import pymupdf
import pytest

from app.core.config import Settings
from app.domain.enums import ExtractionMethod
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.ingestion.file_types import CSV, XLSX
from app.processing.chunking import chunk_text
from app.processing.images import count_frames, iter_image_page_batches
from app.processing.ocr import OcrEngine, estimate_skew_angle, rotate
from app.processing.pdf import iter_pdf_page_batches, open_pdf
from app.processing.spreadsheet import iter_spreadsheet_pages
from tests.files import digital_pdf, encrypted_pdf, png_invoice, scanned_pdf, xlsx_invoice

requires_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract binary not installed"
)


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, pdf_page_batch_size=4, ocr_dpi=200)  # type: ignore[call-arg]


class TestPdf:
    def test_digital_pdf_uses_text_layer(self, tmp_path: Path, settings: Settings) -> None:
        path = digital_pdf(tmp_path / "d.pdf")
        with open_pdf(path, settings) as doc:
            pages = [
                p
                for batch in iter_pdf_page_batches(doc, settings, OcrEngine(settings))
                for p in batch
            ]
        assert len(pages) == 1
        assert pages[0].extraction_method is ExtractionMethod.DIGITAL
        assert pages[0].ocr_confidence is None
        assert "INV-2026-0042" in pages[0].extracted_text

    def test_batches_are_bounded(self, tmp_path: Path, settings: Settings) -> None:
        path = digital_pdf(tmp_path / "many.pdf", pages=10)
        with open_pdf(path, settings) as doc:
            sizes = [len(b) for b in iter_pdf_page_batches(doc, settings, OcrEngine(settings))]
        assert sizes == [4, 4, 2]

    @requires_tesseract
    def test_scanned_pdf_falls_back_to_ocr(self, tmp_path: Path, settings: Settings) -> None:
        path = scanned_pdf(tmp_path / "s.pdf")
        with open_pdf(path, settings) as doc:
            pages = [
                p
                for batch in iter_pdf_page_batches(doc, settings, OcrEngine(settings))
                for p in batch
            ]
        page = pages[0]
        assert page.extraction_method is ExtractionMethod.OCR
        assert page.ocr_confidence is not None and 0.5 < page.ocr_confidence <= 1.0
        assert "INV-2026-0042" in page.extracted_text
        assert "Globex" in page.extracted_text

    def test_encrypted_pdf_rejected(self, tmp_path: Path, settings: Settings) -> None:
        with (
            pytest.raises(DocumentProcessingError) as exc,
            open_pdf(encrypted_pdf(tmp_path / "e.pdf"), settings),
        ):
            pass
        assert exc.value.code is ErrorCode.PASSWORD_PROTECTED_PDF

    def test_corrupted_pdf_rejected(self, tmp_path: Path, settings: Settings) -> None:
        path = tmp_path / "c.pdf"
        path.write_bytes(b"%PDF-1.7\n" + b"\x00garbage" * 50)
        with pytest.raises(DocumentProcessingError) as exc, open_pdf(path, settings) as doc:
            list(iter_pdf_page_batches(doc, settings, OcrEngine(settings)))
        assert exc.value.code in {ErrorCode.CORRUPTED_FILE, ErrorCode.EMPTY_DOCUMENT}

    def test_page_limit_enforced(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, max_pdf_pages=3)  # type: ignore[call-arg]
        with (
            pytest.raises(DocumentProcessingError) as exc,
            open_pdf(digital_pdf(tmp_path / "l.pdf", pages=4), settings),
        ):
            pass
        assert exc.value.code is ErrorCode.PAGE_LIMIT_EXCEEDED


class TestImagesAndOcr:
    @requires_tesseract
    def test_png_is_ocrd(self, tmp_path: Path, settings: Settings) -> None:
        path = png_invoice(tmp_path / "i.png")
        assert count_frames(path, settings) == 1
        pages = [p for b in iter_image_page_batches(path, settings, OcrEngine(settings)) for p in b]
        assert pages[0].extraction_method is ExtractionMethod.OCR
        assert "119.00" in pages[0].extracted_text

    def test_decompression_bomb_guard(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, image_max_pixels=1_000_000)  # type: ignore[call-arg]
        path = tmp_path / "huge.png"
        cv2.imwrite(str(path), np.full((1200, 1200), 255, dtype=np.uint8))
        with pytest.raises(DocumentProcessingError) as exc:
            count_frames(path, settings)
        assert exc.value.code is ErrorCode.IMAGE_TOO_LARGE

    def test_corrupted_image(self, tmp_path: Path, settings: Settings) -> None:
        path = tmp_path / "bad.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
        with pytest.raises(DocumentProcessingError) as exc:
            count_frames(path, settings)
        assert exc.value.code is ErrorCode.CORRUPTED_FILE

    @pytest.mark.parametrize("tilt", [5.0, -4.0])
    def test_deskew_undoes_known_rotation(self, tilt: float) -> None:
        canvas = np.full((800, 800), 255, dtype=np.uint8)
        for row in range(200, 600, 40):
            cv2.rectangle(canvas, (150, row), (650, row + 12), 0, -1)
        tilted = rotate(canvas, tilt)

        def skew(img: np.ndarray) -> float:
            _, inv = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            return estimate_skew_angle(np.asarray(inv, dtype=np.uint8))

        estimated = skew(tilted)
        assert abs(abs(estimated) - abs(tilt)) < 1.0
        # The pipeline applies rotate(image, estimated); that must remove the tilt.
        assert abs(skew(rotate(tilted, estimated))) < 1.0

    @requires_tesseract
    def test_blank_page_has_no_confidence(self, settings: Settings) -> None:
        result = OcrEngine(settings).recognize(np.full((400, 400), 255, dtype=np.uint8))
        assert result.text == "" and result.confidence is None and result.word_count == 0


class TestSpreadsheets:
    def test_xlsx_one_page_per_sheet(self, tmp_path: Path, settings: Settings) -> None:
        pages = list(iter_spreadsheet_pages(xlsx_invoice(tmp_path / "w.xlsx"), XLSX, settings))
        assert [p.sheet_name for p in pages] == ["Invoice", "Notes"]
        assert pages[0].page.extraction_method is ExtractionMethod.SPREADSHEET
        assert "Invoice Number | INV-77" in pages[0].page.extracted_text
        assert pages[0].page.extracted_text.startswith("Sheet: Invoice")

    def test_csv_with_row_limit_truncation(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, spreadsheet_max_rows_per_sheet=3)  # type: ignore[call-arg]
        path = tmp_path / "d.csv"
        path.write_text("item;amount\n" + "".join(f"w{i};{i}.00\n" for i in range(10)))
        (page,) = list(iter_spreadsheet_pages(path, CSV, settings))
        assert page.truncated and page.rows == 3
        assert "item | amount" in page.page.extracted_text

    def test_corrupted_xlsx(self, tmp_path: Path, settings: Settings) -> None:
        path = tmp_path / "bad.xlsx"
        path.write_bytes(b"PK\x03\x04 not really a zip")
        with pytest.raises(DocumentProcessingError) as exc:
            list(iter_spreadsheet_pages(path, XLSX, settings))
        assert exc.value.code is ErrorCode.SPREADSHEET_PARSE_ERROR


class TestChunking:
    def test_respects_size_and_overlap(self) -> None:
        text = " ".join(f"word{i}" for i in range(500))
        chunks = chunk_text(text, size=200, overlap=40)
        assert all(len(c) <= 200 for c in chunks)
        assert len(chunks) > 5
        # consecutive chunks overlap
        assert chunks[0][-20:].split()[-1] in chunks[1]

    def test_empty_and_invalid(self) -> None:
        assert chunk_text("   \n ", 100, 10) == []
        with pytest.raises(ValueError):
            chunk_text("x", 10, 10)

    def test_short_text_single_chunk(self) -> None:
        assert chunk_text("Total: 119.00 EUR", 100, 10) == ["Total: 119.00 EUR"]


def test_pymupdf_is_lazy_for_large_documents(tmp_path: Path, settings: Settings) -> None:
    """Opening a 300-page PDF and iterating it must not require all pages at once."""
    path = digital_pdf(tmp_path / "big.pdf", pages=300)
    with open_pdf(path, settings) as doc:
        assert doc.page_count == 300
        first = next(iter_pdf_page_batches(doc, settings, OcrEngine(settings)))
        assert len(first) == settings.pdf_page_batch_size
    assert pymupdf.TOOLS is not None
