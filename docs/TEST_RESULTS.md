# Test & Verification Results

Latest full run recorded on `2026-12-10` (raw pytest + coverage output saved verbatim in [`docs/TEST_RESULTS.txt`](TEST_RESULTS.txt)):
- **Backend Unit & API Suite (`pytest --ignore=tests/integration --cov=app`):** **`302 passed, 0 failed, 0 skipped`** in `46.75s` (**`82%` total coverage** across `5,901` statements; `100%` on `search/hybrid.py`, `validation/base.py`, `validation/engine.py`, `security/passwords.py`, `security/rate_limit.py`, `pipeline/stages.py`, `processing/chunking.py`).
- **Frontend Suite (`vitest run` + `tsc -b && vite build`):** **`3 test files / 7 tests passed`** in `1.03s`; production bundle built in `798ms`.
- **Dependency Audits:** `pip-audit` -> `No known vulnerabilities found`; `npm audit --audit-level=high` -> `found 0 vulnerabilities`.

Historical baseline (`2026-12-04`, commit `0cc10e8`, including local Docker Postgres integration suite):

---

## 1. Summary Matrix

| Suite | Command | Outcome | Notes |
| --- | --- | --- | --- |
| **Backend Unit & API Tests** | `make test` (`pytest`) | **293 passed**, 74 skipped (DB integration tests deselected without `TEST_DATABASE_URL`) | Ran in `53.42 s` |
| **Backend Lint** | `make test` (`ruff check app tests alembic`) | **All checks passed** | Zero lint errors |
| **Backend Strict Typecheck** | `make test` (`mypy app`) | **Success: no issues found in 91 source files** | Strict typing across entire backend |
| **Frontend Typecheck, Vitest & Build** | `make test` (`tsc -b --noEmit && npm test && npm run build`) | **3 test files / 7 tests passed**; production bundle built | Built in `528 ms` (`1.12 s` test runtime) |
| **Backend Postgres Integration Suite** | `make test-integration` (`pytest -m integration`) | **74 passed**, 293 deselected | Ran in `8.69 s` against PostgreSQL 16 + pgvector (`0003_security_perf_indexes` + downgrade/upgrade roundtrip) |
| **Multi-Format End-to-End Smoke Test** | `make reset-db && make smoke-test` | **15 / 15 PASSED** | Digital PDF, scanned PDF, blurry JPG, PNG, multipage TIFF, XLSX, XLS, semicolon CSV, corrupted PDF, password PDF, math error, duplicates, cross-doc reconciliation |
| **Live Synthetic + 1,000-Page Evaluation** | `make reset-db && make eval` | **23 / 23 upload outcomes**, **21 / 21 final statuses**, **1.0 field accuracy**, `large_1000_pages.pdf` **`completed` in `6.09 s`** | Full report at [eval_20261204T055706Z.md](file:///Users/kjnik/Downloads/AI-engineer-task/evaluation/reports/eval_20261204T055706Z.md) |
| **150-Doc Full Benchmark Suite** | `make eval-run` (prior run documented in root report) | **137 / 150 passed expected status**, **96.31% exact field accuracy**, `0%` absent-field hallucination rate, `1,000-page` PDF processed in **`3.485 s`** (`286.94 pages/s`) | See [EVALUATION_REPORT.md](file:///Users/kjnik/Downloads/AI-engineer-task/EVALUATION_REPORT.md) |

Together, **367 / 367 backend pytest tests** (`293` unit/API + `74` Postgres/alembic/worker integration) and **7 / 7 frontend Vitest tests** pass.

---

## 2. Backend & Frontend Unit / Lint / Build (`make test`)

Executed `make test`:
- `backend/.venv/bin/pytest`:
  ```text
  ================= 293 passed, 74 skipped, 8 warnings in 53.42s =================
  ```
- `backend/.venv/bin/ruff check app tests alembic`:
  ```text
  All checks passed!
  ```
- `backend/.venv/bin/mypy app`:
  ```text
  Success: no issues found in 91 source files
  ```
- `cd frontend && npm run typecheck && npm test && npm run build`:
  ```text
   ✓ src/__tests__/App.test.tsx (3 tests) 119ms
   ✓ src/__tests__/InspectorAndSearch.test.tsx (2 tests) 245ms
   ✓ src/__tests__/Workspace.test.tsx (2 tests) 292ms

   Test Files  3 passed (3)
        Tests  7 passed (7)
     Duration  1.12s

  vite v6.4.6 building for production...
  ✓ 91 modules transformed.
  dist/index.html                   0.47 kB │ gzip:  0.32 kB
  dist/assets/index-DxKYP1zh.css   32.90 kB │ gzip:  6.21 kB
  dist/assets/index-BkuZ-iqT.js   278.11 kB │ gzip: 80.34 kB
  ✓ built in 528ms
  ```

---

## 3. PostgreSQL Integration Suite (`make test-integration`)

Executed `make test-integration` against live `docintel_test` (PostgreSQL 16 + `pgvector`):

```text
================ 74 passed, 293 deselected, 5 warnings in 8.69s ================
```

Verified integration coverage includes:
- JWT & `X-API-Key` auth, rate limits, malformed/empty/oversized upload rejections (`400`/`413`/`415`/`429`)
- Hybrid FTS (`GIN`) + cosine similarity (`pgvector` `HNSW`) query plan usability and relevance
- Alembic `head` schema, `NUMERIC` money exactness, check constraints, and `downgrade` -> `upgrade` roundtrip
- Manual corrections creating versioned extraction rows and instant revalidation
- Processing history stage lifecycle, duration tracking, and credential redaction before persistence

---

## 4. All File Types & Failure Cases (`make reset-db && make smoke-test`)

Executed `make reset-db && make smoke-test` against live Docker services (`postgres`, `redis`, `api`, `worker`, `frontend`, `adminer`, `flower`, `redisinsight`):

```text
File                         | Expected                                                      | Actual                                                                          | Result
-----------------------------+---------------------------------------------------------------+---------------------------------------------------------------------------------+-------
01_clean_digital_invoice.pdf | http=202 status=completed pages=1                             | http=202 status=completed pages=1                                               | PASS  
02_scanned_invoice.pdf       | http=202 status=completed/needs_review pages=1                | http=202 status=completed pages=1                                               | PASS  
03_blurry_invoice.jpg        | http=202 status=completed/needs_review pages=1                | http=202 status=completed pages=1                                               | PASS  
04_clean_invoice.png         | http=202 status=completed/needs_review pages=1                | http=202 status=completed pages=1                                               | PASS  
05_multipage_invoice.tiff    | http=202 status=completed/needs_review pages=2                | http=202 status=needs_review rules=LOW_CONFIDENCE_FIELD pages=2                 | PASS  
06_multisheet_invoice.xlsx   | http=202 status=completed pages=2                             | http=202 status=completed pages=2                                               | PASS  
07_legacy_invoice.xls        | http=202 status=completed pages=1                             | http=202 status=completed pages=1                                               | PASS  
08_semicolon_invoice.csv     | http=202 status=completed pages=1                             | http=202 status=completed pages=1                                               | PASS  
09_corrupted.pdf             | http=202 status=failed err=corrupted_file:*                   | http=202 status=failed err=corrupted_file:                                      | PASS  
10_password_protected.pdf    | http=202 status=failed err=password_protected_pdf:*           | http=202 status=failed err=password_protected_pdf:                              | PASS  
11_math_error_invoice.pdf    | http=202 status=needs_review rules=TOTAL_MISMATCH pages=1     | http=202 status=needs_review rules=TOTAL_MISMATCH pages=1                       | PASS  
12a_duplicate_original.pdf   | http=202 status=completed pages=1                             | http=202 status=completed pages=1                                               | PASS  
12b_duplicate_copy.pdf       | http=202 status=needs_review rules=DUPLICATE_INVOICE pages=1  | http=202 status=needs_review rules=DUPLICATE_INVOICE pages=1                    | PASS  
13a_crossdoc_invoice.pdf     | http=202 status=completed pages=1                             | http=202 status=completed pages=1                                               | PASS  
13b_crossdoc_ledger.xlsx     | http=202 status=needs_review rules=CROSS_DOC_MISMATCH pages=1 | http=202 status=needs_review rules=CROSS_DOC_MISMATCH,DUPLICATE_INVOICE pages=1 | PASS  
-----------------------------+---------------------------------------------------------------+---------------------------------------------------------------------------------+-------
Smoke Summary: 15/15 PASSED
ALL SMOKE CHECKS PASSED.
```

---

## 5. Live Synthetic Corpus & 1,000-Page PDF Evaluation (`make eval`)

Executed `make reset-db && make eval` against the live API, Celery worker, PostgreSQL/pgvector, and Gemini `gemini-3.5-flash-lite` (generated report: [eval_20261204T055706Z.md](file:///Users/kjnik/Downloads/AI-engineer-task/evaluation/reports/eval_20261204T055706Z.md)):

- **Upload outcomes as expected:** `23 / 23` (incl. `empty.pdf -> 400`, `not_really_a.pdf -> 415`)
- **Final statuses as expected:** `21 / 21` (`completed: 16`, `needs_review: 3`, `failed: 2`)
- **Failure reasons as expected:** `4 / 4` (`corrupted_file`, `password_protected_pdf`, `empty_file`, `unsupported_file_type`)
- **Overall field accuracy (incl. correct nulls):** `1.0` (`150 / 150` slots; `0.0` hallucination rate on absent fields)
- **Expected validation rules detected:** `3 / 3` (`MISSING_REQUIRED_FIELD`, `TOTAL_MISMATCH`, `DUPLICATE_INVOICE`)
- **OCR CER across 6 scanned/image documents:** `mean: 0.0`
- **End-to-end latency (excluding 1,000-page PDF, n=20):** `mean: 7.4 s`, `p50: 4.2 s`, `p95: 23.0 s`, `max: 37.2 s`
- **1,000-page PDF (`large_1000_pages.pdf`):** `status: completed`, `end_to_end_s: 6.09 s` (`file_check: 4 ms`, `text_extraction: 471 ms`, `llm_extraction: 3831 ms`, `validation: 39 ms`, rule `LLM_INPUT_TRUNCATED`)

---

## 6. 150-Document Benchmark Summary

For the larger 150-document synthetic dataset (`evaluation/generate_dataset.py` + `evaluation/run_evaluation.py`), see [EVALUATION_REPORT.md](file:///Users/kjnik/Downloads/AI-engineer-task/EVALUATION_REPORT.md):
- Core documents evaluated: `150` (`137 / 150` expected status, `0` unexpected failures)
- Overall exact field accuracy: `0.9631` (`1,248` slots), tolerance accuracy `0.9663`, absent-field hallucination rate `0.0` (`0 / 6`)
- Line-item F1: `1.0` (`774 TP`, `0 FP`, `0 FN`)
- 1,000-page stress PDF (`stress_1000_pages.pdf`): `3.485 s` elapsed, `286.94 pages/s`, `1.98 MiB` peak Python heap (`tracemalloc`), `708.77 MiB` process RSS, `completed`.
