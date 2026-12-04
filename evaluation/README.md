# Evaluation Harness

Comprehensive, reproducible evaluation harness over a **150-document synthetic invoice dataset + 1,000-page stress PDF** (with optional SROIE / CORD public dataset subsets).

## Files

- `evaluation/generate_dataset.py` — Uses `Faker` + `ReportLab` + OpenCV + `openpyxl` + PyMuPDF to generate **150** deterministic synthetic documents across 4 invoice layouts, 6 currencies (`EUR`, `USD`, `GBP`, `CHF`, `CAD`, `AUD`), 3 number formats (`1,234.56`, `1.234,56`, `1234.56`), and 4 date formats, covering:
  - Digital PDFs (single-page, multi-page, multi-invoice PDFs)
  - OCR paths (scanned PDFs, noisy/rotated/low-res JPGs & PNGs, single- & multi-frame TIFFs)
  - Spreadsheets (multi-sheet XLSX with merged cells & empty rows, `,` and `;` CSVs)
  - Injected failure cases (missing required fields, `TOTAL_MISMATCH` / `LINE_ITEM_MATH`, duplicate pairs, corrupted PDFs, AES-encrypted PDFs, empty file, disguised `.exe`)
  - `stress_1000_pages.pdf` (1,000-page stress PDF)
- `evaluation/public_datasets.py` — Loaders & download instructions for optional SROIE 2019 and CORD v2 subsets.
- `evaluation/run_evaluation.py` — Runs the full pipeline (OCR/PDF/spreadsheet -> Gemini LLM / heuristic extraction -> validation engine), computes exact metrics (no invented or rounded-up numbers), writes `evaluation/results.json`, and auto-generates `EVALUATION_REPORT.md` strictly from `results.json`.

## Usage

```bash
# 1. Generate the 150-doc synthetic dataset + 1,000-page stress PDF
backend/.venv/bin/python evaluation/generate_dataset.py

# 2. Run full pipeline evaluation and auto-generate EVALUATION_REPORT.md
backend/.venv/bin/python evaluation/run_evaluation.py --concurrency 4

# 3. Re-render EVALUATION_REPORT.md purely from saved evaluation/results.json
backend/.venv/bin/python evaluation/run_evaluation.py --render-only
```

### Optional Public Dataset Subset (SROIE / CORD)

See `evaluation/public_datasets.py` (`DOWNLOAD_INSTRUCTIONS`) for obtaining SROIE 2019 or CORD v2 (`naver-clova-ix/cord-v2`), then run:

```bash
backend/.venv/bin/python evaluation/run_evaluation.py \
  --public-dataset cord \
  --public-dir evaluation/public/cord \
  --skip-stress
```
