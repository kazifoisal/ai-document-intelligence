"""Generate a deterministic, clearly SYNTHETIC evaluation corpus with ground truth.

Usage:  python evaluation/generate_corpus.py [--out samples/synthetic] [--seed 42] [--no-large]

Every document is fictional (made-up companies, numbers). The manifest
``ground_truth.json`` records, per file: what the upload/pipeline outcome should be,
the true field values (``null`` when the field is intentionally absent), the
validation rules that must fire, and the exact text rendered (for OCR error rates).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
from openpyxl import Workbook

CENT = Decimal("0.01")
SUPPLIERS = [
    "Northwind Components GmbH", "Bluefin Office Supplies Ltd", "Copperline Industrial AG",
    "Larkspur Logistics BV", "Quarry Peak Tools Inc", "Maple Ridge Printing Co",
]
CUSTOMERS = [
    "Globex Trading Ltd", "Initrode Systems GmbH", "Umbrella Retail BV",
    "Hooli Services Inc", "Vandelay Imports Ltd", "Stark Fabrication AG",
]
ITEMS = [
    "Steel bracket M8", "A4 copy paper box", "Industrial adhesive 1L", "Safety gloves pair",
    "Cable tie pack", "Toner cartridge black", "Pallet wrap roll", "LED panel 60x60",
]
CURRENCIES = [("EUR", "EUR"), ("GBP", "GBP"), ("USD", "USD")]
TAX_RATES = [Decimal("0.19"), Decimal("0.20"), Decimal("0.07"), Decimal("0.10")]


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Invoice:
    invoice_number: str
    invoice_date: date
    supplier_name: str
    customer_name: str | None
    currency: str
    items: list[tuple[str, int, Decimal]]
    tax_rate: Decimal
    total_override: Decimal | None = None
    show_date: bool = True
    thousands: bool = False
    fields_absent: set[str] = field(default_factory=set)

    @property
    def subtotal(self) -> Decimal:
        return money(sum((Decimal(q) * p for _, q, p in self.items), Decimal("0")))

    @property
    def tax(self) -> Decimal:
        return money(self.subtotal * self.tax_rate)

    @property
    def total(self) -> Decimal:
        return self.total_override if self.total_override is not None else self.subtotal + self.tax

    def fmt(self, value: Decimal) -> str:
        return f"{value:,.2f}" if self.thousands else f"{value:.2f}"

    def lines(self) -> list[str]:
        out = ["INVOICE", f"Invoice Number: {self.invoice_number}"]
        if self.show_date:
            out.append(f"Invoice Date: {self.invoice_date.isoformat()}")
        out.append(f"From: {self.supplier_name}")
        if self.customer_name:
            out.append(f"Bill To: {self.customer_name}")
        out.append("Description | Qty | Unit Price | Amount")
        for desc, qty, price in self.items:
            out.append(f"{desc} | {qty} | {self.fmt(price)} | {self.fmt(money(Decimal(qty) * price))}")
        pct = (self.tax_rate * 100).quantize(Decimal("1"))
        out += [
            f"Subtotal: {self.fmt(self.subtotal)} {self.currency}",
            f"Tax ({pct}%): {self.fmt(self.tax)} {self.currency}",
            f"Total Due: {self.fmt(self.total)} {self.currency}",
            "Payment terms: 30 days net. Thank you for your business.",
        ]
        return out

    def truth(self) -> dict[str, Any]:
        return {
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date.isoformat() if self.show_date else None,
            "supplier_name": self.supplier_name,
            "customer_name": self.customer_name,
            "subtotal": str(self.subtotal),
            "tax": str(self.tax),
            "total": str(self.total),
            "currency": self.currency,
            "line_item_count": len(self.items),
        }


def random_invoice(rng: random.Random, index: int) -> Invoice:
    items = [
        (rng.choice(ITEMS), rng.randint(1, 12), money(Decimal(rng.randint(150, 25000)) / 100))
        for _ in range(rng.randint(2, 5))
    ]
    return Invoice(
        invoice_number=f"INV-2026-{1000 + index:04d}",
        invoice_date=date(2026, 1, 5) + timedelta(days=rng.randint(0, 300)),
        supplier_name=rng.choice(SUPPLIERS),
        customer_name=rng.choice(CUSTOMERS),
        currency=rng.choice(CURRENCIES)[0],
        items=items,
        tax_rate=rng.choice(TAX_RATES),
    )


def render_pdf(lines: list[str], extra_pages: int = 0) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 60.0
    for i, line in enumerate(lines):
        page.insert_text((60, y), line, fontsize=16 if i == 0 else 11)
        y += 22 if i == 0 else 17
    filler = (
        "Appendix: general terms and conditions of sale. This page intentionally contains "
        "boilerplate text that is not part of the invoice data."
    )
    for n in range(extra_pages):
        extra = doc.new_page()
        extra.insert_textbox(pymupdf.Rect(60, 60, 540, 780), f"Page {n + 2}. {filler}", fontsize=10)
    data = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


def degrade(gray: np.ndarray, rng: random.Random) -> np.ndarray:
    """Simulate a scan: slight rotation, blur, and sensor noise (deterministic per rng)."""
    angle = rng.uniform(-2.0, 2.0)
    h, w = gray.shape
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rotated = cv2.warpAffine(gray, matrix, (w, h), borderValue=255)
    blurred = cv2.GaussianBlur(rotated, (3, 3), 0)
    noise = np.random.default_rng(rng.randint(0, 2**31)).normal(0, 10, blurred.shape)
    return np.clip(blurred.astype(np.float64) + noise, 0, 255).astype(np.uint8)


def page_image(lines: list[str], dpi: int, rng: random.Random) -> np.ndarray:
    doc = pymupdf.open(stream=render_pdf(lines), filetype="pdf")
    pix = doc[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    doc.close()
    return degrade(gray, rng)


def image_pdf(gray: np.ndarray) -> bytes:
    ok, png = cv2.imencode(".png", gray)
    assert ok
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=png.tobytes())
    data = doc.tobytes(deflate=True)
    doc.close()
    return data


def xlsx_bytes(inv: Invoice) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Invoice"
    for label, value in [
        ("Invoice Number", inv.invoice_number),
        ("Invoice Date", inv.invoice_date.isoformat()),
        ("Supplier", inv.supplier_name),
        ("Customer", inv.customer_name or ""),
        ("Currency", inv.currency),
    ]:
        ws.append([label, value])
    ws.append([])
    ws.append(["Description", "Qty", "Unit Price", "Amount"])
    for desc, qty, price in inv.items:
        ws.append([desc, qty, f"{price:.2f}", f"{money(Decimal(qty) * price):.2f}"])
    ws.append([])
    ws.append(["Subtotal", f"{inv.subtotal:.2f}"])
    ws.append(["Tax", f"{inv.tax:.2f}"])
    ws.append(["Total", f"{inv.total:.2f}"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(inv: Invoice) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["field", "value", "qty", "unit_price", "amount"])
    writer.writerow(["invoice_number", inv.invoice_number, "", "", ""])
    writer.writerow(["invoice_date", inv.invoice_date.isoformat(), "", "", ""])
    writer.writerow(["supplier", inv.supplier_name, "", "", ""])
    writer.writerow(["customer", inv.customer_name or "", "", "", ""])
    writer.writerow(["currency", inv.currency, "", "", ""])
    for desc, qty, price in inv.items:
        writer.writerow(["line_item", desc, qty, f"{price:.2f}", f"{money(Decimal(qty) * price):.2f}"])
    writer.writerow(["subtotal", f"{inv.subtotal:.2f}", "", "", ""])
    writer.writerow(["tax", f"{inv.tax:.2f}", "", "", ""])
    writer.writerow(["total", f"{inv.total:.2f}", "", "", ""])
    return buf.getvalue().encode()


def entry(name: str, category: str, data: bytes, *, inv: Invoice | None = None,
          upload_status: int = 202, final_status: list[str] | None = None,
          error_code: str | None = None, expected_rules: list[str] | None = None,
          ocr: bool = False, note: str = "") -> dict[str, Any]:
    return {
        "file": name,
        "category": category,
        "synthetic": True,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "note": note,
        "expect": {
            "upload_status": upload_status,
            "final_status": final_status or (["completed", "needs_review"] if upload_status == 202 else []),
            "error_code": error_code,
            "fields": inv.truth() if inv else None,
            "expected_rules": expected_rules or [],
            "ocr": ocr,
            "source_text": "\n".join(inv.lines()) if inv else None,
        },
    }


def generate(out: Path, seed: int, include_large: bool) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = []

    def write(name: str, data: bytes) -> bytes:
        (out / name).write_bytes(data)
        return data

    index = 0
    for i in range(1, 7):  # clean digital PDFs (two use thousands separators)
        inv = random_invoice(rng, index := index + 1)
        inv.thousands = i in (5, 6)
        manifest.append(entry(f"digital_invoice_{i:02d}.pdf", "digital_pdf",
                              write(f"digital_invoice_{i:02d}.pdf", render_pdf(inv.lines())), inv=inv))
    for i in range(1, 5):  # scanned (image-only) PDFs
        inv = random_invoice(rng, index := index + 1)
        data = image_pdf(page_image(inv.lines(), 200, rng))
        manifest.append(entry(f"scanned_invoice_{i:02d}.pdf", "scanned_pdf",
                              write(f"scanned_invoice_{i:02d}.pdf", data), inv=inv, ocr=True))
    for i, ext in enumerate(("png", "jpg"), start=1):  # photographed / image uploads
        inv = random_invoice(rng, index := index + 1)
        ok, buf = cv2.imencode(f".{ext}", page_image(inv.lines(), 200, rng))
        assert ok
        manifest.append(entry(f"image_invoice_{i:02d}.{ext}", f"image_{ext}",
                              write(f"image_invoice_{i:02d}.{ext}", buf.tobytes()), inv=inv, ocr=True))
    inv = random_invoice(rng, index := index + 1)
    manifest.append(entry("spreadsheet_invoice_01.xlsx", "xlsx",
                          write("spreadsheet_invoice_01.xlsx", xlsx_bytes(inv)), inv=inv))
    inv = random_invoice(rng, index := index + 1)
    manifest.append(entry("spreadsheet_invoice_02.csv", "csv",
                          write("spreadsheet_invoice_02.csv", csv_bytes(inv)), inv=inv))

    # Honesty probe: customer and date are NOT on the document -> must come back null.
    inv = random_invoice(rng, index := index + 1)
    inv.customer_name, inv.show_date = None, False
    manifest.append(entry("missing_fields_invoice.pdf", "digital_pdf_missing_fields",
                          write("missing_fields_invoice.pdf", render_pdf(inv.lines())), inv=inv,
                          final_status=["needs_review"], expected_rules=["MISSING_REQUIRED_FIELD"],
                          note="invoice_date and customer_name intentionally absent"))
    # Arithmetic error printed on the document.
    inv = random_invoice(rng, index := index + 1)
    inv.total_override = inv.subtotal + inv.tax + Decimal("25.00")
    manifest.append(entry("inconsistent_totals_invoice.pdf", "digital_pdf_inconsistent",
                          write("inconsistent_totals_invoice.pdf", render_pdf(inv.lines())), inv=inv,
                          final_status=["needs_review"], expected_rules=["TOTAL_MISMATCH"],
                          note="printed total = subtotal + tax + 25.00"))
    # Duplicate pair: same invoice identity, different file bytes (b must be uploaded after a).
    inv = random_invoice(rng, index := index + 1)
    manifest.append(entry("duplicate_invoice_a.pdf", "digital_pdf_duplicate",
                          write("duplicate_invoice_a.pdf", render_pdf(inv.lines())), inv=inv))
    dup_lines = [*inv.lines(), "COPY - resent for your records"]
    manifest.append(entry("duplicate_invoice_b.pdf", "digital_pdf_duplicate",
                          write("duplicate_invoice_b.pdf", render_pdf(dup_lines)), inv=inv,
                          final_status=["needs_review"], expected_rules=["DUPLICATE_INVOICE"],
                          note="same invoice number/supplier as duplicate_invoice_a.pdf"))

    # Failure modes.
    corrupted = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + bytes(rng.getrandbits(8) for _ in range(512))
    manifest.append(entry("corrupted.pdf", "corrupted_pdf", write("corrupted.pdf", corrupted),
                          final_status=["failed"], error_code="corrupted_file|empty_document",
                          note="PDF magic header followed by corrupted binary payload"))
    enc = pymupdf.open()
    enc.new_page().insert_text((60, 60), "Confidential invoice")
    encrypted = enc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u-secret", owner_pw="o-secret")
    enc.close()
    manifest.append(entry("password_protected.pdf", "encrypted_pdf",
                          write("password_protected.pdf", encrypted),
                          final_status=["failed"], error_code="password_protected_pdf"))
    manifest.append(entry("empty.pdf", "empty_file", write("empty.pdf", b""),
                          upload_status=400, error_code="empty_file"))
    manifest.append(entry("not_really_a.pdf", "disguised_executable",
                          write("not_really_a.pdf", b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 200),
                          upload_status=415, error_code="unsupported_file_type",
                          note="Windows executable header with a .pdf extension"))

    if include_large:
        inv = random_invoice(rng, index := index + 1)
        manifest.append(entry("large_1000_pages.pdf", "large_pdf",
                              write("large_1000_pages.pdf", render_pdf(inv.lines(), extra_pages=999)),
                              inv=inv, note="invoice on page 1 + 999 boilerplate pages"))

    (out / "ground_truth.json").write_text(json.dumps(
        {"synthetic": True, "seed": seed, "generator": "evaluation/generate_corpus.py",
         "documents": manifest}, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("samples/synthetic"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-large", action="store_true", help="skip the 1000-page PDF")
    args = parser.parse_args()
    manifest = generate(args.out, args.seed, include_large=not args.no_large)
    print(f"wrote {len(manifest)} documents + ground_truth.json to {args.out}")


if __name__ == "__main__":
    main()
