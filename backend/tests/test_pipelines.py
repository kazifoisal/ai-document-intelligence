"""Tests for ``app.pipelines`` (router, PDF, image/OCR, spreadsheet) with real fixtures."""

from __future__ import annotations

import io
import shutil
import tracemalloc
import uuid
import zipfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
import pytest
from openpyxl import Workbook
from PIL import Image

from app.core.config import Settings
from app.core.redaction import build_redactor
from app.domain.enums import DocumentStatus, ExtractionMethod
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.llm.base import LLMConfigurationError
from app.pipeline.runner import DocumentPipeline, PipelineDeps
from app.pipelines.file_router import (
    CSV,
    JPEG,
    PDF,
    PNG,
    TIFF,
    XLSX,
    FileCategory,
    route_file,
)
from app.pipelines.image_pipeline import (
    OcrEngine,
    count_frames,
    preprocess_image,
    process_image,
)
from app.pipelines.pdf_pipeline import (
    PdfProgress,
    is_text_sparse_or_garbled,
    iter_pdf_page_batches,
    open_pdf,
    process_pdf,
)
from app.pipelines.spreadsheet_pipeline import process_spreadsheet
from tests.fakes import HashEmbedder, ScriptedProvider
from tests.files import INVOICE_LINES, digital_pdf, encrypted_pdf

requires_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract binary not installed"
)


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def _render_text_image(lines: list[str], dpi: int = 200) -> np.ndarray:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=14)
        y += 26
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    doc.close()
    return arr


def _blurry_low_dpi_png(path: Path, dpi: int = 110) -> Path:
    gray = _render_text_image(INVOICE_LINES, dpi=dpi)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0.7)
    Image.fromarray(blurred, mode="L").save(path, format="PNG", dpi=(dpi, dpi))
    return path


def _multi_frame_tiff(path: Path, frames_text: list[list[str]], dpi: int = 200) -> Path:
    pil_frames = [
        Image.fromarray(_render_text_image(lines, dpi=dpi), mode="L") for lines in frames_text
    ]
    pil_frames[0].save(
        path,
        format="TIFF",
        save_all=True,
        append_images=pil_frames[1:],
        dpi=(dpi, dpi),
    )
    return path


