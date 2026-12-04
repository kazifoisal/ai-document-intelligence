"""Deterministic Faker + ReportLab synthetic benchmark dataset generator (~150 docs + 1000p PDF).

Usage:
    python evaluation/generate_dataset.py [--out evaluation/dataset] [--seed 2026]
                                          [--stress-pages 1000] [--quick]

Every document is completely synthetic (Faker-generated companies, addresses, line items,
and amounts). The output manifest ``ground_truth.json`` records per-file expected
upload outcomes, statuses, error codes, validation rules, exact rendered source text
(for OCR CER), and structured invoice ground truth (for per-field accuracy & line-item F1).
"""

from __future__ import annotations

import argparse
import csv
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
from faker import Faker
from openpyxl import Workbook
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

CENT = Decimal("0.01")
CURRENCIES = ("EUR", "USD", "GBP", "CHF", "CAD", "AUD")
LAYOUTS = ("classic_table", "modern_accent", "minimal_split", "european_grid")
NUMBER_FORMATS = ("us_comma", "eu_dot", "plain")
DATE_FORMATS = ("iso", "us", "eu", "long")
TAX_RATES = (Decimal("0.07"), Decimal("0.10"), Decimal("0.19"), Decimal("0.20"))


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class LineSpec:
    description: str
    quantity: int
    unit_price: Decimal
    amount_override: Decimal | None = None

    @property
    def amount(self) -> Decimal:
        if self.amount_override is not None:
            return self.amount_override
        return money(Decimal(self.quantity) * self.unit_price)


@dataclass
class InvoiceSpec:
    invoice_number: str
    invoice_date: date | None
    supplier_name: str
    supplier_address: str
    customer_name: str | None
    customer_address: str | None
    currency: str
    items: list[LineSpec]
    tax_rate: Decimal
    number_format: str
    date_format: str
    layout: str
    total_override: Decimal | None = None
    omit_invoice_number: bool = False
    omit_invoice_date: bool = False
    omit_supplier_name: bool = False
    footer_note: str | None = None
    expected_rules: list[str] = field(default_factory=list)

    @property
    def subtotal(self) -> Decimal:
        return money(sum((item.amount for item in self.items), Decimal("0.00")))

    @property
    def tax(self) -> Decimal:
        return money(self.subtotal * self.tax_rate)

    @property
    def total(self) -> Decimal:
        return self.total_override if self.total_override is not None else self.subtotal + self.tax

    def format_num(self, val: Decimal | int) -> str:
        if isinstance(val, int):
            return str(val)
        formatted = f"{val:,.2f}"
        if self.number_format == "eu_dot":
            return formatted.replace(",", "X").replace(".", ",").replace("X", ".")
        if self.number_format == "plain":
            return f"{val:.2f}"
        return formatted

    def format_date(self, d: date) -> str:
        if self.date_format == "us":
            return d.strftime("%m/%d/%Y")
        if self.date_format == "eu":
            return d.strftime("%d.%m.%Y")
        if self.date_format == "long":
            return d.strftime("%d %b %Y")
        return d.isoformat()

    def truth(self) -> dict[str, Any]:
        return {
            "invoice_number": None if self.omit_invoice_number else self.invoice_number,
            "invoice_date": (
                None
                if (self.omit_invoice_date or self.invoice_date is None)
                else self.invoice_date.isoformat()
            ),
            "supplier_name": None if self.omit_supplier_name else self.supplier_name,
            "customer_name": self.customer_name,
            "subtotal": str(self.subtotal),
            "tax": str(self.tax),
            "total": str(self.total),
            "currency": self.currency,
            "line_items": [
                {
                    "description": it.description,
                    "quantity": str(it.quantity),
                    "unit_price": str(it.unit_price),
                    "amount": str(it.amount),
                }
                for it in self.items
            ],
        }


def _safe_ascii(text: str) -> str:
    """Normalize uncommon Unicode punctuation for built-in ReportLab Type1 Helvetica fonts."""
    cleaned = " ".join(text.splitlines()).strip()
    return (
        cleaned.encode("latin-1", errors="ignore").decode("latin-1") or "Standard Commercial Item"
    )


