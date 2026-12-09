# Evaluation Report

- **Generated At:** `2026-12-04T01:55:02.649489+00:00`
- **Execution Mode:** `direct`
- **Dataset Directory:** `evaluation/dataset`
- **LLM Provider / Model:** `gemini` / `gemini-3.5-flash-lite`
- **Platform:** `3.11.5` on `macOS-26.6.2-arm64-arm-64bit`
- **Total Wall-Clock Time:** `632.18 s`

## 1. Document Outcomes

| Metric | Value |
|---|---|
| Core Documents Evaluated | `150` |
| Expected Outcome Passed | `137 / 150` |
| Document Success Rate | `0.9133` |
| Unexpected Failures | `0` |
| Unexpected Failure Rate | `0.0` |
| Extracted Documents (completed/needs_review) | `144` |
| Status Breakdown | `{"completed": 78, "failed": 6, "needs_review": 66}` |

## 2. Per-Field Extraction Accuracy & Hallucination Rate

- **Overall Exact Accuracy:** `0.9631` (`1248` field slots)
- **Overall Tolerance Accuracy:** `0.9663`
- **Absent-Field Hallucination Rate:** `0.0` (`0/6`)

| Field | Evaluated Slots | Exact Matches | Exact Acc | Tolerance Acc | Absent Truth | Hallucinated |
|---|---:|---:|---:|---:|---:|---:|
| `invoice_number` | 156 | 154 | 0.9872 | 0.9872 | 3 | 0 |
| `invoice_date` | 156 | 144 | 0.9231 | 0.9231 | 3 | 0 |
| `supplier_name` | 156 | 153 | 0.9808 | 1.0 | 0 | 0 |
| `customer_name` | 156 | 155 | 0.9936 | 1.0 | 0 | 0 |
| `subtotal` | 156 | 156 | 1.0 | 1.0 | 0 | 0 |
| `tax` | 156 | 156 | 1.0 | 1.0 | 0 | 0 |
| `total` | 156 | 128 | 0.8205 | 0.8205 | 0 | 0 |
| `currency` | 156 | 156 | 1.0 | 1.0 | 0 | 0 |

## 3. Line-Item Extraction (F1)

| TP | FP | FN | Precision | Recall | F1 |
|---:|---:|---:|---:|---:|---:|
| 774 | 0 | 0 | 1.0 | 1.0 | 1.0 |

## 4. OCR Character Error Rate (CER)

| Scope | Docs (n) | Mean CER | p50 CER | p95 CER | Max CER |
|---|---:|---:|---:|---:|---:|
| **overall** | 50 | 0.3438 | 0.1483 | 0.6592 | 0.6785 |
| `noisy_jpg` | 12 | 0.4622 | 0.6132 | 0.6576 | 0.662 |
| `noisy_png` | 10 | 0.4734 | 0.6208 | 0.6587 | 0.6632 |
| `scanned_pdf` | 20 | 0.2561 | 0.1301 | 0.6568 | 0.6785 |
| `tiff` | 8 | 0.2237 | 0.13 | 0.5853 | 0.5874 |

## 5. Validation Rule Precision / Recall

| Scope | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| **Injected / Error Rules** | 15 | 46 | 0 | 0.2459 | 1.0 | 0.3947 |
| **All Rules (incl. OCR advisory)** | 15 | 73 | 0 | 0.1705 | 1.0 | 0.2913 |

| Rule Code | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `BELOW_REVIEW_CONFIDENCE` | 0 | 1 | 0 | 0.0 | n/a | 0.0 |
| `DUPLICATE_INVOICE` | 3 | 0 | 0 | 1.0 | 1.0 | 1.0 |
| `INVALID_NUMERIC` | 0 | 3 | 0 | 0.0 | n/a | 0.0 |
| `LINE_ITEM_MATH` | 3 | 4 | 0 | 0.4286 | 1.0 | 0.6 |
| `LOW_CONFIDENCE_FIELD` | 0 | 26 | 0 | 0.0 | n/a | 0.0 |
| `MISSING_REQUIRED_FIELD` | 6 | 31 | 0 | 0.1622 | 1.0 | 0.2791 |
| `TOTAL_MISMATCH` | 3 | 2 | 0 | 0.6 | 1.0 | 0.75 |
| `VALUE_NOT_IN_SOURCE` | 0 | 6 | 0 | 0.0 | n/a | 0.0 |

