# Document Processing Pipelines & Thresholds

All thresholds, batch sizes, DPI, OCR toggles, and safety limits below are loaded dynamically from typed `Settings` in [`backend/app/core/config.py`](../backend/app/core/config.py) and documented in [`.env.example`](../.env.example).

---

## 1. Magic-Byte File Router (`app/pipelines/file_router.py`)

Files are classified exclusively by **content inspection (magic bytes + ZIP/OLE2 structure + UTF-8/CP1252/Latin-1 printable ratio)** — never by trusting the filename extension.

| Format | Detection Method | Rejected Spoof Examples |
| --- | --- | --- |
| **PDF** | `%PDF-` magic header | Plain text renamed `.pdf` -> `HTTP 415 unsupported_file_type` |
| **PNG / JPEG / TIFF** | Magic signatures (`\x89PNG`, `\xff\xd8\xff`, `II*\x00` / `MM\x00*`) | Windows `MZ` executable renamed `.jpg` -> `HTTP 415 unsupported_file_type` |
| **XLSX** | ZIP header (`PK\x03\x04`) containing `xl/workbook.xml` + zip-bomb check | Oversized uncompressed XML (`SPREADSHEET_MAX_UNCOMPRESSED_MB=100`, `SPREADSHEET_MAX_COMPRESSION_RATIO=100.0`) |
| **XLS** | Legacy OLE2 compound document header (`\xd0\xcf\x11\xe0`) | Corrupted OLE2 -> `corrupted_file` |
| **CSV** | Printable character ratio `>= CSV_MIN_PRINTABLE_RATIO` (`0.95`) + delimiter sniff | Binary blobs renamed `.csv` -> `HTTP 415` |

---

## 2. PDF Pipeline (`app/pipelines/pdf_pipeline.py`)

- **Streaming Batch Processing:** Pages are processed in chunks of `PDF_PAGE_BATCH_SIZE=20` via `iter_pdf_page_batches()`, never materializing all pages in memory at once.
- **Per-Page Digital vs. OCR Decision:** Each page is extracted via PyMuPDF (`fitz`). If a page's digital text has fewer than `PDF_MIN_DIGITAL_TEXT_CHARS` (`40`) non-whitespace characters (or looks garbled), it automatically falls back to rasterization at `OCR_DPI=300` -> OpenCV preprocessing -> Tesseract OCR.
- **Explicit Failure Handling:**
  - Encrypted PDF -> `password_protected_pdf` (`status=failed`).
  - Corrupt / truncated PDF -> `corrupted_file` (`status=failed`).
  - Page limit guard -> `PDF_MAX_PAGES=2000`.

---

## 3. Image & OCR Pipeline (`app/pipelines/image_pipeline.py`)

- **Formats:** PNG, JPEG, and multi-frame TIFF (`iter_image_page_batches()` iterates every frame).
- **Decompression Bomb Guard:** Rejects images exceeding `IMAGE_MAX_PIXELS=100_000_000`.
- **OpenCV Preprocessing Pipeline** (each step toggleable via `.env`):
  1. Grayscale conversion
  2. Bicubic upscale when below minimum width
  3. Denoising (`fastNlMeansDenoising`)
  4. Skew angle detection & deskew rotation
  5. Gaussian adaptive thresholding
- **Confidence Flagging:** Per-word Tesseract confidence is averaged per page; pages below `OCR_MIN_CONFIDENCE_WARNING=0.65` trigger `LOW_OCR_CONFIDENCE` and route the document to `needs_review`.

---

## 4. Spreadsheet Pipeline (`app/pipelines/spreadsheet_pipeline.py`)

- **Formats:** Multi-sheet `.xlsx` (`openpyxl`), legacy BIFF8 `.xls` (`xlrd`), and `.csv` (`csv` with encoding list `utf-8-sig,utf-8,cp1252,latin-1` and delimiter sniffing `,;|\t` across `SPREADSHEET_CSV_SNIFF_LINES=20`).
- **Normalization:** Scans `SPREADSHEET_HEADER_SCAN_ROWS=10` to locate the real header row, expands merged cells, enforces `SPREADSHEET_MAX_SHEETS=50` and `SPREADSHEET_MAX_ROWS_PER_SHEET=50000`, and renders structured pipe-delimited tables.
- **Heuristics-First Extraction:** Clean invoice spreadsheets are extracted deterministically (`EXTRACTION_SPREADSHEET_HEURISTICS_ENABLED=true`, `min_confidence=0.80`) with automatic fallback to `GeminiProvider`.