def _make_invoice(
    rng: random.Random,
    fake: Faker,
    seq: int,
    *,
    n_items: int | None = None,
    layout: str | None = None,
    currency: str | None = None,
    number_format: str | None = None,
    date_format: str | None = None,
) -> InvoiceSpec:
    item_count = n_items if n_items is not None else rng.randint(2, 5)
    items: list[LineSpec] = []
    for _ in range(item_count):
        desc = _safe_ascii(f"{fake.bs().title()} ({fake.bothify('SKU-###')})")[:46]
        qty = rng.randint(1, 12)
        price = money(Decimal(rng.randint(800, 32000)) / Decimal("100"))
        items.append(LineSpec(description=desc, quantity=qty, unit_price=price))

    # Avoid tax rates 0.07/0.10 triggering TAX_RATE_SUSPICIOUS? Default tax_rate_max=0.35, min=0.
    return InvoiceSpec(
        invoice_number=f"INV-2026-{seq:04d}",
        invoice_date=date(2026, 1, 10) + timedelta(days=rng.randint(0, 290)),
        supplier_name=_safe_ascii(fake.company()),
        supplier_address=_safe_ascii(fake.address()),
        customer_name=_safe_ascii(fake.company()),
        customer_address=_safe_ascii(fake.address()),
        currency=currency or rng.choice(CURRENCIES),
        items=items,
        tax_rate=rng.choice(TAX_RATES),
        number_format=number_format or rng.choice(NUMBER_FORMATS),
        date_format=date_format or rng.choice(DATE_FORMATS),
        layout=layout or rng.choice(LAYOUTS),
    )


def _draw_invoice_pages(canvas: Canvas, inv: InvoiceSpec, *, compact: bool = False) -> None:
    """Render one InvoiceSpec onto one or more ReportLab A4 pages according to ``inv.layout``."""
    page_w, page_h = A4
    margin = 44.0
    accent_map = {
        "classic_table": colors.HexColor("#1e3a8a"),
        "modern_accent": colors.HexColor("#0f766e"),
        "minimal_split": colors.HexColor("#334155"),
        "european_grid": colors.HexColor("#4338ca"),
    }
    accent = accent_map.get(inv.layout, colors.HexColor("#1e3a8a"))

    def draw_header(page_num: int) -> float:
        if inv.layout == "modern_accent":
            canvas.setFillColor(accent)
            canvas.rect(0, 0, 14, page_h, stroke=0, fill=1)
        elif inv.layout in {"classic_table", "european_grid"}:
            canvas.setFillColor(accent)
            canvas.rect(0, page_h - 68, page_w, 68, stroke=0, fill=1)
            canvas.setFillColor(colors.white)
            canvas.setFont("Helvetica-Bold", 18)
            title = "COMMERCIAL INVOICE" if inv.layout == "classic_table" else "INVOICE / RECHNUNG"
            canvas.drawString(margin, page_h - 42, title)
            canvas.setFont("Helvetica", 10)
            canvas.drawRightString(page_w - margin, page_h - 42, f"Page {page_num}")

        if inv.layout in {"modern_accent", "minimal_split"}:
            canvas.setFillColor(colors.HexColor("#0f172a"))
            canvas.setFont("Helvetica-Bold", 18)
            canvas.drawString(margin, page_h - 48, "INVOICE")
            canvas.setFont("Helvetica", 9)
            canvas.setFillColor(colors.HexColor("#475569"))
            canvas.drawRightString(page_w - margin, page_h - 48, f"Page {page_num}")

        y = page_h - 94
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica-Bold", 10)
        if not inv.omit_supplier_name:
            canvas.drawString(margin, y, f"Supplier: {inv.supplier_name}")
        canvas.setFont("Helvetica", 9)
        canvas.drawString(margin, y - 14, inv.supplier_address[:72])

        right_x = page_w - 230
        if not inv.omit_invoice_number:
            canvas.setFont("Helvetica-Bold", 10)
            canvas.drawString(right_x, y, f"Invoice Number: {inv.invoice_number}")
        if not inv.omit_invoice_date and inv.invoice_date is not None:
            canvas.setFont("Helvetica", 9)
            canvas.drawString(right_x, y - 14, f"Invoice Date: {inv.format_date(inv.invoice_date)}")
        canvas.setFont("Helvetica", 9)
        canvas.drawString(right_x, y - 28, f"Currency: {inv.currency}")

        y -= 48
        if inv.customer_name:
            canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(margin, y, f"Bill To: {inv.customer_name}")
            if inv.customer_address:
                canvas.setFont("Helvetica", 8.5)
                canvas.drawString(margin, y - 12, inv.customer_address[:72])
            y -= 28
        else:
            y -= 8

        # Table header
        canvas.setFillColor(colors.HexColor("#f1f5f9"))
        canvas.rect(margin, y - 4, page_w - 2 * margin, 18, stroke=0, fill=1)
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawString(margin + 4, y + 1, "Description")
        canvas.drawRightString(margin + 305, y + 1, "Qty")
        canvas.drawRightString(margin + 405, y + 1, "Unit Price")
        canvas.drawRightString(page_w - margin - 4, y + 1, "Amount")
        return y - 22

    y = draw_header(1)
    page_idx = 1
    row_h = 16.0 if compact else 20.0

    for idx, item in enumerate(inv.items):
        if y < 145:
            canvas.showPage()
            page_idx += 1
            y = draw_header(page_idx)
        if inv.layout in {"modern_accent", "european_grid"} and idx % 2 == 1:
            canvas.setFillColor(colors.HexColor("#f8fafc"))
            canvas.rect(margin, y - 4, page_w - 2 * margin, row_h - 2, stroke=0, fill=1)
        canvas.setFillColor(colors.black)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(margin + 4, y + 1, item.description[:52])
        canvas.drawRightString(margin + 305, y + 1, str(item.quantity))
        canvas.drawRightString(margin + 405, y + 1, inv.format_num(item.unit_price))
        canvas.drawRightString(page_w - margin - 4, y + 1, inv.format_num(item.amount))
        if inv.layout in {"classic_table", "minimal_split"}:
            canvas.setStrokeColor(colors.HexColor("#e2e8f0"))
            canvas.line(margin, y - 4, page_w - margin, y - 4)
        y -= row_h

    # Totals block
    if y < 115:
        canvas.showPage()
        page_idx += 1
        y = draw_header(page_idx)

    y -= 10
    canvas.setStrokeColor(accent)
    canvas.line(margin + 250, y + 8, page_w - margin, y + 8)
    pct = (inv.tax_rate * 100).quantize(Decimal("1"))

    canvas.setFont("Helvetica", 9.5)
    canvas.drawString(margin + 260, y - 6, "Subtotal:")
    canvas.drawRightString(
        page_w - margin - 4, y - 6, f"{inv.format_num(inv.subtotal)} {inv.currency}"
    )

    canvas.drawString(margin + 260, y - 22, f"Tax ({pct}%):")
    canvas.drawRightString(page_w - margin - 4, y - 22, f"{inv.format_num(inv.tax)} {inv.currency}")

    canvas.setFillColor(accent)
    canvas.rect(margin + 252, y - 46, page_w - margin - (margin + 252), 20, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 10.5)
    canvas.drawString(margin + 260, y - 40, "Total Due:")
    canvas.drawRightString(
        page_w - margin - 6, y - 40, f"{inv.format_num(inv.total)} {inv.currency}"
    )

    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.setFont("Helvetica", 8)
    footer = inv.footer_note or "Payment terms: 30 days net. Synthetic test document."
    canvas.drawString(margin, 36, footer)