def _multisheet_xlsx_with_merges(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "LineItems"
    # Row 1: merged banner across A1:D1
    ws["A1"] = "ACME Invoice Export"
    ws.merge_cells("A1:D1")
    # Row 2: intentionally empty
    # Row 3: real header row
    ws.append([])
    ws.append(["Item", "Qty", "Unit Price", "Vendor"])
    # Rows 4-5: merged Vendor cell across D4:D5
    ws.append(["Widget A", 2, "50.00", "Northwind GmbH"])
    ws.append(["Widget B", 1, "25.00", None])
    ws.merge_cells("D4:D5")
    # Row 6: empty interior row
    ws.append([])
    # Row 7: final data row
    ws.append(["Widget C", 3, "10.00", "Bluefin Ltd"])

    summary = wb.create_sheet("Summary")
    summary.append(["Metric", "Value"])
    summary.append(["Subtotal", "155.00"])
    summary.append(["Currency", "EUR"])

    buf = io.BytesIO()
    wb.save(buf)
    path.write_bytes(buf.getvalue())
    return path


def _semicolon_cp1252_csv(path: Path) -> Path:
    content = "Bezeichnung;Menge;Betrag\r\nMüller Kabel;3;45.00\r\n;;\r\nStecker;2;10.00\r\n"
    path.write_bytes(content.encode("cp1252"))
    return path


class TestFileRouter:
    def test_routes_supported_types_by_magic_bytes(self, tmp_path: Path) -> None:
        settings = _settings()
        pdf = digital_pdf(tmp_path / "wrong_ext.txt")
        png = _blurry_low_dpi_png(tmp_path / "img.bin")
        tiff = _multi_frame_tiff(tmp_path / "scan.dat", [["Page 1"]])
        xlsx = _multisheet_xlsx_with_merges(tmp_path / "book.bin")
        csv_file = _semicolon_cp1252_csv(tmp_path / "data.txt")
        jpg = tmp_path / "photo.bin"
        jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)

        assert route_file(pdf, settings).kind == PDF
        assert route_file(pdf, settings).pipeline is FileCategory.PDF
        assert route_file(png, settings).kind == PNG
        assert route_file(jpg, settings).kind == JPEG
        assert route_file(tiff, settings).kind == TIFF
        assert route_file(xlsx, settings).kind == XLSX
        assert route_file(csv_file, settings).kind == CSV

    def test_rejects_missing_empty_disguised_docx_and_disallowed(self, tmp_path: Path) -> None:
        settings = _settings()
        with pytest.raises(DocumentProcessingError) as missing_exc:
            route_file(tmp_path / "nope.pdf", settings)
        assert missing_exc.value.code is ErrorCode.FILE_MISSING

        empty = tmp_path / "empty.pdf"
        empty.write_bytes(b"")
        with pytest.raises(DocumentProcessingError) as empty_exc:
            route_file(empty, settings)
        assert empty_exc.value.code is ErrorCode.EMPTY_FILE

        exe = tmp_path / "fake.pdf"
        exe.write_bytes(b"MZ\x90\x00not a pdf")
        with pytest.raises(DocumentProcessingError) as exe_exc:
            route_file(exe, settings)
        assert exe_exc.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE

        docx = tmp_path / "doc.xlsx"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", "<w/>")
            zf.writestr("[Content_Types].xml", "<t/>")
        docx.write_bytes(buf.getvalue())
        with pytest.raises(DocumentProcessingError) as docx_exc:
            route_file(docx, settings)
        assert docx_exc.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE

        restricted = _settings(allowed_mime_types="application/pdf")
        png = _blurry_low_dpi_png(tmp_path / "a.png")
        with pytest.raises(DocumentProcessingError) as disallowed_exc:
            route_file(png, restricted)
        assert disallowed_exc.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE


class TestPdfPipeline:
    def test_corrupted_pdf_returns_typed_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "corrupt.pdf"
        bad.write_bytes(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"\x00\xffbad" * 64)
        with pytest.raises(DocumentProcessingError) as exc:
            list(process_pdf(bad, _settings()))
        assert exc.value.code is ErrorCode.CORRUPTED_FILE

    def test_password_protected_pdf_returns_typed_error(self, tmp_path: Path) -> None:
        enc = encrypted_pdf(tmp_path / "secret.pdf")
        with pytest.raises(DocumentProcessingError) as exc:
            list(process_pdf(enc, _settings()))
        assert exc.value.code is ErrorCode.PASSWORD_PROTECTED_PDF

    def test_sparse_and_garbled_text_detection(self) -> None:
        settings = _settings(
            pdf_min_digital_text_chars_per_page=30,
            pdf_max_garbled_char_ratio=0.15,
            pdf_min_alnum_ratio=0.45,
        )
        assert is_text_sparse_or_garbled("short", settings) == (True, "sparse_text")
        assert is_text_sparse_or_garbled("\ufffd" * 20 + "Invoice 1234567890", settings) == (
            True,
            "garbled_glyphs",
        )
        assert is_text_sparse_or_garbled("!@#$%^&*()_+-=[]{}|;':\",./<>?" * 2, settings) == (
            True,
            "low_alnum_ratio",
        )
        assert is_text_sparse_or_garbled("\n".join(INVOICE_LINES), settings) == (False, None)

    @requires_tesseract
    def test_mixed_pdf_falls_back_to_ocr_on_sparse_and_garbled_pages(self, tmp_path: Path) -> None:
        settings = _settings(ocr_dpi=200, pdf_page_batch_size=2)
        path = tmp_path / "mixed.pdf"
        doc = pymupdf.open()

        # Page 1: clean digital text
        p1 = doc.new_page()
        y = 72
        for line in INVOICE_LINES:
            p1.insert_text((72, y), line, fontsize=12)
            y += 18

        # Page 2: image-only scanned page (sparse text layer)
        scan_img = _render_text_image(["Scanned Page Two", "Total: 250.00 EUR"], dpi=200)
        ok, png_bytes = cv2.imencode(".png", scan_img)
        assert ok
        p2 = doc.new_page()
        p2.insert_image(p2.rect, stream=png_bytes.tobytes())

        # Page 3: garbled digital layer (symbols only) drawn over an image of real text
        p3_img = _render_text_image(["Recovered Page Three", "Invoice INV-GARBLE-9"], dpi=200)
        ok3, png3 = cv2.imencode(".png", p3_img)
        assert ok3
        p3 = doc.new_page()
        p3.insert_image(p3.rect, stream=png3.tobytes())
        # Add symbol-only text layer so PyMuPDF extracts >= 30 non-ws chars, all non-alnum
        p3.insert_text((72, 700), "!@#$%^&*()_+-=[]{}|;':\",./<>?!" * 2, fontsize=6)

        doc.save(str(path))
        doc.close()

        pages = [page for batch in process_pdf(path, settings) for page in batch]
        assert [p.page_number for p in pages] == [1, 2, 3]
        assert pages[0].extraction_method is ExtractionMethod.DIGITAL
        assert pages[1].extraction_method is ExtractionMethod.OCR
        assert pages[2].extraction_method is ExtractionMethod.OCR
        assert "Scanned Page Two" in pages[1].extracted_text
        assert "INV-GARBLE-9" in pages[2].extracted_text

    def test_1005_page_pdf_batches_progress_and_bounded_memory(self, tmp_path: Path) -> None:
        settings = _settings(pdf_page_batch_size=50, max_pdf_pages=1500)
        pdf_path = digital_pdf(tmp_path / "large_1005.pdf", pages=1005)
        progress_events: list[PdfProgress] = []

        tracemalloc.start()
        try:
            with open_pdf(pdf_path, settings) as doc:
                batch_sizes = [
                    len(batch)
                    for batch in iter_pdf_page_batches(
                        doc, settings, OcrEngine(settings), on_progress=progress_events.append
                    )
                ]
            _current, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert sum(batch_sizes) == 1005
        assert len(batch_sizes) == 21
        assert batch_sizes[-1] == 5
        assert len(progress_events) == 21
        assert progress_events[0].processed_pages == 50
        assert progress_events[-1].processed_pages == 1005
        assert progress_events[-1].total_pages == 1005
        assert progress_events[-1].percent == 100.0
        # Bounded Python allocations well under 32 MiB across 1,005 pages
        assert peak_bytes < 32 * 1024 * 1024


