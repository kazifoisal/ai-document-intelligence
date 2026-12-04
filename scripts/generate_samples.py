"""Generate the deterministic /samples showcase suite and samples/manifest.json.

Usage: python scripts/generate_samples.py [--out samples]

Every document is clearly synthetic (fictional companies and amounts). The suite
covers clean digital PDF, scanned PDF, blurry JPG, PNG, multi-frame TIFF,
multi-sheet XLSX, legacy BIFF8 XLS, semicolon CSV, corrupted PDF, password-
protected PDF, math-error invoice, duplicate invoice pair, and PDF + Excel cross-
verification pair.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import struct
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
from openpyxl import Workbook
from PIL import Image, ImageDraw


def _render_text_image(
    lines: list[str],
    *,
    width: int = 1654,
    height: int = 2339,
    scale: int = 3,
    line_step: int = 86,
) -> np.ndarray[Any, Any]:
    """Render clean dark text onto a white page using Pillow (returns BGR numpy array)."""
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 140
    for idx, line in enumerate(lines):
        if y > height - 100:
            break
        prefix = ""
        if idx == 0:
            prefix = ""
        draw.text((130, y), f"{prefix}{line}", fill=(18, 18, 18), font_size=13 * scale)
        y += line_step
    rgb = np.array(img, dtype=np.uint8)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _write_digital_pdf(path: Path, lines: list[str], *, footer_note: str | None = None) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 56
    for idx, line in enumerate(lines):
        size = 16 if idx == 0 else 11
        page.insert_text((50, y), line, fontsize=size, fontname="helv")
        y += 22 if idx == 0 else 18
    if footer_note:
        page.insert_text((50, 790), footer_note, fontsize=8, fontname="helv")
    doc.save(str(path))
    doc.close()


def _write_scanned_pdf(path: Path, lines: list[str]) -> None:
    bgr = _render_text_image(lines, width=1240, height=1754, scale=2, line_step=66)
    ok, encoded = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    if not ok:
        raise RuntimeError("JPEG encode failed")
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=bytes(encoded))
    doc.save(str(path))
    doc.close()


def _write_blurry_jpg(path: Path, lines: list[str]) -> None:
    bgr = _render_text_image(lines, width=1240, height=1754, scale=2, line_step=66)
    blurred = cv2.GaussianBlur(bgr, (5, 5), 0.9)
    h, w = blurred.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), 1.1, 1.0)
    skewed = cv2.warpAffine(
        blurred,
        matrix,
        (w, h),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    cv2.imwrite(str(path), skewed, [int(cv2.IMWRITE_JPEG_QUALITY), 78])


def _write_clean_png(path: Path, lines: list[str]) -> None:
    bgr = _render_text_image(lines)
    cv2.imwrite(str(path), bgr)


def _write_multipage_tiff(path: Path, pages_lines: list[list[str]]) -> None:
    pil_frames: list[Image.Image] = []
    for lines in pages_lines:
        bgr = _render_text_image(lines, width=1240, height=1754, scale=2, line_step=66)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        pil_frames.append(Image.fromarray(rgb))
    pil_frames[0].save(
        str(path),
        format="TIFF",
        compression="tiff_deflate",
        save_all=True,
        append_images=pil_frames[1:],
    )


def _write_multisheet_xlsx(path: Path) -> None:
    wb = Workbook()
    ws_summary = wb.active
    assert ws_summary is not None
    ws_summary.title = "Summary"
    ws_summary.append(["Field", "Value", "Notes"])
    ws_summary.append(["Invoice Number", "INV-2026-1006", ""])
    ws_summary.append(["Invoice Date", "2026-10-06", ""])
    ws_summary.append(["Supplier Name", "Maple Ridge Printing Co", ""])
    ws_summary.append(["Customer Name", "Globex Trading Ltd", ""])
    ws_summary.append(["Currency", "EUR", ""])
    ws_summary.append(["Subtotal", "180.00", ""])
    ws_summary.append(["Tax", "34.20", ""])
    ws_summary.append(["Total", "214.20", ""])
    ws_summary.merge_cells("A10:B10")
    ws_summary["A10"] = "Synthetic multi-sheet invoice summary"

    ws_items = wb.create_sheet("LineItems")
    ws_items.append([])  # empty spacer row before header to exercise header detection
    ws_items.append(["Description", "Quantity", "Unit Price", "Amount"])
    ws_items.append(["Catalog Printing Batch", 2, "60.00", "120.00"])
    ws_items.append(["Matte Lamination Pack", 3, "20.00", "60.00"])
    wb.save(str(path))


def _write_crossdoc_xlsx(path: Path) -> None:
    """Create Excel ledger sharing INV-2026-1013 with discrepant totals for CROSS_DOC_MISMATCH."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "InvoiceLedger"
    ws.append(["field", "value", "qty", "unit_price", "amount"])
    ws.append(["invoice_number", "INV-2026-1013", "", "", ""])
    ws.append(["invoice_date", "2026-10-15", "", "", ""])
    ws.append(["supplier", "Nordic Steel AB", "", "", ""])
    ws.append(["customer", "Stark Fabrication AG", "", "", ""])
    ws.append(["currency", "EUR", "", "", ""])
    ws.append(["line_item", "Rolled Steel Beam 6m", 10, "105.00", "1050.00"])
    ws.append(["subtotal", "1050.00", "", "", ""])
    ws.append(["tax", "199.50", "", "", ""])
    ws.append(["total", "1249.50", "", "", ""])
    wb.save(str(path))