def _render_reportlab_pdf_bytes(
    invoices: list[InvoiceSpec], *, compact: bool = False
) -> tuple[bytes, str, int]:
    """Render 1+ invoices via ReportLab and return ``(pdf_bytes, source_text, pages)``."""
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=A4)
    for idx, inv in enumerate(invoices):
        if idx > 0:
            canvas.showPage()
        _draw_invoice_pages(canvas, inv, compact=compact)
    canvas.save()
    pdf_bytes = buf.getvalue()

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        text = "\n".join(p.get_text("text") for p in doc)
        pages = doc.page_count
    finally:
        doc.close()
    return pdf_bytes, " ".join(text.split()), pages


def _degrade_image(
    bgr: np.ndarray[Any, Any],
    rng: random.Random,
    *,
    angle_deg: float,
    downscale: float,
    blur_k: int,
    noise_sigma: float,
) -> np.ndarray[Any, Any]:
    h, w = bgr.shape[:2]
    if downscale < 0.99:
        bgr = cv2.resize(
            bgr,
            (max(320, int(w * downscale)), max(320, int(h * downscale))),
            interpolation=cv2.INTER_AREA,
        )
        h, w = bgr.shape[:2]
    if blur_k >= 3:
        bgr = cv2.GaussianBlur(bgr, (blur_k, blur_k), 0.7)
    if abs(angle_deg) > 0.05:
        mat = cv2.getRotationMatrix2D((w / 2, h / 2), angle_deg, 1.0)
        bgr = cv2.warpAffine(
            bgr,
            mat,
            (w, h),
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )
    if noise_sigma > 0:
        np_rng = np.random.default_rng(rng.randint(1, 1_000_000))
        noise = np_rng.normal(0, noise_sigma, bgr.shape).astype(np.int16)
        bgr = np.clip(bgr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    return bgr


def _rasterize_pdf_to_images(pdf_bytes: bytes, *, dpi: int = 180) -> list[np.ndarray[Any, Any]]:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    frames: list[np.ndarray[Any, Any]] = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
            frames.append(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))
    finally:
        doc.close()
    return frames