class TestImagePipeline:
    def test_preprocessing_steps_are_individually_toggleable(self) -> None:
        rgb = np.full((300, 400, 3), 240, dtype=np.uint8)
        for row in range(60, 240, 30):
            cv2.rectangle(rgb, (40, row), (360, row + 8), (15, 15, 15), -1)

        all_off = _settings(
            ocr_grayscale_enabled=False,
            ocr_upscale_enabled=False,
            ocr_denoise_enabled=False,
            ocr_deskew_enabled=False,
            ocr_adaptive_threshold_enabled=False,
        )
        res_off = preprocess_image(rgb, all_off, source_dpi=100.0)
        assert res_off.steps_applied == ()
        assert res_off.image.ndim == 3 and res_off.image.shape == rgb.shape

        only_gray = _settings(
            ocr_grayscale_enabled=True,
            ocr_upscale_enabled=False,
            ocr_denoise_enabled=False,
            ocr_deskew_enabled=False,
            ocr_adaptive_threshold_enabled=False,
        )
        res_gray = preprocess_image(rgb, only_gray, source_dpi=300.0)
        assert res_gray.steps_applied == ("grayscale",)
        assert res_gray.image.ndim == 2

        upscale_only = _settings(
            ocr_grayscale_enabled=True,
            ocr_upscale_enabled=True,
            ocr_min_dpi_for_upscale=200,
            ocr_target_dpi=300,
            ocr_upscale_max_factor=3.0,
            ocr_denoise_enabled=False,
            ocr_deskew_enabled=False,
            ocr_adaptive_threshold_enabled=False,
        )
        res_up = preprocess_image(rgb, upscale_only, source_dpi=150.0)
        assert res_up.steps_applied == ("grayscale", "upscale")
        assert res_up.scale_factor == 2.0
        assert res_up.image.shape == (600, 800)

        all_on = _settings(
            ocr_grayscale_enabled=True,
            ocr_upscale_enabled=True,
            ocr_denoise_enabled=True,
            ocr_deskew_enabled=True,
            ocr_adaptive_threshold_enabled=True,
        )
        # Rotate slightly so deskew triggers
        center = (200.0, 150.0)
        rot = cv2.warpAffine(
            rgb,
            cv2.getRotationMatrix2D(center, 4.0, 1.0),
            (400, 300),
            borderValue=(240, 240, 240),
        )
        res_all = preprocess_image(rot, all_on, source_dpi=150.0)
        assert res_all.steps_applied == (
            "grayscale",
            "upscale",
            "denoise",
            "deskew",
            "adaptive_threshold",
        )

    @requires_tesseract
    def test_blurry_low_dpi_image_ocr(self, tmp_path: Path) -> None:
        settings = _settings(
            ocr_upscale_enabled=True,
            ocr_min_dpi_for_upscale=200,
            ocr_target_dpi=300,
            ocr_denoise_enabled=True,
            ocr_adaptive_threshold_enabled=True,
        )
        path = _blurry_low_dpi_png(tmp_path / "blurry.png", dpi=110)
        results = process_image(path, settings)
        assert len(results) == 1
        res = results[0]
        assert res.scale_factor > 1.0
        assert "upscale" in res.steps_applied
        assert "adaptive_threshold" in res.steps_applied
        assert res.ocr_confidence is not None and 0.4 <= res.ocr_confidence <= 1.0
        assert "INV-2026-0042" in res.text
        assert "119.00" in res.text

    @requires_tesseract
    def test_multiframe_tiff_extracts_all_frames(self, tmp_path: Path) -> None:
        settings = _settings(pdf_page_batch_size=2)
        path = _multi_frame_tiff(
            tmp_path / "multi.tiff",
            [
                ["TIFF Frame One", "Invoice: INV-TIFF-1"],
                ["TIFF Frame Two", "Supplier: Copperline AG"],
                ["TIFF Frame Three", "Total: 880.00 EUR"],
            ],
        )
        assert count_frames(path, settings) == 3
        results = process_image(path, settings)
        assert [r.page_number for r in results] == [1, 2, 3]
        assert "INV-TIFF-1" in results[0].text
        assert "Copperline" in results[1].text
        assert "880.00" in results[2].text
        assert all(r.ocr_confidence is not None and r.ocr_confidence > 0.4 for r in results)