def _biff_record(opcode: int, payload: bytes) -> bytes:
    return struct.pack("<HH", opcode, len(payload)) + payload


def _biff8_str(text: str) -> bytes:
    raw = text.encode("latin-1")
    return struct.pack("<HB", len(raw), 0) + raw


def _biff8_short_str(text: str) -> bytes:
    raw = text.encode("latin-1")
    return struct.pack("<BB", len(raw), 0) + raw


def _write_legacy_xls(path: Path, rows: list[list[str]]) -> None:
    """Write a standards-compliant OLE2 + BIFF8 .xls workbook readable by xlrd."""
    bof_globals = _biff_record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0005, 0x0DBB, 2026, 0, 0))
    codepage = _biff_record(0x0042, struct.pack("<H", 1252))
    window1 = _biff_record(0x003D, struct.pack("<HHHHHHHHH", 0, 0, 12000, 8000, 0x38, 0, 0, 1, 600))
    xf_record = _biff_record(0x00E0, b"\x00" * 20)
    sheet_name = _biff8_short_str("Invoice")
    bounds_placeholder = _biff_record(0x0085, struct.pack("<IH", 0, 0) + sheet_name)
    eof = _biff_record(0x000A, b"")

    globals_prefix = bof_globals + codepage + window1 + xf_record
    sheet_offset = len(globals_prefix) + len(bounds_placeholder) + len(eof)
    boundsheet = _biff_record(0x0085, struct.pack("<IH", sheet_offset, 0) + sheet_name)

    bof_sheet = _biff_record(0x0809, struct.pack("<HHHHII", 0x0600, 0x0010, 0x0DBB, 2026, 0, 0))
    max_cols = max((len(r) for r in rows), default=0)
    dimensions = _biff_record(0x0200, struct.pack("<IIHHH", 0, len(rows), 0, max_cols, 0))
    cells: list[bytes] = []
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if val:
                cells.append(
                    _biff_record(0x0204, struct.pack("<HHH", r_idx, c_idx, 0) + _biff8_str(val))
                )

    workbook_raw = (
        globals_prefix + boundsheet + eof + bof_sheet + dimensions + b"".join(cells) + eof
    )
    # Pad to >= 4096 bytes so Workbook occupies full 512-byte FAT sectors (no MiniStream needed).
    padded_len = max(4096, ((len(workbook_raw) + 511) // 512) * 512)
    workbook = workbook_raw.ljust(padded_len, b"\x00")
    wb_sectors = len(workbook) // 512

    # Sector layout: 0 = FAT, 1 = Directory, 2..(2 + wb_sectors - 1) = Workbook
    fat_entries: list[int] = [0xFFFFFFFD, 0xFFFFFFFE]
    for s in range(wb_sectors):
        fat_entries.append(0xFFFFFFFE if s == wb_sectors - 1 else 2 + s + 1)
    while len(fat_entries) < 128:
        fat_entries.append(0xFFFFFFFF)
    fat_sector = struct.pack("<128I", *fat_entries)

    def dir_entry(
        name: str, obj_type: int, child: int, start_sec: int, size: int
    ) -> bytes:
        utf16 = (name + "\x00").encode("utf-16le")
        padded_name = utf16.ljust(64, b"\x00")
        return struct.pack(
            "<64sHBBIII16sIQQIQ",
            padded_name,
            len(utf16),
            obj_type,
            1,  # black node
            0xFFFFFFFF,
            0xFFFFFFFF,
            child,
            b"\x00" * 16,
            0,
            0,
            0,
            start_sec,
            size,
        )

    dir_sector = (
        dir_entry("Root Entry", 5, 1, 0xFFFFFFFE, 0)
        + dir_entry("Workbook", 2, 0xFFFFFFFF, 2, len(workbook))
        + b"\x00" * (2 * 128)
    )

    difat = [0] + [0xFFFFFFFF] * 108
    header = struct.pack(
        "<8s16sHHHHHHIIIIIIIIII109I",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
        b"\x00" * 16,
        0x003E,
        0x0003,
        0xFFFE,
        9,
        6,
        0,
        0,
        0,
        1,  # num FAT sectors
        1,  # first dir sector
        0,
        4096,
        0xFFFFFFFE,
        0,
        0xFFFFFFFE,
        0,
        *difat,
    )
    path.write_bytes(header + fat_sector + dir_sector + workbook)


def _write_semicolon_csv(path: Path) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["field", "value", "qty", "unit_price", "amount"])
    writer.writerow(["invoice_number", "INV-2026-1008", "", "", ""])
    writer.writerow(["invoice_date", "2026-10-08", "", "", ""])
    writer.writerow(["supplier", "Alpen Electro GmbH", "", "", ""])
    writer.writerow(["customer", "Hooli Services Inc", "", "", ""])
    writer.writerow(["currency", "EUR", "", "", ""])
    writer.writerow(["line_item", "Müller Kabel 5m", "4", "50.00", "200.00"])
    writer.writerow(["subtotal", "200.00", "", "", ""])
    writer.writerow(["tax", "38.00", "", "", ""])
    writer.writerow(["total", "238.00", "", "", ""])
    path.write_bytes(buf.getvalue().encode("utf-8"))


def _write_corrupted_pdf(path: Path) -> None:
    junk = bytes((i * 73 + 19) % 256 for i in range(512))
    path.write_bytes(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + junk)


def _write_password_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "Confidential encrypted sample invoice")
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )
    doc.close()