def _build_scanned_pdf(pdf_bytes: bytes, rng: random.Random) -> bytes:
    frames = _rasterize_pdf_to_images(pdf_bytes, dpi=175)
    out = pymupdf.open()
    try:
        for frame in frames:
            degraded = _degrade_image(
                frame,
                rng,
                angle_deg=rng.uniform(-1.3, 1.3),
                downscale=1.0,
                blur_k=3 if rng.random() < 0.4 else 0,
                noise_sigma=4.0,
            )
            ok, enc = cv2.imencode(".jpg", degraded, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            if not ok:
                raise RuntimeError("JPEG encoding failed")
            page = out.new_page(width=595, height=842)
            page.insert_image(page.rect, stream=bytes(enc))
        return out.tobytes()
    finally:
        out.close()


def _build_xlsx(inv: InvoiceSpec, *, multi_sheet_style: int) -> bytes:
    wb = Workbook()
    ws_sum = wb.active
    assert ws_sum is not None
    ws_sum.title = "Summary"
    ws_sum.append(["Field", "Value"])
    ws_sum.append(["Invoice Number", inv.invoice_number])
    ws_sum.append(["Invoice Date", inv.invoice_date.isoformat() if inv.invoice_date else ""])
    ws_sum.append(["Supplier Name", inv.supplier_name])
    ws_sum.append(["Customer Name", inv.customer_name or ""])
    ws_sum.append(["Currency", inv.currency])
    ws_sum.append(["Subtotal", f"{inv.subtotal:.2f}"])
    ws_sum.append(["Tax", f"{inv.tax:.2f}"])
    ws_sum.append(["Total", f"{inv.total:.2f}"])
    if multi_sheet_style % 2 == 0:
        ws_sum.merge_cells("A10:B10")
        ws_sum["A10"] = "Synthetic multi-sheet evaluation workbook"

    ws_items = wb.create_sheet("LineItems")
    ws_items.append([])  # empty spacer row to test header detection
    ws_items.append(["Description", "Quantity", "Unit Price", "Amount"])
    for it in inv.items:
        ws_items.append([it.description, it.quantity, f"{it.unit_price:.2f}", f"{it.amount:.2f}"])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_csv(inv: InvoiceSpec, *, delimiter: str, encoding: str) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter)
    writer.writerow(["field", "value", "qty", "unit_price", "amount"])
    writer.writerow(["invoice_number", inv.invoice_number, "", "", ""])
    writer.writerow(
        ["invoice_date", inv.invoice_date.isoformat() if inv.invoice_date else "", "", "", ""]
    )
    writer.writerow(["supplier", inv.supplier_name, "", "", ""])
    writer.writerow(["customer", inv.customer_name or "", "", "", ""])
    writer.writerow(["currency", inv.currency, "", "", ""])
    for it in inv.items:
        writer.writerow(
            [
                "line_item",
                it.description,
                str(it.quantity),
                f"{it.unit_price:.2f}",
                f"{it.amount:.2f}",
            ]
        )
    writer.writerow(["subtotal", f"{inv.subtotal:.2f}", "", "", ""])
    writer.writerow(["tax", f"{inv.tax:.2f}", "", "", ""])
    writer.writerow(["total", f"{inv.total:.2f}", "", "", ""])
    return buf.getvalue().encode(encoding, errors="replace")


def _build_stress_pdf(path: Path, inv: InvoiceSpec, total_pages: int) -> tuple[str, int]:
    """Generate a ~1,000-page PDF using ReportLab (invoice on page 1 + appendix pages)."""
    canvas = Canvas(str(path), pagesize=A4)
    _draw_invoice_pages(canvas, inv, compact=True)
    for page_num in range(2, total_pages + 1):
        canvas.showPage()
        canvas.setFont("Helvetica", 10)
        canvas.drawString(
            50, 780, f"Appendix Page {page_num} of {total_pages} - Invoice {inv.invoice_number}"
        )
        canvas.setFont("Helvetica", 8.5)
        canvas.drawString(
            50,
            760,
            "Standard synthetic terms, audit boilerplate, and archival ledger continuation.",
        )
    canvas.save()
    doc = pymupdf.open(str(path))
    try:
        p1_text = " ".join(doc[0].get_text("text").split())
        count = doc.page_count
    finally:
        doc.close()
    return p1_text, count


