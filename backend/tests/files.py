"""Builders for real test files (PDF, images, spreadsheets) generated on the fly."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from openpyxl import Workbook

INVOICE_LINES = [
    "INVOICE",
    "Invoice Number: INV-2026-0042",
    "Invoice Date: 2026-11-15",
    "Supplier: ACME Industrial GmbH",
    "Bill To: Globex Corporation",
    "Widget A   2 x 50.00 = 100.00",
    "Subtotal: 100.00",
    "VAT 19%: 19.00",
    "Total: 119.00 EUR",
]


def digital_pdf(path: Path, pages: int = 1, lines: list[str] | None = None) -> Path:
    """A text-layer PDF; page 1 has the invoice lines, other pages filler text."""
    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page()
        body = lines or INVOICE_LINES
        text_lines = body if index == 0 else [f"Appendix page {index + 1} terms and conditions."]
        y = 72
        for line in text_lines:
            page.insert_text((72, y), line, fontsize=12)
            y += 20
    doc.save(str(path))
    doc.close()
    return path


def scanned_pdf(path: Path, dpi: int = 200) -> Path:
    """An image-only PDF (no text layer) made by rasterising a digital invoice page."""
    src = pymupdf.open()
    page = src.new_page()
    y = 72
    for line in INVOICE_LINES:
        page.insert_text((72, y), line, fontsize=14)
        y += 24
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    out = pymupdf.open()
    target = out.new_page(width=page.rect.width, height=page.rect.height)
    target.insert_image(target.rect, pixmap=pix)
    out.save(str(path))
    out.close()
    src.close()
    return path


def png_invoice(path: Path, dpi: int = 200) -> Path:
    """A PNG image of the invoice text."""
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in INVOICE_LINES:
        page.insert_text((72, y), line, fontsize=14)
        y += 24
    page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).save(str(path), output="png")
    doc.close()
    return path


def encrypted_pdf(path: Path) -> Path:
    """A PDF that requires a user password."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret invoice")
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="user-pass",
        owner_pw="owner-pass",
    )
    doc.close()
    return path


def xlsx_invoice(path: Path) -> Path:
    """A two-sheet workbook."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Invoice"
    for row in [
        ["Invoice Number", "INV-77"],
        ["Supplier", "ACME GmbH"],
        ["Total", "119.00"],
    ]:
        ws.append(row)
    wb.create_sheet("Notes").append(["Paid by bank transfer"])
    buffer = io.BytesIO()
    wb.save(buffer)
    path.write_bytes(buffer.getvalue())
    return path