class TestSpreadsheetPipeline:
    def test_multisheet_xlsx_headers_merged_cells_and_empty_rows(self, tmp_path: Path) -> None:
        settings = _settings()
        path = _multisheet_xlsx_with_merges(tmp_path / "multi.xlsx")
        sheets = process_spreadsheet(path, settings)

        assert [s.sheet_name for s in sheets] == ["LineItems", "Summary"]
        first = sheets[0]
        assert first.headers == ["Item", "Qty", "Unit Price", "Vendor"]
        assert first.preamble_rows == [
            [
                "ACME Invoice Export",
                "ACME Invoice Export",
                "ACME Invoice Export",
                "ACME Invoice Export",
            ]
        ]
        assert first.empty_rows_skipped >= 2
        assert first.merged_cells_expanded >= 4  # A1:D1 (3) + D4:D5 (1)
        assert first.structured_rows == [
            {"Item": "Widget A", "Qty": "2", "Unit Price": "50.00", "Vendor": "Northwind GmbH"},
            {"Item": "Widget B", "Qty": "1", "Unit Price": "25.00", "Vendor": "Northwind GmbH"},
            {"Item": "Widget C", "Qty": "3", "Unit Price": "10.00", "Vendor": "Bluefin Ltd"},
        ]
        assert first.text.startswith(
            "Sheet: LineItems\nACME Invoice Export\nItem | Qty | Unit Price | Vendor"
        )
        assert "Widget B | 1 | 25.00 | Northwind GmbH" in first.text

        second = sheets[1]
        assert second.headers == ["Metric", "Value"]
        assert second.structured_rows == [
            {"Metric": "Subtotal", "Value": "155.00"},
            {"Metric": "Currency", "Value": "EUR"},
        ]

    def test_semicolon_cp1252_csv_encoding_and_delimiter_detection(self, tmp_path: Path) -> None:
        settings = _settings()
        path = _semicolon_cp1252_csv(tmp_path / "german.csv")
        sheets = process_spreadsheet(path, settings)

        assert len(sheets) == 1
        sheet = sheets[0]
        assert sheet.encoding == "cp1252"
        assert sheet.delimiter == ";"
        assert sheet.empty_rows_skipped == 1
        assert sheet.headers == ["Bezeichnung", "Menge", "Betrag"]
        assert sheet.structured_rows == [
            {"Bezeichnung": "Müller Kabel", "Menge": "3", "Betrag": "45.00"},
            {"Bezeichnung": "Stecker", "Menge": "2", "Betrag": "10.00"},
        ]
        assert "Müller Kabel | 3 | 45.00" in sheet.text

    def test_empty_spreadsheet_rejected(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty.xlsx"
        empty.write_bytes(b"")
        with pytest.raises(DocumentProcessingError) as exc:
            process_spreadsheet(empty, _settings())
        assert exc.value.code in {ErrorCode.EMPTY_FILE, ErrorCode.SPREADSHEET_PARSE_ERROR}


class TestWorkerFailureSafety:
    def test_corrupted_encrypted_and_missing_files_fail_without_crashing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = _settings(upload_dir=tmp_path)
        corrupt = tmp_path / "corrupt.pdf"
        corrupt.write_bytes(b"%PDF-1.7\nbroken")
        enc = encrypted_pdf(tmp_path / "enc.pdf")
        empty = tmp_path / "empty.pdf"
        empty.write_bytes(b"")
        missing = tmp_path / "gone.pdf"

        recorded_failures: list[str] = []

        class _NoopCtx:
            def __enter__(self) -> dict[str, Any]:
                return {}

            def __exit__(self, *_: object) -> None:
                return None

        class _FakeFactory:
            def __call__(self) -> _NoopCtx:
                return _NoopCtx()

        for sample_path, expected_prefix in [
            (corrupt, ErrorCode.CORRUPTED_FILE.value),
            (enc, ErrorCode.PASSWORD_PROTECTED_PDF.value),
            (empty, ErrorCode.EMPTY_FILE.value),
            (missing, ErrorCode.FILE_MISSING.value),
        ]:
            deps = PipelineDeps(
                settings=settings,
                session_factory=_FakeFactory(),  # type: ignore[arg-type]
                redactor=build_redactor(settings),
                ocr=OcrEngine(settings),
                embedder=HashEmbedder(settings.embedding_dimension),
                provider=ScriptedProvider([LLMConfigurationError("unused")]),
            )
            pipe = DocumentPipeline(deps)
            monkeypatch.setattr(pipe, "_claim", lambda _id, p=sample_path: (p, "application/pdf"))
            monkeypatch.setattr(
                pipe,
                "_fail",
                lambda _id, msg: (recorded_failures.append(msg), DocumentStatus.FAILED)[1],
            )
            monkeypatch.setattr(pipe.recorder, "stage", lambda *_a, **_kw: _NoopCtx())
            # Stub _set_page_count in case open_pdf succeeds (not expected for these 4)
            monkeypatch.setattr(pipe, "_set_page_count", lambda *_a, **_kw: None)

            status = pipe.run(uuid.uuid4())
            assert status is DocumentStatus.FAILED
            assert recorded_failures[-1].startswith(expected_prefix)