def generate_dataset(
    out_dir: Path,
    *,
    seed: int = 2026,
    stress_pages: int = 1000,
    quick: bool = False,
) -> dict[str, Any]:
    """Generate ~150 synthetic documents + stress PDF and ground_truth.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    fake = Faker()
    Faker.seed(seed)

    counts = (
        {
            "digital_pdf": 2,
            "multipage_pdf": 1,
            "multi_invoice_pdf": 1,
            "scanned_pdf": 1,
            "noisy_jpg": 1,
            "noisy_png": 1,
            "tiff": 1,
            "xlsx": 1,
            "csv": 1,
            "missing_fields": 1,
            "math_error": 1,
            "duplicates": 1,  # creates 1 pair = 2 files
            "corrupted_bundle": 2,
        }
        if quick
        else {
            "digital_pdf": 36,
            "multipage_pdf": 10,
            "multi_invoice_pdf": 8,
            "scanned_pdf": 20,
            "noisy_jpg": 12,
            "noisy_png": 10,
            "tiff": 8,
            "xlsx": 12,
            "csv": 10,
            "missing_fields": 6,
            "math_error": 6,
            "duplicates": 3,  # 3 pairs = 6 files
            "corrupted_bundle": 6,
        }
    )

    entries: list[dict[str, Any]] = []
    seq = 1000

    def record(
        filename: str,
        raw_bytes: bytes,
        *,
        category: str,
        variant: str,
        invoices: list[InvoiceSpec],
        expected_upload_status: int = 202,
        expected_statuses: list[str] | None = None,
        expected_error_codes: list[str] | None = None,
        expected_validation_rules: list[str] | None = None,
        is_bad_case: bool = False,
        bad_case_type: str | None = None,
        wait_before_next: bool = False,
        expected_pages: int | None = None,
        source_text: str | None = None,
        ocr: bool = False,
    ) -> None:
        (out_dir / filename).write_bytes(raw_bytes)
        primary = invoices[0] if invoices else None
        entries.append(
            {
                "file": filename,
                "category": category,
                "variant": variant,
                "layout": primary.layout if primary else None,
                "currency": primary.currency if primary else None,
                "number_format": primary.number_format if primary else None,
                "date_format": primary.date_format if primary else None,
                "expected_upload_status": expected_upload_status,
                "expected_statuses": expected_statuses or ["completed"],
                "expected_error_codes": expected_error_codes or [],
                "expected_validation_rules": expected_validation_rules or [],
                "is_bad_case": is_bad_case,
                "bad_case_type": bad_case_type,
                "wait_before_next": wait_before_next,
                "expected_pages": expected_pages,
                "ocr": ocr,
                "source_text": source_text,
                "invoices": [inv.truth() for inv in invoices],
            }
        )

    # 1. Clean digital PDFs (varied layouts, currencies, number & date formats)
    for idx in range(counts["digital_pdf"]):
        seq += 1
        inv = _make_invoice(
            rng,
            fake,
            seq,
            layout=LAYOUTS[idx % len(LAYOUTS)],
            currency=CURRENCIES[idx % len(CURRENCIES)],
            number_format=NUMBER_FORMATS[idx % len(NUMBER_FORMATS)],
            date_format=DATE_FORMATS[idx % len(DATE_FORMATS)],
        )
        pdf_bytes, src_text, pages = _render_reportlab_pdf_bytes([inv])
        record(
            f"digital_{idx + 1:03d}.pdf",
            pdf_bytes,
            category="digital_pdf",
            variant=inv.layout,
            invoices=[inv],
            expected_pages=pages,
            source_text=src_text,
        )

    # 2. Multi-page digital PDFs (2-3 pages via 14-24 line items)
    for idx in range(counts["multipage_pdf"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, n_items=rng.randint(18, 26))
        pdf_bytes, src_text, pages = _render_reportlab_pdf_bytes([inv], compact=True)
        record(
            f"multipage_{idx + 1:02d}.pdf",
            pdf_bytes,
            category="multipage_pdf",
            variant=f"{pages}_pages",
            invoices=[inv],
            expected_pages=pages,
            source_text=src_text,
        )

    # 3. Multi-invoice PDFs (2-3 distinct invoices separated by page breaks in one PDF)
    for idx in range(counts["multi_invoice_pdf"]):
        n_invs = 2 if idx % 2 == 0 else 3
        bundle: list[InvoiceSpec] = []
        for _ in range(n_invs):
            seq += 1
            bundle.append(_make_invoice(rng, fake, seq, n_items=rng.randint(2, 4)))
        pdf_bytes, src_text, pages = _render_reportlab_pdf_bytes(bundle)
        record(
            f"multi_invoice_{idx + 1:02d}.pdf",
            pdf_bytes,
            category="multi_invoice_pdf",
            variant=f"{n_invs}_invoices",
            invoices=bundle,
            expected_pages=pages,
            source_text=src_text,
        )

    # 4. Scanned PDFs (ReportLab -> rasterized + slight skew & noise)
    for idx in range(counts["scanned_pdf"]):
        seq += 1
        inv = _make_invoice(
            rng,
            fake,
            seq,
            number_format="us_comma",
            date_format="iso" if idx % 2 == 0 else "eu",
        )
        raw_pdf, src_text, pages = _render_reportlab_pdf_bytes([inv])
        scanned = _build_scanned_pdf(raw_pdf, rng)
        record(
            f"scanned_{idx + 1:02d}.pdf",
            scanned,
            category="scanned_pdf",
            variant="ocr_scanned_pdf",
            invoices=[inv],
            expected_statuses=["completed", "needs_review"],
            expected_pages=pages,
            source_text=src_text,
            ocr=True,
        )

    # 5. Noisy / rotated / low-res JPG invoices
    for idx in range(counts["noisy_jpg"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, n_items=rng.randint(2, 4), number_format="us_comma")
        raw_pdf, src_text, _ = _render_reportlab_pdf_bytes([inv])
        frame = _rasterize_pdf_to_images(raw_pdf, dpi=165)[0]
        degraded = _degrade_image(
            frame,
            rng,
            angle_deg=rng.choice([-2.2, -1.5, 1.5, 2.3]),
            downscale=0.82 if idx % 3 == 0 else 0.95,
            blur_k=3 if idx % 2 == 0 else 0,
            noise_sigma=6.0,
        )
        ok, enc = cv2.imencode(
            ".jpg", degraded, [int(cv2.IMWRITE_JPEG_QUALITY), rng.randint(70, 84)]
        )
        if not ok:
            raise RuntimeError("JPG encode failed")
        record(
            f"noisy_jpg_{idx + 1:02d}.jpg",
            bytes(enc),
            category="noisy_jpg",
            variant="rotated_blurry_jpg",
            invoices=[inv],
            expected_statuses=["completed", "needs_review"],
            expected_pages=1,
            source_text=src_text,
            ocr=True,
        )

    # 6. Noisy / rotated / low-res PNG invoices
    for idx in range(counts["noisy_png"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, n_items=rng.randint(2, 4), number_format="us_comma")
        raw_pdf, src_text, _ = _render_reportlab_pdf_bytes([inv])
        frame = _rasterize_pdf_to_images(raw_pdf, dpi=175)[0]
        degraded = _degrade_image(
            frame,
            rng,
            angle_deg=rng.choice([-1.8, 1.2, -0.9, 2.0]),
            downscale=0.88 if idx % 2 == 0 else 1.0,
            blur_k=0,
            noise_sigma=7.0,
        )
        ok, enc = cv2.imencode(".png", degraded)
        if not ok:
            raise RuntimeError("PNG encode failed")
        record(
            f"noisy_png_{idx + 1:02d}.png",
            bytes(enc),
            category="noisy_png",
            variant="noisy_rotated_png",
            invoices=[inv],
            expected_statuses=["completed", "needs_review"],
            expected_pages=1,
            source_text=src_text,
            ocr=True,
        )

    # 7. TIFF invoices (single & multi-frame TIFFs)
    for idx in range(counts["tiff"]):
        seq += 1
        multi = idx % 2 == 1
        inv = _make_invoice(
            rng,
            fake,
            seq,
            n_items=22 if multi else 3,
            number_format="us_comma",
        )
        raw_pdf, src_text, pages = _render_reportlab_pdf_bytes([inv], compact=True)
        frames = _rasterize_pdf_to_images(raw_pdf, dpi=175)
        pil_frames = [Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)) for f in frames]
        buf = io.BytesIO()
        pil_frames[0].save(
            buf,
            format="TIFF",
            compression="tiff_deflate",
            save_all=True,
            append_images=pil_frames[1:],
        )
        record(
            f"tiff_{idx + 1:02d}.tiff",
            buf.getvalue(),
            category="tiff",
            variant=f"{len(pil_frames)}_frame_tiff",
            invoices=[inv],
            expected_statuses=["completed", "needs_review"],
            expected_pages=len(pil_frames),
            source_text=src_text,
            ocr=True,
        )

    # 8. Multi-sheet XLSX invoices
    for idx in range(counts["xlsx"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, number_format="plain", date_format="iso")
        xlsx_bytes = _build_xlsx(inv, multi_sheet_style=idx)
        record(
            f"spreadsheet_{idx + 1:02d}.xlsx",
            xlsx_bytes,
            category="xlsx",
            variant="multisheet_xlsx",
            invoices=[inv],
            expected_pages=2,
        )

    # 9. CSV invoices (, and ; delimiters)
    for idx in range(counts["csv"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, number_format="plain", date_format="iso")
        delim = ";" if idx % 2 == 0 else ","
        enc = "cp1252" if idx % 3 == 0 else "utf-8"
        csv_raw = _build_csv(inv, delimiter=delim, encoding=enc)
        record(
            f"spreadsheet_csv_{idx + 1:02d}.csv",
            csv_raw,
            category="csv",
            variant=f"delim_{'semicolon' if delim == ';' else 'comma'}_{enc}",
            invoices=[inv],
            expected_pages=1,
        )

    # 10. Bad case: missing required fields (invoice_date or invoice_number omitted)
    for idx in range(counts["missing_fields"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, n_items=2, number_format="us_comma", date_format="iso")
        if idx % 2 == 0:
            inv.omit_invoice_date = True
            inv.invoice_date = None
            bad_kind = "missing_invoice_date"
        else:
            inv.omit_invoice_number = True
            bad_kind = "missing_invoice_number"
        pdf_bytes, src_text, pages = _render_reportlab_pdf_bytes([inv])
        record(
            f"bad_missing_{idx + 1:02d}.pdf",
            pdf_bytes,
            category="missing_fields",
            variant=bad_kind,
            invoices=[inv],
            expected_statuses=["needs_review"],
            expected_validation_rules=["MISSING_REQUIRED_FIELD"],
            is_bad_case=True,
            bad_case_type="missing_fields",
            expected_pages=pages,
            source_text=src_text,
        )

    # 11. Bad case: injected math errors (TOTAL_MISMATCH or LINE_ITEM_MATH)
    for idx in range(counts["math_error"]):
        seq += 1
        inv = _make_invoice(rng, fake, seq, n_items=2, number_format="us_comma", date_format="iso")
        if idx % 2 == 0:
            inv.total_override = inv.subtotal + inv.tax + Decimal("25.00")
            rule = "TOTAL_MISMATCH"
        else:
            inv.items[0].amount_override = inv.items[0].amount + Decimal("15.00")
            rule = "LINE_ITEM_MATH"
        pdf_bytes, src_text, pages = _render_reportlab_pdf_bytes([inv])
        record(
            f"bad_math_{idx + 1:02d}.pdf",
            pdf_bytes,
            category="math_error",
            variant=rule.lower(),
            invoices=[inv],
            expected_statuses=["needs_review"],
            expected_validation_rules=[rule],
            is_bad_case=True,
            bad_case_type="math_error",
            expected_pages=pages,
            source_text=src_text,
        )

    # 12. Bad case: duplicate invoice pairs
    for idx in range(counts["duplicates"]):
        seq += 1
        base_inv = _make_invoice(
            rng, fake, seq, n_items=2, number_format="us_comma", date_format="iso"
        )
        base_inv.footer_note = f"Original archival copy #{idx + 1}"
        pdf_orig, src_orig, pages_orig = _render_reportlab_pdf_bytes([base_inv])
        record(
            f"bad_dup_{idx + 1:02d}a_orig.pdf",
            pdf_orig,
            category="duplicate_baseline",
            variant="original",
            invoices=[base_inv],
            expected_statuses=["completed"],
            wait_before_next=True,
            expected_pages=pages_orig,
            source_text=src_orig,
        )

        dup_inv = InvoiceSpec(
            **{
                **base_inv.__dict__,
                "footer_note": f"DUPLICATE REPRINT #{idx + 1} - do not pay twice",
            }
        )
        pdf_dup, src_dup, pages_dup = _render_reportlab_pdf_bytes([dup_inv])
        record(
            f"bad_dup_{idx + 1:02d}b_copy.pdf",
            pdf_dup,
            category="duplicate_copy",
            variant="duplicate",
            invoices=[dup_inv],
            expected_statuses=["needs_review"],
            expected_validation_rules=["DUPLICATE_INVOICE"],
            is_bad_case=True,
            bad_case_type="duplicate",
            expected_pages=pages_dup,
            source_text=src_dup,
        )

    # 13. Bad case: corrupted, encrypted, empty, and spoofed files
    corrupted_specs: list[tuple[str, bytes, int, list[str], str]] = [
        (
            "bad_corrupt_01.pdf",
            b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + bytes((i * 53 + 7) % 256 for i in range(400)),
            202,
            ["corrupted_file", "empty_document"],
            "corrupted_pdf",
        ),
        (
            "bad_corrupt_02.pdf",
            b"%PDF-1.4\n%%EOF\n" + b"\x00\xff\x11\xfe" * 80,
            202,
            ["corrupted_file", "empty_document"],
            "corrupted_pdf",
        ),
        (
            "bad_empty_03.pdf",
            b"",
            400,
            ["empty_file"],
            "empty_file",
        ),
        (
            "bad_spoofed_04.pdf",
            b"MZ\x90\x00This is not a valid PDF executable",
            415,
            ["unsupported_file_type"],
            "unsupported_file_type",
        ),
    ]
    # Add encrypted PDFs
    enc_doc1 = pymupdf.open()
    enc_doc1.new_page().insert_text((50, 60), "Encrypted synthetic invoice 1")
    enc1_bytes = enc_doc1.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret1", owner_pw="owner1"
    )
    enc_doc1.close()

    enc_doc2 = pymupdf.open()
    enc_doc2.new_page().insert_text((50, 60), "Encrypted synthetic invoice 2")
    enc2_bytes = enc_doc2.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret2", owner_pw="owner2"
    )
    enc_doc2.close()

    corrupted_specs.insert(
        2,
        (
            "bad_encrypted_01.pdf",
            enc1_bytes,
            202,
            ["password_protected_pdf"],
            "password_protected_pdf",
        ),
    )
    corrupted_specs.insert(
        3,
        (
            "bad_encrypted_02.pdf",
            enc2_bytes,
            202,
            ["password_protected_pdf"],
            "password_protected_pdf",
        ),
    )

    for fname, blob, up_status, err_codes, bad_type in corrupted_specs[
        : counts["corrupted_bundle"]
    ]:
        record(
            fname,
            blob,
            category="corrupted_file",
            variant=bad_type,
            invoices=[],
            expected_upload_status=up_status,
            expected_statuses=["failed"],
            expected_error_codes=err_codes,
            is_bad_case=True,
            bad_case_type=bad_type,
        )

    # 14. ~1,000-page stress PDF
    seq += 1
    stress_inv = _make_invoice(
        rng, fake, seq, n_items=3, number_format="us_comma", date_format="iso"
    )
    stress_path = out_dir / "stress_1000_pages.pdf"
    stress_src_text, actual_stress_pages = _build_stress_pdf(stress_path, stress_inv, stress_pages)
    entries.append(
        {
            "file": stress_path.name,
            "category": "stress_pdf",
            "variant": f"{actual_stress_pages}_pages",
            "layout": stress_inv.layout,
            "currency": stress_inv.currency,
            "number_format": stress_inv.number_format,
            "date_format": stress_inv.date_format,
            "expected_upload_status": 202,
            "expected_statuses": ["completed"],
            "expected_error_codes": [],
            "expected_validation_rules": [],
            "is_bad_case": False,
            "bad_case_type": None,
            "wait_before_next": False,
            "expected_pages": actual_stress_pages,
            "ocr": False,
            "source_text": stress_src_text,
            "invoices": [stress_inv.truth()],
        }
    )

    manifest = {
        "seed": seed,
        "core_documents": len(entries) - 1,
        "total_documents": len(entries),
        "stress_pages": actual_stress_pages,
        "documents": entries,
    }
    (out_dir / "ground_truth.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "dataset")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--stress-pages", type=int, default=1000)
    parser.add_argument(
        "--quick", action="store_true", help="generate minimal subset for unit tests"
    )
    args = parser.parse_args()

    manifest = generate_dataset(
        args.out,
        seed=args.seed,
        stress_pages=args.stress_pages,
        quick=args.quick,
    )
    print(
        f"Generated {manifest['core_documents']} core docs + "
        f"{manifest['stress_pages']}-page stress PDF in {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