---

## 5. Measured Real Run Across Every Supported Format

Executed locally against `samples/` using `app.pipelines.*` directly:

| File Type | Sample File | Detected MIME | Pages | Method | OCR Conf | Duration | Extracted Text Snippet |
| --- | --- | --- | ---: | --- | ---: | ---: | --- |
| Digital PDF | `01_clean_digital_invoice.pdf` | `application/pdf` | 1 | `digital` | — | `21.0 ms` | `INVOICE Invoice Number: INV-2026-1001 Invoice Date: 2026-10-01 From: Northw...` |
| Scanned PDF | `02_scanned_invoice.pdf` | `application/pdf` | 1 | `ocr` | `0.9469` | `1,646.2 ms` | `INVOICE Invoice Number: INV-2026-1002 Invoice Date: 2026-10-02 From: Bluefi...` |
| Blurry JPG | `03_blurry_invoice.jpg` | `image/jpeg` | 1 | `ocr` | `0.8775` | `483.6 ms` | `INVOICE Invoice Number. INV-2026-1003 Invoice Date: 2026-10-03 From: Copper...` |
| Clean PNG | `04_clean_invoice.png` | `image/png` | 1 | `ocr` | `0.9439` | `707.5 ms` | `INVOICE Invoice Number: INV-2026-1004 Invoice Date: 2026-10-04 From: Larksp...` |
| Multi-frame TIFF | `05_multipage_invoice.tiff` | `image/tiff` | 2 | `ocr` | `0.9308` | `5,586.0 ms` | `INVOICE (Page 1 of 2) Invoice Number: INV-2026-1005 Invoice Date: 2026-10-0...` |
| Multi-sheet XLSX | `06_multisheet_invoice.xlsx` | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` | 2 | `spreadsheet` | — | `6.2 ms` | `Sheet: Summary Field \| Value \| Notes Invoice Number \| INV-2026-1006...` |
| Legacy XLS | `07_legacy_invoice.xls` | `application/vnd.ms-excel` | 1 | `spreadsheet` | — | `8.6 ms` | `Sheet: Invoice field \| value \| qty \| unit_price \| amount invoice_number...` |
| Semicolon CSV | `08_semicolon_invoice.csv` | `text/csv` | 1 | `spreadsheet` | — | `2.5 ms` | `Sheet: csv field \| value \| qty \| unit_price \| amount invoice_number...` |

### Failure Handling (Verified Live on Deployed API)
- **Corrupted PDF (`09_corrupted.pdf`):** `status=failed`, `corrupted_file: PDF could not be opened (FileDataError)`.
- **Password-protected PDF (`10_password_protected.pdf`):** `status=failed`, `password_protected_pdf: PDF requires a password`.
- **Empty file (`empty.pdf`):** rejected at upload with `HTTP 400 empty_file`.
- **Renamed text-as-PDF / EXE-as-JPG:** rejected at upload with `HTTP 415 unsupported_file_type`.
- **Oversized upload (>4.5 MB on Vercel / >`MAX_UPLOAD_SIZE_MB`):** rejected with `HTTP 413`.

### 1,000-Page PDF Bounded-Memory Stress Run
- **Local streaming extraction (`samples/synthetic/large_1000_pages.pdf`, 449,020 bytes):** `pages=1000`, `chars=146,242`, **`elapsed=0.47s`**, **`peak_python_heap=0.04 MiB`** (`PDF_PAGE_BATCH_SIZE=20`).
- **Full end-to-end live Vercel run (ingest + 1,000-page extract + embed + LLM + validate):** completed with `status="completed"`, `page_count=1000`, `error_message=null` in **`157.49s`**.