## 6. Processing Latency

| Scope | Docs (n) | Mean (s) | p50 (s) | p95 (s) | Max (s) |
|---|---:|---:|---:|---:|---:|
| **Per Document** | 150 | 7.9866 | 6.195 | 24.4311 | 49.6486 |
| **Per Page** | 144 | 7.6516 | 6.1383 | 20.5441 | 49.4529 |
| `corrupted_file` | 6 | 0.0143 | 0.003 | 0.0446 | 0.0496 |
| `csv` | 10 | 0.0011 | 0.001 | 0.002 | 0.0026 |
| `digital_pdf` | 36 | 7.8894 | 5.8959 | 19.2803 | 35.431 |
| `duplicate_baseline` | 3 | 5.2751 | 5.0096 | 6.1185 | 6.2417 |
| `duplicate_copy` | 3 | 4.142 | 3.4557 | 5.5626 | 5.7967 |
| `math_error` | 6 | 7.3497 | 4.6024 | 17.9464 | 21.1564 |
| `missing_fields` | 6 | 10.1931 | 5.6584 | 25.8707 | 31.821 |
| `multi_invoice_pdf` | 8 | 19.3117 | 13.1121 | 42.3769 | 49.6486 |
| `multipage_pdf` | 10 | 8.9821 | 8.6837 | 12.1698 | 13.3398 |
| `noisy_jpg` | 12 | 6.0188 | 6.407 | 9.4383 | 11.7013 |
| `noisy_png` | 10 | 11.1032 | 6.8321 | 31.4163 | 49.4529 |
| `scanned_pdf` | 20 | 11.9647 | 7.9196 | 36.4957 | 47.2996 |
| `tiff` | 8 | 14.1712 | 14.4694 | 20.686 | 22.6373 |
| `xlsx` | 12 | 0.0111 | 0.0025 | 0.0494 | 0.0816 |

## 7. 1,000-Page Stress Test

| Metric | Observed Value |
|---|---|
| File | `stress_1000_pages.pdf` |
| Pages | `1000` |
| Elapsed Time (s) | `3.485` |
| Throughput (pages/s) | `286.94` |
| Peak Python Heap (`tracemalloc` MiB) | `1.98` |
| Process Peak RSS (MiB) | `708.77` |
| Final Status | `completed` |
| Invoice # Matched | `True` |

## 8. Failure Analysis (Worst Cases)

| File | Category | Status | CER | Field Errors | Missed Items | Reasons |
|---|---|---|---:|---:|---:|---|
| `digital_018.pdf` | `digital_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `digital_026.pdf` | `digital_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `multi_invoice_05.pdf` | `multi_invoice_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `multipage_01.pdf` | `multipage_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `multipage_02.pdf` | `multipage_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `multipage_03.pdf` | `multipage_pdf` | `needs_review` | n/a | 1 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None); field_errors=1 |
| `multipage_04.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_05.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_06.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_07.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_08.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_09.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `multipage_10.pdf` | `multipage_pdf` | `needs_review` | n/a | 0 | 0 | outcome_mismatch(expected=['completed'], actual=needs_review, err=None) |
| `noisy_jpg_02.jpg` | `noisy_jpg` | `needs_review` | 0.6273 | 3 | 0 | field_errors=3; ocr_cer=0.6273 |
| `scanned_12.pdf` | `scanned_pdf` | `needs_review` | 0.6557 | 2 | 0 | field_errors=2; ocr_cer=0.6557 |
