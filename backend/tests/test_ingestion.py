"""Tests for content-based type detection, filename sanitization and upload storage."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from app.core.config import Settings
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.ingestion.file_types import CSV, JPEG, PDF, PNG, TIFF, XLSX, detect_file_kind
from app.ingestion.filenames import sanitize_filename
from app.ingestion.storage import safe_child, store_upload
from tests.files import digital_pdf, png_invoice, xlsx_invoice

SNIFF = 65536


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


class TestDetection:
    def test_real_files(self, tmp_path: Path) -> None:
        assert detect_file_kind(digital_pdf(tmp_path / "a.bin"), SNIFF) == PDF
        assert detect_file_kind(png_invoice(tmp_path / "b.bin"), SNIFF) == PNG
        assert detect_file_kind(xlsx_invoice(tmp_path / "c.bin"), SNIFF) == XLSX

    def test_signatures(self, tmp_path: Path) -> None:
        assert detect_file_kind(_write(tmp_path, "j", b"\xff\xd8\xff\xe0rest"), SNIFF) == JPEG
        assert detect_file_kind(_write(tmp_path, "t", b"II*\x00rest"), SNIFF) == TIFF

    def test_extension_is_ignored(self, tmp_path: Path) -> None:
        exe = _write(tmp_path, "invoice.pdf", b"MZ\x90\x00 this is a windows executable")
        assert detect_file_kind(exe, SNIFF) is None

    def test_csv_by_content(self, tmp_path: Path) -> None:
        csv_file = _write(tmp_path, "x.txt", b"name,amount\nwidget,10.00\ngadget,5.50\n")
        assert detect_file_kind(csv_file, SNIFF) == CSV

    def test_prose_is_not_csv(self, tmp_path: Path) -> None:
        prose = _write(tmp_path, "p.csv", b"Hello there.\nThis is just a letter, not a table.\n")
        assert detect_file_kind(prose, SNIFF) is None

    def test_binary_garbage_and_non_excel_zip_rejected(self, tmp_path: Path) -> None:
        assert detect_file_kind(_write(tmp_path, "g", bytes(range(256)) * 10), SNIFF) is None
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", "<w/>")
            archive.writestr("[Content_Types].xml", "<t/>")
        assert detect_file_kind(_write(tmp_path, "d.xlsx", buffer.getvalue()), SNIFF) is None

    def test_ole2_that_is_not_a_workbook_rejected(self, tmp_path: Path) -> None:
        fake = _write(tmp_path, "f.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
        assert detect_file_kind(fake, SNIFF) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\evil.pdf", "evil.pdf"),
        ("invoice 2026.pdf", "invoice 2026.pdf"),
        (".hidden.pdf", "hidden.pdf"),
        ("in\u202evoice\x00.pdf", "invoice.pdf"),
        ("a<b>c|d?.pdf", "a_b_c_d_.pdf"),
        ("", "upload"),
        (None, "upload"),
        ("....", "upload"),
        ("Rechnung_März.pdf", "Rechnung_März.pdf"),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw, 255) == expected


def test_sanitize_truncates_keeping_extension() -> None:
    name = sanitize_filename("x" * 300 + ".pdf", 50)
    assert len(name) == 50 and name.endswith(".pdf")


def test_safe_child_blocks_traversal(tmp_path: Path) -> None:
    assert safe_child(tmp_path, "abc.pdf").parent == tmp_path.resolve()
    with pytest.raises(ValueError):
        safe_child(tmp_path, "../escape.pdf")
    with pytest.raises(ValueError):
        safe_child(tmp_path, "sub/inner.pdf")


class TestStoreUpload:
    def _settings(self, tmp_path: Path, **overrides: object) -> Settings:
        return Settings(_env_file=None, upload_dir=tmp_path / "uploads", **overrides)  # type: ignore[call-arg]

    def test_stores_valid_pdf_with_hash_and_uuid_name(self, tmp_path: Path) -> None:
        pdf = digital_pdf(tmp_path / "src.pdf")
        settings = self._settings(tmp_path, upload_chunk_size_bytes=4096)
        with pdf.open("rb") as handle:
            stored = store_upload(handle, "../../My Invoice.pdf", settings)
        assert stored.kind == PDF
        assert stored.original_filename == "My Invoice.pdf"
        assert stored.path.parent == settings.upload_dir.resolve()
        assert stored.path.name != "My Invoice.pdf" and stored.path.suffix == ".pdf"
        import hashlib

        assert stored.sha256 == hashlib.sha256(pdf.read_bytes()).hexdigest()
        assert stored.size_bytes == pdf.stat().st_size

    def test_rejects_empty(self, tmp_path: Path) -> None:
        with pytest.raises(DocumentProcessingError) as exc:
            store_upload(io.BytesIO(b""), "e.pdf", self._settings(tmp_path))
        assert exc.value.code is ErrorCode.EMPTY_FILE

    def test_rejects_too_large_without_reading_everything(self, tmp_path: Path) -> None:
        settings = self._settings(tmp_path, max_upload_size_mb=1, upload_chunk_size_bytes=65536)
        big = io.BytesIO(b"%PDF-" + b"0" * (2 * 1024 * 1024))
        with pytest.raises(DocumentProcessingError) as exc:
            store_upload(big, "big.pdf", settings)
        assert exc.value.code is ErrorCode.FILE_TOO_LARGE
        assert big.tell() < 2 * 1024 * 1024  # stopped early

    def test_rejects_unsupported_and_leaves_no_files(self, tmp_path: Path) -> None:
        settings = self._settings(tmp_path)
        with pytest.raises(DocumentProcessingError) as exc:
            store_upload(io.BytesIO(b"MZ\x90\x00binary"), "x.pdf", settings)
        assert exc.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE
        leftovers = [p for p in settings.upload_dir.rglob("*") if p.is_file()]
        assert leftovers == []

    def test_rejects_type_not_in_allow_list(self, tmp_path: Path) -> None:
        settings = self._settings(tmp_path, allowed_mime_types="application/pdf")
        png = png_invoice(tmp_path / "i.png")
        with png.open("rb") as handle, pytest.raises(DocumentProcessingError) as exc:
            store_upload(handle, "i.png", settings)
        assert exc.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE
