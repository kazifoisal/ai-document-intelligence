"""Verify /samples files through real pipelines + test scripts/seed.py and scripts/smoke_test.py."""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.extraction.spreadsheet_extractor import extract_spreadsheet
from app.pipelines.file_router import CSV, JPEG, PDF, PNG, TIFF, XLS, XLSX, route_file
from app.pipelines.image_pipeline import OcrEngine, iter_image_page_batches
from app.pipelines.pdf_pipeline import iter_pdf_page_batches, open_pdf
from app.pipelines.spreadsheet_pipeline import iter_spreadsheet_pages
from app.repositories.inputs import (
    EXTRACTED_FIELDS,
    ExtractionCreate,
    FieldConfidence,
    LineItem,
)
from app.validation import CrossDocCandidate, ValidationContext, validate_extraction
from tests.fakes import ScriptedProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = REPO_ROOT / "samples"


def _load_script(script_name: str) -> Any:
    path = REPO_ROOT / "scripts" / script_name
    mod_name = f"script_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def test_samples_manifest_readme_and_file_routing() -> None:
    manifest = json.loads((SAMPLES_DIR / "manifest.json").read_text(encoding="utf-8"))
    readme = (SAMPLES_DIR / "README.md").read_text(encoding="utf-8")
    docs = manifest["documents"]
    assert len(docs) == 15

    settings = Settings(_env_file=None)
    expected_kinds = {
        "01_clean_digital_invoice.pdf": PDF,
        "02_scanned_invoice.pdf": PDF,
        "03_blurry_invoice.jpg": JPEG,
        "04_clean_invoice.png": PNG,
        "05_multipage_invoice.tiff": TIFF,
        "06_multisheet_invoice.xlsx": XLSX,
        "07_legacy_invoice.xls": XLS,
        "08_semicolon_invoice.csv": CSV,
        "09_corrupted.pdf": PDF,
        "10_password_protected.pdf": PDF,
        "11_math_error_invoice.pdf": PDF,
        "12a_duplicate_original.pdf": PDF,
        "12b_duplicate_copy.pdf": PDF,
        "13a_crossdoc_invoice.pdf": PDF,
        "13b_crossdoc_ledger.xlsx": XLSX,
    }

    for entry in docs:
        filename = entry["file"]
        path = SAMPLES_DIR / filename
        assert path.is_file(), f"missing sample file: {path}"
        assert filename in readme, f"{filename} not documented in samples/README.md"
        routed = route_file(path, settings)
        assert routed.kind == expected_kinds[filename]


def test_samples_real_pdf_ocr_spreadsheet_and_error_pipelines() -> None:
    settings = Settings(_env_file=None)
    ocr = OcrEngine(settings)

    # 1. Digital PDFs
    with open_pdf(SAMPLES_DIR / "01_clean_digital_invoice.pdf", settings) as doc:
        pages = [p for batch in iter_pdf_page_batches(doc, settings, ocr) for p in batch]
    assert len(pages) == 1
    assert "INV-2026-1001" in pages[0].extracted_text
    assert "499.80" in pages[0].extracted_text

    # 2. Scanned PDF + Blurry JPG + Clean PNG + Multi-frame TIFF via real OCR
    with open_pdf(SAMPLES_DIR / "02_scanned_invoice.pdf", settings) as doc:
        scanned_pages = [p for batch in iter_pdf_page_batches(doc, settings, ocr) for p in batch]
    assert len(scanned_pages) == 1
    assert "Bluefin" in scanned_pages[0].extracted_text

    blurry_pages = [
        p
        for batch in iter_image_page_batches(SAMPLES_DIR / "03_blurry_invoice.jpg", settings, ocr)
        for p in batch
    ]
    assert len(blurry_pages) == 1
    assert "Copperline" in blurry_pages[0].extracted_text

    png_pages = [
        p
        for batch in iter_image_page_batches(SAMPLES_DIR / "04_clean_invoice.png", settings, ocr)
        for p in batch
    ]
    assert len(png_pages) == 1
    assert "Larkspur" in png_pages[0].extracted_text

    tiff_pages = [
        p
        for batch in iter_image_page_batches(
            SAMPLES_DIR / "05_multipage_invoice.tiff", settings, ocr
        )
        for p in batch
    ]
    assert len(tiff_pages) == 2
    assert "INV-2026-1005" in tiff_pages[0].extracted_text
    assert "220.00" in tiff_pages[1].extracted_text

    # 3. Corrupted PDF and Password-Protected PDF fail with typed codes
    with (
        pytest.raises(DocumentProcessingError) as corrupt_exc,
        open_pdf(SAMPLES_DIR / "09_corrupted.pdf", settings),
    ):
        pass
    assert corrupt_exc.value.code is ErrorCode.CORRUPTED_FILE

    with (
        pytest.raises(DocumentProcessingError) as enc_exc,
        open_pdf(SAMPLES_DIR / "10_password_protected.pdf", settings),
    ):
        pass
    assert enc_exc.value.code is ErrorCode.PASSWORD_PROTECTED_PDF

    # 4. Spreadsheets (XLSX multi-sheet, BIFF8 XLS, semicolon CSV, cross-doc XLSX)
    xlsx_sheets = list(
        iter_spreadsheet_pages(SAMPLES_DIR / "06_multisheet_invoice.xlsx", XLSX, settings)
    )
    assert len(xlsx_sheets) == 2
    xlsx_out = extract_spreadsheet(
        xlsx_sheets,
        ScriptedProvider([]),
        settings,
        lambda _a: None,
    )
    assert xlsx_out.source == "spreadsheet_heuristic"
    assert xlsx_out.extraction.invoice_number == "INV-2026-1006"
    assert xlsx_out.extraction.total == Decimal("214.20")

    xls_sheets = list(iter_spreadsheet_pages(SAMPLES_DIR / "07_legacy_invoice.xls", XLS, settings))
    assert len(xls_sheets) == 1
    xls_out = extract_spreadsheet(
        xls_sheets,
        ScriptedProvider([]),
        settings,
        lambda _a: None,
    )
    assert xls_out.extraction.invoice_number == "INV-2026-1007"
    assert xls_out.extraction.total == Decimal("165.00")

    csv_sheets = list(
        iter_spreadsheet_pages(SAMPLES_DIR / "08_semicolon_invoice.csv", CSV, settings)
    )
    assert len(csv_sheets) == 1 and csv_sheets[0].delimiter == ";"
    csv_out = extract_spreadsheet(
        csv_sheets,
        ScriptedProvider([]),
        settings,
        lambda _a: None,
    )
    assert csv_out.extraction.invoice_number == "INV-2026-1008"
    assert csv_out.extraction.line_items[0].description == "Müller Kabel 5m"

    # 5. Math error (11) & Cross-doc reconciliation pair (13a vs 13b)
    math_ext = ExtractionCreate(
        invoice_number="INV-2026-1011",
        invoice_date=date(2026, 10, 11),
        supplier_name="Vertex Machining GmbH",
        customer_name="Globex Trading Ltd",
        subtotal=Decimal("100.00"),
        tax=Decimal("19.00"),
        total=Decimal("129.00"),
        currency="EUR",
        line_items=[
            LineItem(
                description="Precision Gear Set",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            )
        ],
        field_confidences={k: FieldConfidence(confidence=0.95) for k in EXTRACTED_FIELDS},
    )
    math_codes = {
        i.rule_code
        for i in validate_extraction(
            math_ext,
            ValidationContext(source_text="100.00 19.00 129.00", today=date(2026, 12, 4)),
            settings,
        )
    }
    assert "TOTAL_MISMATCH" in math_codes

    cross_sheets = list(
        iter_spreadsheet_pages(SAMPLES_DIR / "13b_crossdoc_ledger.xlsx", XLSX, settings)
    )
    cross_out = extract_spreadsheet(
        cross_sheets,
        ScriptedProvider([]),
        settings,
        lambda _a: None,
    )
    assert cross_out.extraction.invoice_number == "INV-2026-1013"
    assert cross_out.extraction.total == Decimal("1249.50")

    peer_pdf = CrossDocCandidate(
        document_id=uuid.uuid4(),
        extraction_id=uuid.uuid4(),
        version=1,
        original_filename="13a_crossdoc_invoice.pdf",
        mime_type="application/pdf",
        invoice_number="INV-2026-1013",
        invoice_date=date(2026, 10, 15),
        supplier_name="Nordic Steel AB",
        subtotal=Decimal("1000.00"),
        tax=Decimal("190.00"),
        total=Decimal("1190.00"),
        currency="EUR",
    )
    cross_codes = {
        i.rule_code
        for i in validate_extraction(
            cross_out.extraction,
            ValidationContext(
                source_text=cross_sheets[0].text,
                document_id=uuid.uuid4(),
                document_filename="13b_crossdoc_ledger.xlsx",
                document_mime_type=XLSX.mime_type,
                today=date(2026, 12, 4),
                cross_doc_matches=[peer_pdf],
            ),
            settings,
        )
    }
    assert "CROSS_DOC_MISMATCH" in cross_codes