def generate_samples(out_dir: Path) -> dict[str, Any]:
    """Create all 15 sample documents and samples/manifest.json deterministically."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = []

    def add(
        filename: str,
        category: str,
        *,
        expected_statuses: list[str],
        expected_rules: list[str] | None = None,
        expected_error_prefix: str | None = None,
        expected_pages: int | None = None,
        wait_before_next: bool = False,
        notes: str = "",
    ) -> None:
        manifest.append(
            {
                "file": filename,
                "category": category,
                "expect": {
                    "upload_status": 202,
                    "statuses": expected_statuses,
                    "rules": expected_rules or [],
                    "error_prefix": expected_error_prefix,
                    "page_count": expected_pages,
                },
                "wait_before_next": wait_before_next,
                "notes": notes,
            }
        )

    _write_digital_pdf(
        out_dir / "01_clean_digital_invoice.pdf",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1001",
            "Invoice Date: 2026-10-01",
            "From: Northwind Components GmbH",
            "Bill To: Globex Trading Ltd",
            "Description | Qty | Unit Price | Amount",
            "Steel bracket M8 | 10 | 42.00 | 420.00",
            "Subtotal: 420.00 EUR",
            "Tax (19%): 79.80 EUR",
            "Total Due: 499.80 EUR",
        ],
    )
    add(
        "01_clean_digital_invoice.pdf",
        "digital_pdf",
        expected_statuses=["completed"],
        expected_pages=1,
        notes="Clean digital PDF extracted via PyMuPDF.",
    )

    _write_scanned_pdf(
        out_dir / "02_scanned_invoice.pdf",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1002",
            "Invoice Date: 2026-10-02",
            "From: Bluefin Office Supplies Ltd",
            "Bill To: Initrode Systems GmbH",
            "Description | Qty | Unit Price | Amount",
            "A4 Copy Paper Box | 10 | 30.00 | 300.00",
            "Subtotal: 300.00 USD",
            "Tax (10%): 30.00 USD",
            "Total Due: 330.00 USD",
        ],
    )
    add(
        "02_scanned_invoice.pdf",
        "scanned_pdf",
        expected_statuses=["completed", "needs_review"],
        expected_pages=1,
        notes="Image-only PDF falling back to Tesseract OCR.",
    )

    _write_blurry_jpg(
        out_dir / "03_blurry_invoice.jpg",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1003",
            "Invoice Date: 2026-10-03",
            "From: Copperline Industrial AG",
            "Bill To: Umbrella Retail BV",
            "Description | Qty | Unit Price | Amount",
            "Industrial Adhesive 1L | 6 | 30.00 | 180.00",
            "Subtotal: 180.00 EUR",
            "Tax (19%): 34.20 EUR",
            "Total Due: 214.20 EUR",
        ],
    )
    add(
        "03_blurry_invoice.jpg",
        "blurry_jpg",
        expected_statuses=["completed", "needs_review"],
        expected_pages=1,
        notes="Blurry & skewed JPEG exercising OpenCV deskew/denoise/thresholding.",
    )

    _write_clean_png(
        out_dir / "04_clean_invoice.png",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1004",
            "Invoice Date: 2026-10-04",
            "From: Larkspur Logistics BV",
            "Bill To: Hooli Services Inc",
            "Description | Qty | Unit Price | Amount",
            "Pallet Wrap Roll | 5 | 50.00 | 250.00",
            "Subtotal: 250.00 EUR",
            "Tax (19%): 47.50 EUR",
            "Total Due: 297.50 EUR",
        ],
    )
    add(
        "04_clean_invoice.png",
        "png",
        expected_statuses=["completed", "needs_review"],
        expected_pages=1,
        notes="Clean PNG image invoice processed through OCR.",
    )

    _write_multipage_tiff(
        out_dir / "05_multipage_invoice.tiff",
        [
            [
                "INVOICE (Page 1 of 2)",
                "Invoice Number: INV-2026-1005",
                "Invoice Date: 2026-10-05",
                "From: Quarry Peak Tools Inc",
                "Bill To: Vandelay Imports Ltd",
                "Description | Qty | Unit Price | Amount",
                "Safety Gloves Pair | 4 | 25.00 | 100.00",
            ],
            [
                "INVOICE (Page 2 of 2)",
                "Invoice Number: INV-2026-1005",
                "LED Panel 60x60 | 2 | 50.00 | 100.00",
                "Subtotal: 200.00 USD",
                "Tax (10%): 20.00 USD",
                "Total Due: 220.00 USD",
            ],
        ],
    )
    add(
        "05_multipage_invoice.tiff",
        "tiff",
        expected_statuses=["completed", "needs_review"],
        expected_pages=2,
        notes="2-frame TIFF exercising multi-frame image OCR.",
    )

    _write_multisheet_xlsx(out_dir / "06_multisheet_invoice.xlsx")
    add(
        "06_multisheet_invoice.xlsx",
        "xlsx",
        expected_statuses=["completed"],
        expected_pages=2,
        notes="Multi-sheet XLSX with merged title cell, empty spacer row, and 2 sheets.",
    )

    _write_legacy_xls(
        out_dir / "07_legacy_invoice.xls",
        [
            ["field", "value", "qty", "unit_price", "amount"],
            ["invoice_number", "INV-2026-1007", "", "", ""],
            ["invoice_date", "2026-10-07", "", "", ""],
            ["supplier", "Summit Hardware LLC", "", "", ""],
            ["customer", "Vandelay Imports Ltd", "", "", ""],
            ["currency", "USD", "", "", ""],
            ["line_item", "Hex Bolt Pack M10", "3", "50.00", "150.00"],
            ["subtotal", "150.00", "", "", ""],
            ["tax", "15.00", "", "", ""],
            ["total", "165.00", "", "", ""],
        ],
    )
    add(
        "07_legacy_invoice.xls",
        "xls",
        expected_statuses=["completed"],
        expected_pages=1,
        notes="Legacy binary BIFF8 .xls parsed via xlrd.",
    )

    _write_semicolon_csv(out_dir / "08_semicolon_invoice.csv")
    add(
        "08_semicolon_invoice.csv",
        "csv",
        expected_statuses=["completed"],
        expected_pages=1,
        notes="Semicolon-delimited UTF-8 CSV with umlaut description.",
    )

    _write_corrupted_pdf(out_dir / "09_corrupted.pdf")
    add(
        "09_corrupted.pdf",
        "corrupted_pdf",
        expected_statuses=["failed"],
        expected_error_prefix="corrupted_file:",
        notes="Truncated invalid PDF fails cleanly with corrupted_file.",
    )

    _write_password_pdf(out_dir / "10_password_protected.pdf")
    add(
        "10_password_protected.pdf",
        "password_pdf",
        expected_statuses=["failed"],
        expected_error_prefix="password_protected_pdf:",
        notes="AES-256 encrypted PDF fails cleanly with password_protected_pdf.",
    )

    _write_digital_pdf(
        out_dir / "11_math_error_invoice.pdf",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1011",
            "Invoice Date: 2026-10-11",
            "From: Vertex Machining GmbH",
            "Bill To: Globex Trading Ltd",
            "Description | Qty | Unit Price | Amount",
            "Precision Gear Set | 2 | 50.00 | 100.00",
            "Subtotal: 100.00 EUR",
            "Tax (19%): 19.00 EUR",
            "Total Due: 129.00 EUR",
        ],
    )
    add(
        "11_math_error_invoice.pdf",
        "math_error",
        expected_statuses=["needs_review"],
        expected_rules=["TOTAL_MISMATCH"],
        expected_pages=1,
        notes="Printed total 129.00 != 100.00 + 19.00 triggers TOTAL_MISMATCH and needs_review.",
    )

    dup_lines = [
        "INVOICE",
        "Invoice Number: INV-2026-1012",
        "Invoice Date: 2026-10-12",
        "From: Harbor Freight Parts Ltd",
        "Bill To: Initrode Systems GmbH",
        "Description | Qty | Unit Price | Amount",
        "Bearing Assembly | 5 | 100.00 | 500.00",
        "Subtotal: 500.00 GBP",
        "Tax (20%): 100.00 GBP",
        "Total Due: 600.00 GBP",
    ]
    _write_digital_pdf(
        out_dir / "12a_duplicate_original.pdf", dup_lines, footer_note="Copy: Original"
    )
    add(
        "12a_duplicate_original.pdf",
        "duplicate_original",
        expected_statuses=["completed"],
        expected_pages=1,
        wait_before_next=True,
        notes="First upload of INV-2026-1012 succeeds cleanly; pair waits before 12b.",
    )

    _write_digital_pdf(
        out_dir / "12b_duplicate_copy.pdf", dup_lines, footer_note="Copy: Reprint #2"
    )
    add(
        "12b_duplicate_copy.pdf",
        "duplicate_copy",
        expected_statuses=["needs_review"],
        expected_rules=["DUPLICATE_INVOICE"],
        expected_pages=1,
        notes="Second copy with same invoice number + supplier triggers DUPLICATE_INVOICE.",
    )

    _write_digital_pdf(
        out_dir / "13a_crossdoc_invoice.pdf",
        [
            "INVOICE",
            "Invoice Number: INV-2026-1013",
            "Invoice Date: 2026-10-15",
            "From: Nordic Steel AB",
            "Bill To: Stark Fabrication AG",
            "Description | Qty | Unit Price | Amount",
            "Rolled Steel Beam 6m | 10 | 100.00 | 1000.00",
            "Subtotal: 1000.00 EUR",
            "Tax (19%): 190.00 EUR",
            "Total Due: 1190.00 EUR",
        ],
    )
    add(
        "13a_crossdoc_invoice.pdf",
        "crossdoc_pdf",
        expected_statuses=["completed"],
        expected_pages=1,
        wait_before_next=True,
        notes=(
            "Baseline PDF for cross-document reconciliation (1190.00 EUR); "
            "pair waits before 13b."
        ),
    )

    _write_crossdoc_xlsx(out_dir / "13b_crossdoc_ledger.xlsx")
    add(
        "13b_crossdoc_ledger.xlsx",
        "crossdoc_xlsx",
        expected_statuses=["needs_review"],
        expected_rules=["CROSS_DOC_MISMATCH"],
        expected_pages=1,
        notes="Matching INV-2026-1013 Excel ledger with 1249.50 EUR triggers CROSS_DOC_MISMATCH.",
    )

    payload = {"version": 1, "documents": manifest}
    (out_dir / "manifest.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "samples")
    args = parser.parse_args()
    result = generate_samples(args.out)
    print(f"Generated {len(result['documents'])} sample files in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
