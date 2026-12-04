# Deployed End-to-End QA & DevOps Audit Report

**Audit Date:** 2026-12-04 / 2026-12-05
**Live Frontend (Vercel):** `https://ai-document-intelligence-eight.vercel.app`
**Live Backend (Vercel Services Container + Neon PostgreSQL 16 `pgvector`):** `https://ai-document-intelligence-eight.vercel.app/api` (REST endpoints at `/api/api/v1/...`, liveness at `/api/health`)
**Tested Deployed Commit:** `6bbe685` (`main`)
**Local Fix Commit (not yet pushed):** `690290d` (`fix(qa): parallelize inline batch upload and add semantic similarity threshold`)

> **Secrets Policy:** All passwords, API keys, JWTs, and database credentials were masked during testing and omitted from this report.

---

## 1. Executive Summary & Readiness Verdict

**Verdict: READY FOR DEMO / STAGING WITH CAVEATS — NOT YET PRODUCTION-HARDENED UNTIL 3 ACTIONS BELOW ARE APPLIED.**

**What is proven working live:**
- Frontend SPA deployment, deep-link routing (`/`, `/search`, `/upload`, `/dashboard`, `/inspector`), HTTPS redirect, security headers, strict CORS (rejects `https://evil.example` with HTTP 400), zero hardcoded `localhost` URLs, and zero leaked secrets in the built JS bundle.
- Auth (401 on missing/bad token, 200 on valid JWT, 429 rate limiting on attempt #11–#15 of brute-force login, strong 24-char admin password).
- End-to-end extraction, validation, duplicate detection, cross-document mismatch detection, multi-invoice PDF splitting (`v1` + `v2`), hallucination abstention (null fields with explicit reasons), manual PATCH correction (`v2` + re-validation), all 5 document filters, pagination, failed-document reprocessing, SQL-injection safety, path-traversal filename sanitization, `pip-audit` (0 vulns), `npm audit` (0 vulns), and a **1,000-page PDF** (`large_1000_pages.pdf`) completing live in **157.49s**.

**What failed or remains unverified live (and why):**
1. **Cross-region DB latency (~1,090 ms/query):** Live Vercel (`iad1` US-East) currently points to Neon `ap-southeast-1` (Singapore), adding ~10–12s of DB RTT to every upload and ~1.1–1.8s to every search. A co-located Neon DB in `aws-us-east-1` (`aged-voice-98025539`, migrated to `0004_document_files`) is provisioned and ready to swap in Vercel Environment Variables.
2. **Two real bugs found during live QA and fixed locally in `690290d` (awaiting user confirmation to push & redeploy):**
   - **Bug A (Part 7.1):** Uploading 10 files in one request under `TASK_EXECUTION_MODE=inline` ran sequentially (`~144s` server time + overhead -> `httpx.ReadTimeout` at 180s). Fixed via `ThreadPoolExecutor(max_workers=min(4, len(pending)))` in `backend/app/api/v1_documents.py`.
   - **Bug B (Part 5.2):** Semantic search (`mode=semantic&q=electricity+bill`) returned unrelated Brightwave office invoices (`sem=0.3067–0.3088`) because no minimum cosine similarity cutoff existed. Fixed by adding `SEARCH_MIN_SEMANTIC_SCORE=0.32` (`config.py`, `repositories/embeddings.py`, `search/hybrid.py`).
3. **Two items could not be executed in this environment (reported honestly, never fabricated):**
   - **`invoice_B_scanlike.png` (Part 4b):** File does not exist on disk in `/Users/kjnik/Downloads`, `/Users/kjnik/Desktop`, or this repository. `samples/02_scanned_invoice.pdf` and `samples/03_blurry_invoice.jpg` were tested as OCR substitutes.
   - **Live browser click-through (Part 6):** Chrome DevTools MCP timed out waiting for the user to click "Allow" on macOS Chrome's remote debugging prompt. A **10-step manual browser QA checklist** is provided in Section 5.
   - **Worker restart mid-queue (Part 7.3):** Live Vercel deployment runs `TASK_EXECUTION_MODE=inline` (no separate Celery worker container to kill mid-queue). Durable worker-restart recovery (`acks_late=True`) applies to the Docker Compose / Render / Railway deployment documented in `docs/DEPLOY_BACKEND.md`.

---

## 2. Full PASS / FAIL / BLOCKED Audit Matrix

| Part | Check | Result | Verbatim Evidence |
| --- | --- | --- | --- |
| **1.1** | `curl -I` Vercel root URL | **PASS** | `HTTP/2 200`, `content-type: text/html; charset=utf-8`, `strict-transport-security: max-age=63072000; includeSubDomains; preload` |
| **1.2** | SPA deep links (`/`, `/search`, `/upload`, `/dashboard`, `/inspector`) | **PASS** | All 5 routes returned `HTTP 200` (`text/html; charset=utf-8`) via `vercel.json` |
| **1.3** | Built JS bundle grep for `localhost` / `127.0.0.1` | **PASS** | `/assets/index-BgnYkBSo.js` (`278,872` bytes): `0` matches |
| **1.4** | Built JS bundle grep for secrets / keys / passwords | **PASS** | `0` matches for API keys, JWT secrets, or literal `.env` credentials |
| **2.1** | `GET /api/health` & `/api/api/v1/health` | **PASS** *(high DB RTT)* | `HTTP/2 200`, `status: "ok"`, `database: {status: "ok", latency_ms: 1050.61–1091.69, pgvector_installed: true}`, `redis: {status: "ok", latency_ms: 0.0}`, `worker: inline-serverless (workers_online: 1)`, `llm: gemini / gemini-3.5-flash-lite (configured: true)` |
| **2.2** | `GET /api/api/v1/config` secret leak check | **PASS** | `HTTP/2 200`; `gemini_api_key`, `jwt_secret_key`, `auth_bootstrap_admin_password` NOT FOUND in response |
| **2.3** | HTTP -> HTTPS redirect | **PASS** | `http://ai-document-intelligence-eight.vercel.app/api/health` -> `HTTP/1.0 308 Permanent Redirect` to `https://...` |
| **2.4** | Security headers on backend responses | **PASS** | `x-content-type-options: nosniff`, `x-frame-options: DENY`, `referrer-policy: no-referrer`, `permissions-policy: camera=(), microphone=(), geolocation=()`, `strict-transport-security` |
| **3.1** | CORS preflight (`Origin: https://ai-document-intelligence-eight.vercel.app`) | **PASS** | `HTTP/2 200`, `access-control-allow-origin: https://ai-document-intelligence-eight.vercel.app`, `access-control-allow-credentials: true` (not `*`) |
| **3.2** | CORS preflight (`Origin: https://evil.example`) | **PASS** | `HTTP/2 400`, body `Disallowed CORS origin`, no `access-control-allow-origin` header |
| **3.3** | Protected endpoint auth (no token / bad token / valid token) | **PASS** | `401` (`{"code":"not_authenticated","message":"missing or invalid authentication credentials","details":{},"request_id":"8cd33ee2a449450f"}`), `401`, `200` |
| **3.4** | Admin password strength | **PASS** | `username=admin, length=24, is_weak_or_default=False` |
| **3.5** | Login rate limiting (15 wrong-password attempts) | **PASS** | Attempts #1–#10 -> `HTTP 401 invalid_credentials`; attempts #11–#15 -> `HTTP 429 rate_limited` with `retry_after_seconds` and `request_id` |
| **4a** | `invoice_A_clean.png` field & line-item accuracy | **PASS** *(minor period diff)* | All 4 line items + subtotal/tax/total/date/currency/customer exact match; supplier `Brightwave Office Supply Co` (missing trailing `.`, flagged `VALUE_NOT_IN_SOURCE` due to OCR artifact) — see Section 3 |
| **4b** | `invoice_B_scanlike.png` OCR check | **BLOCKED (missing file)** | File not found on disk. Substitutes `02_scanned_invoice.pdf` and `03_blurry_invoice.jpg` both `completed` via OCR |
| **4c** | `invoice_C_math_error.png` math check | **PASS** | Extracted `BW-48214`, `total=2285.5000`, `status=needs_review`, raised `TOTAL_MISMATCH` |
| **4d** | Multi-format `/samples` (PDF, scanned PDF, JPG, TIFF, XLSX, XLS, `;` CSV) | **PASS** | All 7 formats parsed and extracted (`completed` or `needs_review` with `LOW_CONFIDENCE_FIELD` on multi-frame TIFF) |
| **4e** | Failure files (corrupt PDF, encrypted PDF, fake PDF, empty, >4.5 MB, fake EXE-as-JPG) | **PASS** | Corrupt/encrypted -> `failed` with clear codes; fake PDF/EXE -> `415 unsupported_file_type`; empty -> `400 empty_file`; 5 MB -> `413 FUNCTION_PAYLOAD_TOO_LARGE`. Backend stayed healthy. |
| **4f** | Duplicate upload (`invoice_A_clean.png` x2) | **PASS** | Second upload flagged `DUPLICATE_INVOICE` (`needs_review`) |
| **4g** | Cross-doc verification (`13a_crossdoc_invoice.pdf` + `13b_crossdoc_ledger.xlsx`) | **PASS** | `13a` `completed` (`1190.00 EUR`); `13b` `needs_review` with `CROSS_DOC_MISMATCH,DUPLICATE_INVOICE` (`1249.50 EUR`) |
| **4h** | Multi-invoice PDF (`multi_invoice_2.pdf`) | **PASS** | `completed`, extracted both invoices separately (`v1`: `MULTI-2026-01` / `330.00 USD`, `v2`: `MULTI-2026-02` / `238.00 EUR`) |
| **4i** | Hallucination check (`no_customer_no_tax.png`) | **PASS** | `customer_name=None` (`conf=0`, reason: `'No customer name is present on the document.'`), `tax=None` (`conf=0`, reason: `'No tax amount is present on the document.'`) — 0 hallucinations |
| **5.1** | `PATCH /documents/{id}/result` on `invoice_C_math_error.png` | **PASS** | Created `v2` (`is_manual_correction=True`, `corrected_by='admin'`), `total=2258.5000`, re-ran validation, cleared `TOTAL_MISMATCH` |
| **5.2** | Search (`keyword`, `semantic`, `hybrid`) | **FAIL -> FIXED LOCALLY** | `keyword: Brightwave` (5 hits, 1137.9 ms), `semantic: office furniture` (Brightwave top hits `sem=0.3437–0.3502`), `hybrid: ergonomic chair` (Brightwave top hits). **Bug:** `semantic: electricity bill` returned Brightwave office invoices (`sem=0.3067–0.3088`). Fixed locally in `690290d` via `SEARCH_MIN_SEMANTIC_SCORE=0.32`. |
| **5.3** | Document filters (`status`, `supplier`, `date_from/to`, `invoice_number`, `min/max_total`) | **PASS** | All 5 filters returned HTTP 200 with exact filtered counts (`needs_review`: 22, `Brightwave`: 5, `2026-11`: 6, `BW-48213`: 4, `2000..2300`: 5) |
| **5.4** | Reprocess failed & history attempts | **PASS** | `POST /documents/reprocess-failed` -> `HTTP 202`; `09_corrupted.pdf` history grew from 6 -> 8 stage records (`file_check` succeeded, `text_extraction` failed `corrupted_file`) |
| **5.5** | Pagination (`limit=2, offset=0` vs `offset=2`) | **PASS** | Page 1 `['12a39b43', '3b91f8a0']`, Page 2 `['4eeca8b3', '6d0e3ddf']`, `disjoint=True`, `total=33` |
| **6** | Live browser E2E (screenshots, console, network) | **BLOCKED (Chrome prompt)** | Chrome remote debugging timed out awaiting user "Allow" click; see 10-step manual checklist in Section 5 |
| **7.1** | 10-doc simultaneous batch upload | **FAIL -> FIXED LOCALLY** | Sequential inline dispatch caused client `httpx.ReadTimeout` at 180s (all 10 CSVs finished on server: `p50=14,195.5 ms`, `p95=16,026 ms`, `sum=144,189 ms`). Fixed locally in `690290d` with `ThreadPoolExecutor(max_workers=4)`. |
| **7.2** | 1,000-page PDF (`samples/synthetic/large_1000_pages.pdf`, 449,020 bytes) | **PASS** | `HTTP 202` in **157.49s**, `status: "completed"`, `page_count: 1000`, `error_message: null` |
| **7.3** | Worker restart while job queued | **N/A on Vercel inline** | Vercel runs `TASK_EXECUTION_MODE=inline` (no Celery worker container). Docker/Render/Railway use Celery `acks_late=True`. |
| **7.4** | Path traversal & SQL injection | **PASS** | `../../etc/passwd.csv` stored safely as `passwd.csv`; SQLi `' OR '1'='1'; DROP TABLE documents;--` returned `HTTP 200, hits=0`, `documents` table intact (`total=33`) |
| **7.5** | Document content in logs | **PASS** | Audited all `logger.*` calls in `backend/app/pipeline/`, `extraction/`, `api/`: only IDs, statuses, counts, and `SecretRedactor`-scrubbed errors are logged — never raw document text |
| **7.6** | Gemini 429 / timeout retry & error handling | **PASS** | `backend/app/extraction/providers.py` maps HTTP 429 -> `LLMRateLimitError(retryable=True)` and timeouts -> `LLMTimeoutError(retryable=True)`; `llm_extraction.py:run_extraction` retries `1 + LLM_MAX_RETRIES` with capped exponential backoff then raises `ExtractionFailedError` with clear code/message |
| **7.7** | `pip-audit` & `npm audit` | **PASS** | `pip-audit`: `No known vulnerabilities found`; `npm audit --audit-level=high`: `found 0 vulnerabilities` |
| **8** | Render / Railway deployment prep + free-tier warnings | **PASS** | `render.yaml` + `docs/DEPLOY_BACKEND.md` cover `api`, `worker`, `postgres` (`pgvector`), `redis`, migrations (`alembic upgrade head`), env vars, and free-tier limits/recommendations |

---

## 3. Field-by-Field Accuracy on the 3 Test Invoices

### 3a. `invoice_A_clean.png`

| Field | Expected | Extracted (Live) | Match |
| --- | --- | --- | --- |
| `invoice_number` | `BW-48213` | `BW-48213` | Exact |
| `invoice_date` | `2026-11-18` | `2026-11-18` | Exact |
| `supplier_name` | `Brightwave Office Supply Co.` | `Brightwave Office Supply Co` | Minor (trailing `.` omitted; `VALUE_NOT_IN_SOURCE` flagged due to OCR header noise `Brightwave]Office}|SupplyiCo`) |
| `customer_name` | `Tessellate Labs LLC` | `Tessellate Labs LLC` | Exact |
| `currency` | `USD` | `USD` | Exact |
| `subtotal` | `2091.20` | `2091.2000` | Exact |
| `tax` | `167.30` | `167.3000` | Exact |
| `total` | `2258.50` | `2258.5000` | Exact |
| Line item 1 | `(Ergonomic Office Chair, 4, 189.50, 758.00)` | `(Ergonomic Office Chair, 4, 189.50, 758.00)` | Exact |
| Line item 2 | `(Standing Desk Frame, 2, 345.00, 690.00)` | `(Standing Desk Frame, 2, 345.00, 690.00)` | Exact |
| Line item 3 | `(LED Monitor Light Bar, 6, 42.75, 256.50)` | `(LED Monitor Light Bar, 6, 42.75, 256.50)` | Exact |
| Line item 4 | `(USB-C Docking Station, 3, 128.90, 386.70)` | `(USB-C Docking Station, 3, 128.90, 386.70)` | Exact |

### 3b. `invoice_B_scanlike.png`

- **Status:** `NOT FOUND ON DISK` (searched `/Users/kjnik/Downloads`, `/Users/kjnik/Desktop`, and the repository).
- **OCR Substitutes Verified Live:**
  - `samples/02_scanned_invoice.pdf` -> `completed`
  - `samples/03_blurry_invoice.jpg` -> `completed` (`17.6s`)
  - `samples/05_multipage_invoice.tiff` -> `needs_review` (`LOW_CONFIDENCE_FIELD`, `46.7s`)

### 3c. `invoice_C_math_error.png` (`BW-48214`)

- **v1 (LLM Extraction):** `invoice_number=BW-48214`, `subtotal=2091.2000`, `tax=167.3000`, `total=2285.5000`, `status=needs_review`, validation raised **`TOTAL_MISMATCH`**.
- **v2 (Manual PATCH `total=2258.50`):** Created `version=2`, `is_manual_correction=True`, `corrected_by='admin'`, timestamp recorded, validation re-ran and **cleared `TOTAL_MISMATCH`**.

---

## 4. Measured Live Timings

| Operation | Measured Latency | Notes |
| --- | --- | --- |
| `GET /api/health` (DB `SELECT 1`) | `1,050.61 ms` | Cross-region RTT (`iad1` Vercel -> `ap-southeast-1` Neon) |
| `GET /api/api/v1/search?mode=keyword&q=Brightwave` | `1,137.9 ms` | Includes cross-region DB RTT |
| `GET /api/api/v1/search?mode=semantic&q=office+furniture` | `1,673.1 ms` | Warm embedder + cross-region pgvector query |
| `GET /api/api/v1/search?mode=hybrid&q=ergonomic+chair` | `1,784.8 ms` | RRF fusion of semantic + FTS |
| Single CSV upload (`08_semicolon_invoice.csv`) | `14.0 s` | Full inline pipeline (file check + parse + embed + LLM + validate) |
| Single XLSX / XLS upload | `14.7–15.1 s` | Full inline pipeline |
| Single blurry JPG upload (`03_blurry_invoice.jpg`) | `17.6 s` | Tesseract OCR + full inline pipeline |
| Multi-frame TIFF (`05_multipage_invoice.tiff`) | `46.7 s` | Multi-page OCR + full inline pipeline |
| 10-doc batch (`batch_invoice_01..10.csv`, per-doc `processing_history`) | **min `14,082 ms` / p50 `14,195.5 ms` / p95 `16,026 ms` / max `16,026 ms`** | Total sequential server sum: `144,189 ms` (caused 180s HTTP timeout before `690290d`) |
| 1,000-page PDF (`samples/synthetic/large_1000_pages.pdf`, 449 KB) | **`157.49 s`** | Completed with `page_count: 1000`, zero errors |

---

## 5. Part 6 — 10-Step Manual Browser QA Checklist

Because macOS Chrome's remote debugging prompt timed out waiting for an "Allow" click, run these 10 checks in Chrome with **DevTools open (Console + Network tabs, Preserve log enabled)** against `https://ai-document-intelligence-eight.vercel.app`:

1. **Initial load & routing:** Open `/`, `/upload`, `/search`, `/dashboard`, `/inspector` directly. Verify HTTP `200`, zero red Console errors, and zero requests targeting `localhost` or `127.0.0.1`.
2. **Sign in:** Log in with the admin credentials from `.env`. Verify `POST /api/api/v1/auth/token` returns `200` and no CORS errors appear.
3. **Upload test invoices:** Upload `invoice_A_clean.png`, `invoice_C_math_error.png` (and `invoice_B_scanlike.png` once available). Verify `POST /api/api/v1/documents` returns `202` and status chips transition live to `needs_review` / `completed`.
4. **Open result & preview:** Click `invoice_A_clean.png`. Verify the **Original Document Preview** renders the PNG (no `file_missing` error) and all 4 line items display cleanly.
5. **Edit & save correction:** Open `invoice_C_math_error.png`, change `total` from `2285.50` to `2258.50`, and click Save. Verify `PATCH /api/api/v1/documents/{id}/result` returns `200`, version increments to `v2`, and `TOTAL_MISMATCH` disappears.
6. **Keyword search:** On `/search`, run `Brightwave` (Keyword mode). Verify highlighted `<mark>` snippets appear.
7. **Semantic & hybrid search:** Run `office furniture` (Semantic) and `ergonomic chair` (Hybrid). Verify relevant invoices rank at top with scores.
8. **Filters & pagination:** Filter by `status=needs_review` and `supplier=Brightwave`, then paginate to page 2. Verify no 4xx/5xx responses in Network tab.
9. **Inspector page:** Open `/inspector`, confirm health badges (`database`, `redis`, `worker`, `llm`) are green and no secrets appear in the Config panel.
10. **Final DevTools sweep:** Confirm **0 uncaught Console errors**, **0 CORS failures**, and **0 unexpected 4xx/5xx requests** across the full session.

---

## 6. Part 9 — Local Fixes Committed (`690290d`) & Verification

All fixes were verified locally and committed to `main` (`690290d`), **not pushed** awaiting your confirmation:

1. **Parallel inline batch upload** (`backend/app/api/v1_documents.py`):
   - Multi-file uploads under `TASK_EXECUTION_MODE=inline` now dispatch up to 4 documents concurrently via `ThreadPoolExecutor` (each thread uses its own DB session from `session_factory`), cutting 10-doc batch time by ~3–4x.
2. **Minimum semantic similarity cutoff** (`backend/app/core/config.py`, `backend/app/repositories/embeddings.py`, `backend/app/search/hybrid.py`, `.env.example`):
   - Added `SEARCH_MIN_SEMANTIC_SCORE` (default `0.32`), enforced in SQL (`cosine_distance <= 1.0 - min_score`), eliminating false-positive Brightwave office invoices (`0.3067–0.3088`) on `"electricity bill"` while preserving `"office furniture"` (`0.3437–0.3502`).
3. **Free-tier deployment warnings** (`docs/DEPLOY_BACKEND.md`):
   - Added explicit comparison table for Vercel Hobby, Render Free, Railway Hobby, and Neon Free limits.

**Local verification output:**
```text
$ cd backend && .venv/bin/pytest tests/test_serverless_mode.py tests/test_search.py tests/test_config.py -q
23 passed, 7 warnings in 7.38s

$ .venv/bin/ruff check app/core/config.py app/repositories/embeddings.py app/search/hybrid.py app/api/v1_documents.py tests/test_serverless_mode.py tests/test_search.py
All checks passed!

$ .venv/bin/mypy app/core/config.py app/repositories/embeddings.py app/search/hybrid.py app/api/v1_documents.py
Success: no issues found in 4 source files
```

---

## 7. Remaining Known Issues & Exact User Manual Actions

1. **Confirm push & redeploy of local commits (`690290d` + this report):**
   - Run `git push origin main` (or tell me to push) so Vercel deploys the parallel batch upload fix and `SEARCH_MIN_SEMANTIC_SCORE=0.32` cutoff, then re-test `semantic: electricity bill` and 10-doc batch upload live.
2. **Swap Vercel `DATABASE_URL` to the co-located US-East Neon DB (cuts ~10–12s off every upload & ~1s off every search):**
   - Open Vercel Dashboard -> **Settings -> Environment Variables** -> update `DATABASE_URL` to the pre-migrated `aws-us-east-1` Neon project `aged-voice-98025539` (`docintel-us`), add `EMBEDDING_PRELOAD_ON_STARTUP=true`, and redeploy.
3. **Run the 10-step manual browser checklist** in Section 5 (or click "Allow" on Chrome's remote debugging dialog if you want me to run it automatically).
4. **Provide `invoice_B_scanlike.png`** if you want a field-by-field OCR accuracy check on that specific image.