def test_seed_uses_api_only_and_honors_pair_ordering() -> None:
    seed_src = (REPO_ROOT / "scripts" / "seed.py").read_text(encoding="utf-8")
    assert "sqlalchemy" not in seed_src.lower()
    assert "psycopg" not in seed_src.lower()

    seed_mod = _load_script("seed.py")
    events: list[str] = []
    counter = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal counter
        if request.method == "POST" and request.url.path == "/api/v1/documents":
            counter += 1
            body_text = request.content.decode("latin-1", errors="ignore")
            for name in (
                "12a_duplicate_original.pdf",
                "12b_duplicate_copy.pdf",
                "13a_crossdoc_invoice.pdf",
                "13b_crossdoc_ledger.xlsx",
            ):
                if name in body_text:
                    events.append(f"upload:{name}")
            doc_id = str(uuid.UUID(int=counter))
            return httpx.Response(
                202,
                json={
                    "jobs": [{"job_id": f"job-{counter}", "document": {"id": doc_id}}],
                    "total_uploaded": 1,
                },
            )
        if request.method == "GET" and request.url.path.startswith("/api/v1/documents/"):
            events.append(f"poll:{request.url.path.rsplit('/', 1)[-1]}")
            return httpx.Response(200, json={"status": "completed"})
        return httpx.Response(404)

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(handler)) as client:
        seeded = seed_mod.seed_samples(client, SAMPLES_DIR)

    assert len(seeded) == 15
    assert counter == 15
    assert events.index("upload:12a_duplicate_original.pdf") < events.index(
        "upload:12b_duplicate_copy.pdf"
    )
    assert events.index("upload:13a_crossdoc_invoice.pdf") < events.index(
        "upload:13b_crossdoc_ledger.xlsx"
    )
    assert len([e for e in events if e.startswith("poll:")]) == 2


def test_smoke_test_table_pass_fail_and_cleanup() -> None:
    smoke_mod = _load_script("smoke_test.py")
    manifest = json.loads((SAMPLES_DIR / "manifest.json").read_text(encoding="utf-8"))["documents"]

    def make_transport(*, break_math: bool) -> httpx.MockTransport:
        docs_by_id: dict[str, dict[str, Any]] = {}
        deleted: list[str] = []
        seq = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seq
            path = request.url.path
            if request.method == "POST" and path == "/api/v1/documents":
                raw = request.content.decode("latin-1", errors="ignore")
                matched = next(e for e in manifest if e["file"] in raw)
                seq += 1
                doc_id = str(uuid.UUID(int=seq))
                docs_by_id[doc_id] = matched
                return httpx.Response(
                    202,
                    json={
                        "jobs": [{"job_id": f"j-{seq}", "document": {"id": doc_id}}],
                        "total_uploaded": 1,
                    },
                )
            if request.method == "GET" and path.endswith("/result"):
                doc_id = path.split("/")[-2]
                expect = docs_by_id[doc_id]["expect"]
                is_broken = break_math and docs_by_id[doc_id]["file"] == "11_math_error_invoice.pdf"
                rules = [] if is_broken else expect.get("rules", [])
                return httpx.Response(
                    200,
                    json={"validation_issues": [{"rule_code": r} for r in rules]},
                )
            if request.method == "GET" and path.startswith("/api/v1/documents/"):
                doc_id = path.rsplit("/", 1)[-1]
                expect = docs_by_id[doc_id]["expect"]
                is_broken = break_math and docs_by_id[doc_id]["file"] == "11_math_error_invoice.pdf"
                status_val = "completed" if is_broken else expect["statuses"][0]
                prefix = expect.get("error_prefix")
                err_msg = f"{prefix} mock detail" if prefix else None
                return httpx.Response(
                    200,
                    json={
                        "id": doc_id,
                        "status": status_val,
                        "page_count": expect.get("page_count"),
                        "error_message": err_msg,
                    },
                )
            if request.method == "DELETE" and path.startswith("/api/v1/documents/"):
                deleted.append(path.rsplit("/", 1)[-1])
                return httpx.Response(204)
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        transport.deleted_ids = deleted  # type: ignore[attr-defined]
        return transport

    t_pass = make_transport(break_math=False)
    with httpx.Client(base_url="http://test", transport=t_pass) as client:
        rows, ok = smoke_mod.run_smoke_suite(client, SAMPLES_DIR, keep=False)
    assert ok is True
    assert len(rows) == 15
    assert len(t_pass.deleted_ids) == 15  # type: ignore[attr-defined]
    table_pass = smoke_mod.format_results_table(rows)
    assert "Smoke Summary: 15/15 PASSED" in table_pass

    t_fail = make_transport(break_math=True)
    with httpx.Client(base_url="http://test", transport=t_fail) as client:
        fail_rows, fail_ok = smoke_mod.run_smoke_suite(client, SAMPLES_DIR, keep=False)
    assert fail_ok is False
    table_fail = smoke_mod.format_results_table(fail_rows)
    assert "FAIL" in table_fail
    assert "Smoke Summary: 14/15 PASSED" in table_fail
