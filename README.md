# AI-Powered Document Intelligence System

[![CI](https://github.com/kazifoisal/ai-document-intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/kazifoisal/ai-document-intelligence/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A production-oriented, full-stack monorepo for ingesting, parsing, extracting, validating, reconciling, indexing, and searching heterogeneous business documents (**digital PDFs**, **scanned PDFs/images**, and **XLSX/XLS/CSV spreadsheets**) with real PostgreSQL persistence, pgvector hybrid search, Celery background workers, self-service user signup with per-user document isolation, live Server-Sent Events (SSE), and zero fabricated data.

**Live Demo (Vercel + Neon PostgreSQL 16 `pgvector`):** `https://ai-document-intelligence-eight.vercel.app` (supports both **Sign In** and **Sign Up** for isolated personal workspaces)

---

## Key Features

- **Magic-Byte Content Routing & Abuse Controls:** Detects true file formats (`PDF`, `PNG`, `JPEG`, `TIFF`, `XLSX`, `XLS`, `CSV`) regardless of extension, rejects spoofed/empty/oversized uploads early via ASGI streaming middleware, and guards against decompression bombs, XLSX zip-bombs (`SPREADSHEET_MAX_UNCOMPRESSED_MB`, `SPREADSHEET_MAX_COMPRESSION_RATIO`), and zip-slip/path-traversal escapes.
- **Per-Page Hybrid PDF & OpenCV/Tesseract OCR Pipelines:** Extracts digital text per page with PyMuPDF (`fitz`) and falls back per page to toggleable OpenCV preprocessing (grayscale, low-DPI bicubic upscale, `fastNlMeansDenoising`, skew deskew, Gaussian adaptive thresholding) + Tesseract OCR when text is sparse or garbled. Streams PDFs in configurable batches (`PDF_PAGE_BATCH_SIZE`) to keep memory bounded on 1,000+ page documents (`1.98 MiB` peak Python heap on the 1,000-page stress PDF).
- **Structured Spreadsheet Normalization:** Parses all sheets in `.xlsx`, legacy BIFF8 `.xls` (`xlrd`), and delimited `.csv` files with automatic header-row detection, merged-cell expansion, CSV encoding/delimiter sniffing, row/sheet caps, and heuristics-first extraction with LLM fallback.
- **Anti-Hallucination LLM Extraction (`GeminiProvider`):** Swappable provider interface using schema-constrained JSON output (`response_json_schema`), automatic malformed-JSON repair retries, exponential backoff, multi-invoice boundary detection across concatenated PDFs, locale-aware `Decimal` & ISO-8601/4217 post-processing, and an automated hallucination guard that penalizes confidence when quoted evidence snippets do not appear in source text. Secret-redacted prompts and raw responses are persisted for auditability.
- **Decimal Financial Validation & Cross-Document Reconciliation:** Deterministic rule engine (`Decimal` throughout, never floats) checking `MISSING_REQUIRED_FIELD`, `INVALID_NUMERIC`, `INVALID_DATE`, `LINE_ITEM_MATH`, `SUBTOTAL_MISMATCH`, `TOTAL_MISMATCH`, `TAX_RATE_SUSPICIOUS`, `DUPLICATE_INVOICE` (supplier+number, SHA-256, near-duplicate), `LOW_CONFIDENCE_FIELD`, `LOW_OCR_CONFIDENCE`, `VALUE_NOT_IN_SOURCE`, and `CROSS_DOC_MISMATCH` (reconciling PDF vs PDF / Excel / CSV peers).
- **Hybrid Search (`pgvector` + PostgreSQL FTS):** Generates local `sentence-transformers/all-MiniLM-L6-v2` embeddings (`384`-dim HNSW) asynchronously after extraction and fuses semantic cosine similarity + PostgreSQL `tsvector`/GIN ranks using configurable weighted Reciprocal Rank Fusion (RRF) with XSS-safe highlighted snippets and structured filters.
- **Versioned Manual Corrections & Live Observability:** FastAPI `/api/v1` API with dual `X-API-Key` / JWT auth, Swagger UI & ReDoc, Redis-backed rate limiting, `X-Request-ID` envelope errors, live SSE progress/log streaming, Celery dead-letter queue (`docintel:dead_letter`), and a React + TypeScript UI featuring split-view document/file preview, inline PATCH revalidation, hybrid search, and a full **Developer / Inspector** console.

---

## Architecture & Database Diagrams

![System Architecture](docs/images/architecture.svg)

![Database ER Diagram](docs/images/database_er.svg)

```mermaid
flowchart TD
    UI["React + TS UI (Vite / Nginx :5173)"] -->|"Multipart Upload / REST / SSE (/api/v1)"| API["FastAPI API (:8000)"]
    CLI["Scripts / Postman / Swagger UI (:8000/docs)"] -->|"X-API-Key or Bearer JWT"| API

    API -->|"Validate + Hash + Save"| Store["UPLOAD_DIR (/data/uploads)"]
    API -->|"Insert Document + Enqueue Job"| Redis["Redis (:6379) Broker & Rate Limiter"]
    API -->|"Keyword / Semantic / Hybrid Query"| DB[("PostgreSQL 16 + pgvector (:5432)")]

    Redis --> Worker["Celery Worker (documents.process / documents.embed)"]
    Worker --> Router["Magic-Byte File Router"]

    Router -->|PDF| PDF["PyMuPDF Digital + Per-Page OCR Fallback"]
    Router -->|"PNG/JPG/TIFF"| IMG["OpenCV Preprocess + Tesseract OCR"]
    Router -->|"XLSX/XLS/CSV"| SHEET["All-Sheet Header/Merged/CSV Parser"]

    PDF & IMG & SHEET --> Extract["Heuristics-First / Multi-Invoice LLM (Gemini)"]
    Extract --> Guard["Locale Post-Processing & Hallucination Guard"]
    Guard --> Validate["Decimal Rules Engine & Cross-Doc Reconciliation"]

    Validate --> DB
    Worker -->|"Post-Extraction Chunk + Embed (MiniLM-L6-v2)"| DB
    Worker -->|"Retry Exhausted"| DLQ["Redis Dead-Letter Queue + processing_history"]

    Adminer["Adminer (:8080)"] -.-> DB
    Flower["Flower (:5555)"] -.-> Redis
    RI["RedisInsight (:5540)"] -.-> Redis
```

Detailed architectural notes and schema diagrams live in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DATABASE.md](docs/DATABASE.md).

---

## Technology Choices & Trade-Offs

| Layer | Chosen Stack | Rationale & Trade-Off |
|---|---|---|
| **Web API** | FastAPI + Pydantic v2 + ASGI middleware | Native OpenAPI/Swagger generation, strict typed contracts, async SSE streaming, early `MaxBodySizeMiddleware` enforcement before spooling uploads. |
| **Primary DB & Vectors** | PostgreSQL 16 + `pgvector` (`HNSW` + `GIN` `tsvector`) + SQLAlchemy 2 + Alembic | Single ACID datastore for relational metadata, `NUMERIC(18,4)` accounting math, full-text search, and vector similarity without cross-system sync bugs. Trade-off: massive multi-hundred-million vector scale would later motivate splitting vectors into a dedicated vector DB. |
| **Background Queue** | Celery + Redis | Reliable `acks_late`, exponential backoff retries, task time limits, `max_tasks_per_child` worker recycling to bound native C/PyTorch memory, Flower monitoring, and explicit dead-letter tracking. Trade-off: simpler in-process `BackgroundTasks` lose jobs on container restarts. |
| **PDF & OCR** | PyMuPDF (`fitz`) + OpenCV (`headless`) + Tesseract OCR | PyMuPDF gives streaming batched digital extraction (`O(batch_size)` memory); OpenCV + Tesseract run offline with zero per-page OCR API cost. Trade-off: classical Tesseract struggles more on inverted dark-banner typography and multi-column reading order than hosted VLM OCR models. |
| **Embeddings** | Local `sentence-transformers/all-MiniLM-L6-v2` (384-dim CPU) | Zero external embedding API cost, consistent 384-dim schema, cached in a persistent `/models` Docker volume. Trade-off: adds ~`sentence-transformers`/CPU `torch` footprint to image size and CPU latency during large initial indexing bursts. |
| **LLM Extraction** | Swappable `LLMProvider` (default Gemini `gemini-3.5-flash-lite`) + heuristic spreadsheet extractor | Deterministic spreadsheet mapping solves clean Excel/CSV invoices in milliseconds with zero tokens; schema-constrained Gemini handles unstructured PDFs/scans while `PROMPTS.md` + hallucination guard prevent silent guessing. |
| **Frontend** | React 18 + Vite + TypeScript + TanStack Query + Tailwind CSS | Fast static Nginx bundle, typed `/api/v1` client, XHR upload progress, streaming SSE stage logs, inline split-view PDF/image preview, and built-in Developer / Inspector console. |

---

## Setup

### Option A: Docker Compose (Recommended)

1. Configure environment variables:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` before starting and set strong secrets plus your Gemini API key:
   - `JWT_SECRET_KEY` (at least `32` chars; non-placeholder)
   - `AUTH_BOOTSTRAP_ADMIN_PASSWORD` (at least `12` chars)
   - `API_KEY` (optional static `X-API-Key` credential for scripts/Swagger)
   - `GEMINI_API_KEY` (from Google AI Studio / Vertex Express; set `GEMINI_USE_VERTEXAI=true` only for Vertex Express keys)

2. Boot the stack (includes PostgreSQL 16 + `pgvector`, Redis, automatic `alembic upgrade head` migration service, API, Celery worker, Nginx + React frontend):
   ```bash
   make up
   ```
   Or include the optional inspection UIs (**Adminer**, **Flower**, **RedisInsight**):
   ```bash
   make dev-up
   ```

3. Verify the stack & run sample smoke tests (run `make smoke-test` before `make seed`, or after `make reset-db` so prior seeded invoices do not flag clean samples as duplicates):
   ```bash
   make llm-check
   make smoke-test
   make seed WAIT=1   # Persist the 15 showcase files for UI & SQL exploration
   ```

4. Useful lifecycle commands:
   ```bash
   make logs      # Tail logs across running services
   make down      # Stop stack and remove containers
   make psql      # Open interactive psql shell in Postgres container
   make migrate   # Re-run one-shot Alembic migration container
   make reset-db  # Reset schema, re-run migrations, and re-bootstrap admin
   ```

### Option B: Local Development (Without Docker for API/Worker/Frontend)

Ensure **PostgreSQL 16 + `pgvector`**, **Redis 7**, and **Tesseract OCR** (`brew install tesseract` on macOS or `apt-get install tesseract-ocr` on Debian/Ubuntu) are installed locally, and copy/update `.env` with `localhost` hosts (`DATABASE_URL`, `REDIS_URL`, `UPLOAD_DIR=./tmp/uploads`).

1. **Backend & Worker:**
   ```bash
   cd backend
   python3.11 -m venv .venv
   .venv/bin/pip install -e ".[dev]"
   .venv/bin/alembic upgrade head

   # Terminal 1 — FastAPI API
   .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

   # Terminal 2 — Celery worker
   .venv/bin/celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
   ```

2. **Frontend (Terminal 3):**
   ```bash
   cd frontend
   npm ci
   npm run dev
   ```
   Vite serves on `http://localhost:5173` and proxies `/api/*` to `http://localhost:8000` (`VITE_API_PROXY_TARGET`).

---

## Environment Variables

Every threshold, DPI, batch size, toggle, tolerance, confidence cutoff, weight, concurrency setting, and secret lives in [config.py](file:///Users/kjnik/Downloads/AI-engineer-task/backend/app/core/config.py) (`Settings`) and [.env.example](.env.example).

| Group | Key Variables | Default Highlights |
|---|---|---|
| **Auth & Rate Limits** | `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `API_KEY`, `AUTH_BOOTSTRAP_ADMIN_*`, `RATE_LIMIT_*_PER_MINUTE` | Requests `60/m`, uploads `20/m`, login `10/m`, search `30/m`, SSE `30/m` |
| **Database & Pooling** | `DATABASE_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS` | Pool `10`, overflow `20`, timeout `30s`, recycle `1800s` |
| **Redis & Celery** | `REDIS_URL`, `REDIS_MAX_CONNECTIONS`, `CELERY_WORKER_CONCURRENCY`, `CELERY_WORKER_PREFETCH_MULTIPLIER`, `CELERY_WORKER_MAX_TASKS_PER_CHILD`, `CELERY_MAX_RETRIES`, `CELERY_DEAD_LETTER_QUEUE` | Concurrency `2`, prefetch `1`, max tasks/child `50`, retries `3`, DLQ `docintel:dead_letter` |
| **Uploads & Abuse Guards** | `UPLOAD_DIR`, `MAX_UPLOAD_SIZE_MB`, `UPLOAD_MULTIPART_OVERHEAD_BYTES`, `MAX_UPLOAD_FILES_PER_REQUEST`, `ALLOWED_MIME_TYPES`, `SPREADSHEET_MAX_UNCOMPRESSED_MB`, `SPREADSHEET_MAX_COMPRESSION_RATIO` | Max file `100 MB`, max files/req `20`, XLSX zip-bomb caps `100 MB` / `100x` |
| **PDF, OCR & Spreadsheets** | `PDF_PAGE_BATCH_SIZE`, `PDF_MIN_DIGITAL_TEXT_CHARS_PER_PAGE`, `OCR_DPI`, `OCR_LANGUAGE`, `OCR_*_ENABLED` (grayscale, upscale, denoise, deskew, adaptive_threshold), `SPREADSHEET_*`, `CSV_MIN_PRINTABLE_RATIO` | Batch `20` pages, `300 DPI`, `eng`, all 5 OpenCV steps enabled |
| **LLM & Extraction** | `LLM_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_INPUT_CHARS`, `EXTRACTION_MULTI_INVOICE_ENABLED`, `EXTRACTION_SPREADSHEET_HEURISTICS_ENABLED` | `gemini` / `gemini-3.5-flash-lite`, timeout `60s`, retries `3` |
| **Validation** | `EXTRACTION_CONFIDENCE_CUTOFF`, `EXTRACTION_LOW_CONFIDENCE_WARNING`, `VALIDATION_AMOUNT_TOLERANCE`, `VALIDATION_TAX_RATE_MIN`/`MAX`, `VALIDATION_REQUIRED_FIELDS`, `VALIDATION_SOURCE_GROUNDING_ENABLED` | Cutoff `0.70`, tolerance `0.02`, tax `0.00–0.35`, required `invoice_number,invoice_date,supplier_name,total` |
| **Embeddings & Search** | `EMBEDDING_MODEL_NAME`, `EMBEDDING_DIMENSION`, `CHUNK_SIZE_CHARS`, `CHUNK_OVERLAP_CHARS`, `SEARCH_SEMANTIC_WEIGHT`, `SEARCH_KEYWORD_WEIGHT`, `SEARCH_RRF_K`, `PGVECTOR_HNSW_*` | `all-MiniLM-L6-v2` (`384`), weights `0.7 / 0.3`, RRF `k=60` |

- Full per-variable catalog (`Setting`, `Default`, `Purpose`, `Where Used`): see [docs/CONFIGURATION.md](docs/CONFIGURATION.md).
- Verify dynamic `.env` reloads change runtime behavior across process restarts (and restore `.env` cleanly):
  ```bash
  backend/.venv/bin/python scripts/prove_dynamic_config.py
  ```

---

## Running Tests, Evaluation, Seed & Smoke-Test

| Task | Command | Notes |
|---|---|---|
| **Full test suite (backend + frontend)** | `make test` | Runs backend `pytest`, `ruff check`, `mypy app`, and frontend `typecheck`, `vitest run`, `vite build` |
| **Backend unit suite + coverage** | `cd backend && .venv/bin/pytest --cov=app --cov-report=term-missing -q` | Current observed unit baseline: `293 passed, 72 skipped` (`83%` statement coverage; integration skipped when DB/Docker stopped) |
| **Backend Postgres integration tests** | `make test-integration` | Runs `pytest -m integration` (72 tests) against `TEST_DATABASE_URL` in `.env` |
| **Frontend suite only** | `make test-frontend` | Runs `tsc -b --noEmit`, `vitest run` (`7/7` tests), `vite build` |
| **Dependency security audits** | `cd backend && .venv/bin/pip-audit --skip-editable && cd ../frontend && npm audit` | Verified `0` known backend and `0` npm vulnerabilities |
| **Generate 15 showcase `/samples` files** | `make samples` | Generates clean/scanned/noisy/blurry/multi-sheet XLSX/BIFF8 XLS/CSV/corrupted/encrypted/math-error/duplicate/cross-doc files into [samples/](samples/README.md) |
| **Seed API with `/samples`** | `make seed WAIT=1` | Uploads all 15 `/samples` strictly through `POST /api/v1/documents` (or inside the `api` container if host lacks `httpx`) and awaits completion |
| **Live stack smoke-test** | `make smoke-test` | Verifies `/health`, JWT auth, uploads all `/samples` (expecting no pre-seeded duplicates—run before `make seed` or after `make reset-db`), cleans up its own uploads, and prints `PASS/FAIL` table |
| **Generate 150-doc benchmark dataset** | `make eval-dataset` | Generates 150 synthetic documents + `stress_1000_pages.pdf` + `ground_truth.json` in `evaluation/dataset/` |
| **Run full 150-doc + 1,000-page evaluation** | `make eval-run` | Writes [evaluation/results.json](evaluation/results.json) & auto-generates [EVALUATION_REPORT.md](EVALUATION_REPORT.md) (`--render-only` re-renders purely from JSON) |
| **Run API-based legacy 23-doc eval** | `make eval` (or `SKIP_LARGE=1 make eval`) | Evaluates against a running API via HTTP |

Latest benchmark highlights ([EVALUATION_REPORT.md](EVALUATION_REPORT.md), `gemini-3.5-flash-lite`, `150` core docs + `1,000`-page stress PDF): `137/150` expected outcomes passed (`0.9133`), `0` unexpected runtime failures, `0.9631` exact field accuracy (`0.9663` tolerance), `0.0` absent-field hallucination rate (`0/6`), `1.0` line-item F1 (`774/0/0`), `1.0` injected validation rule recall, and `1,000` pages processed in `3.485 s` (`286.94 pages/s`, `1.98 MiB` peak Python heap).

---

## Using Swagger, Adminer, Flower & the Inspector Page

| Tool | URL | Credentials / Purpose |
|---|---|---|
| **Swagger UI** | `http://localhost:8000/docs` | Click **Authorize** (`BearerAuth` from `POST /api/v1/auth/token`, or `ApiKeyAuth` matching `API_KEY` in `.env`). Every endpoint documents request/response schemas and uniform error envelopes. ReDoc is at `http://localhost:8000/redoc`, and a ready-to-import collection lives at [docs/api-collection.json](docs/api-collection.json). |
| **Adminer** *(dev profile)* | `http://localhost:8080` | Preconfigured server `postgres` (`postgres:5432`). Sign in with `POSTGRES_USER` (`docintel`), `POSTGRES_PASSWORD` from `.env`, and database `docintel` to browse `documents`, `document_pages`, `extractions`, `validation_issues`, `processing_history`, and `embeddings`. |
| **Flower** *(dev profile)* | `http://localhost:5555` | Monitor online Celery workers, concurrency, `documents.process` / `documents.embed` execution durations, retries, and failures. |
| **RedisInsight** *(dev profile)* | `http://localhost:5540` | Inspect Redis keyspaces (`rate_limit:*`), pending `celery` queue depth, and the dead-letter list `docintel:dead_letter`. |
| **Developer / Inspector Page** | `http://localhost:5173` -> **Developer / Inspector** | Built directly into the frontend nav ([InspectorPage.tsx](frontend/src/components/InspectorPage.tsx)): live 4-way **System Status** panel (API, PostgreSQL/pgvector, Redis, Celery workers, queue stats, LLM probe), per-document **Stage Timeline** (durations, attempts, errors), **Raw View Tabs** (per-page text/method/OCR confidence, redacted LLM prompt & response, JSON, validation rule codes), **Live SSE Log Stream**, and non-secret **Runtime Config** viewer from `GET /api/v1/config`. |

---

## API Examples (`curl`)

Set base environment variables (or see [docs/API_CURL_EXAMPLES.md](docs/API_CURL_EXAMPLES.md) for all endpoints including failure cases):

```bash
export BASE_URL="http://localhost:8000"
export API_KEY="your-configured-api-key"
```

### 1. Authenticate & Check Caller
```bash
TOKEN=$(curl -fsS -X POST "${BASE_URL}/api/v1/auth/token" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=admin" \
  --data-urlencode "password=change-me-admin-password" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['access_token'])")

curl -sS -H "Authorization: Bearer ${TOKEN}" "${BASE_URL}/api/v1/auth/me"
```

### 2. Upload Documents, Poll Status & Stream Live SSE Progress
```bash
curl -sS -X POST "${BASE_URL}/api/v1/documents" \
  -H "X-API-Key: ${API_KEY}" \
  -H "X-Request-ID: demo-upload-01" \
  -F "files=@samples/01_clean_digital_invoice.pdf" \
  -F "files=@samples/11_math_error_invoice.pdf"

export DOC_ID="<uuid-from-upload>"
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}"
curl -N  -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}/events"
```

### 3. Inspect Result, History, Apply Manual Correction & Reprocess
```bash
# Extraction + validation issues + paginated page text
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}/result"

# Full stage-by-stage timeline
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}/history"

# Apply versioned manual correction & instant revalidation
curl -sS -X PATCH "${BASE_URL}/api/v1/documents/${DOC_ID}/result" \
  -H "X-API-Key: ${API_KEY}" \
  -H "Content-Type: application/json" \
  -d '{"total":"119.00","correction_note":"Verified total against signed PDF"}'

# Reprocess one document or all failed documents
curl -sS -X POST -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/${DOC_ID}/reprocess"
curl -sS -X POST -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/documents/reprocess-failed?limit=100"
```

### 4. Filtered List, Hybrid Search & System Health/Metrics
```bash
curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/documents?status=needs_review&limit=20&offset=0"

curl -sS -H "X-API-Key: ${API_KEY}" \
  "${BASE_URL}/api/v1/search?q=electricity+bill&mode=hybrid&top_k=5"

curl -sS "${BASE_URL}/api/v1/health"
curl -sS -H "X-API-Key: ${API_KEY}" "${BASE_URL}/api/v1/metrics"
```

---

## Screenshots (Placeholders)

Capture PNG screenshots into `docs/screenshots/` once running `make dev-up`:

| View | Screenshot Placeholder | What It Shows |
|---|---|---|
| **Multi-File Upload** | `![Upload Page](docs/screenshots/01-upload.png)` | Drag-and-drop dropzone, pre-upload file validation, per-file upload progress bars, and immediate job UUID links. |
| **Live Dashboard** | `![Dashboard](docs/screenshots/02-dashboard.png)` | Document list with status/supplier/date/total filters, pagination, live SSE status badges, and one-click failed-job reprocessing. |
| **Split-View Document Detail** | `![Document Detail](docs/screenshots/03-document-detail.png)` | Original PDF/image/spreadsheet preview (`/api/v1/documents/{id}/file`) paired with field confidence badges, validation issues linked to fields, line-items table, and inline `PATCH` edit mode. |
| **Hybrid Search** | `![Hybrid Search](docs/screenshots/04-hybrid-search.png)` | `keyword` / `semantic` / `hybrid` mode toggle, structured filters, RRF/component ranks, and `<mark>` highlighted snippets. |
| **Developer / Inspector** | `![Inspector](docs/screenshots/05-inspector.png)` | Live 4-way service health, processing timeline, raw page OCR text & redacted prompt/output tabs, SSE event stream, and `/api/v1/config` viewer. |

---

## Honest Known Limitations

1. **Inverted Contrast Banners in OCR (`total` exact accuracy `0.8205` in eval):** Classical OpenCV Gaussian adaptive thresholding + Tesseract OCR drops white-text-on-dark-background `Total Due` banners (observed in `modern_accent` scanned/noisy benchmark renders), causing the extractor to return `total: null` (`MISSING_REQUIRED_FIELD`) rather than computing `subtotal + tax`.
2. **Multi-Column Reading-Order Shifts in Raw OCR CER (`mean 0.3438`):** Tesseract reads side-by-side supplier/metadata columns row-by-row rather than block-by-block, inflating character-level Levenshtein CER (`~0.61–0.68`) on two-column layouts even when word accuracy and downstream structured extraction succeed (`1.0` F1 on line items).
3. **Conservative Ambiguous Date Nulling (`invoice_date` `0.9231`):** Strict prompt Rule 5 directs the model to return `null` on ambiguous slash dates (`04/09/2026`), routing clean numeric-date invoices to `needs_review` for human confirmation rather than guessing DD/MM vs MM/DD.
4. **Local Shared Volume Storage (`UPLOAD_DIR`):** API and Celery worker containers currently share a single Docker volume (`uploads_data`) via `UPLOAD_DIR`. Running workers across separate physical hosts requires a networked or object store.
5. **CPU-Bound OCR & Local Embedding Latency:** Rasterizing PDFs at `300 DPI`, running OpenCV denoising + Tesseract, and encoding chunks on CPU `torch` takes `~6–19 s/page` on scans, while large unpaced Gemini bursts hit free-tier HTTP `429` limits (`evaluation/run_evaluation.py` mitigates this via `--concurrency 2 --min-interval 2.5`).

---

## Future Improvements

1. **Horizontal Workers & Queue Routing:** Split Celery queues into `fast_digital` (digital PDFs, spreadsheets, embeddings) and `heavy_ocr` (Tesseract/OpenCV), autoscale worker replicas from Redis queue depth (`LLEN`) with KEDA, and preserve `worker_max_tasks_per_child` memory bounds.
2. **S3-Compatible Object Storage:** Extract a `StorageBackend` protocol in [storage.py](backend/app/ingestion/storage.py) supporting S3/MinIO/GCS with multipart streaming uploads and short-lived presigned preview URLs so API and worker nodes become completely stateless.
3. **Database Table Partitioning:** Partition high-append tables (`processing_history`, `document_pages`, and `embeddings`) by month (`RANGE (created_at)`) or tenant key so vacuum/index sizes stay predictable as millions of pages accumulate.
4. **Dedicated Vector Database:** Swap [embeddings.py](backend/app/repositories/embeddings.py) behind its repository boundary to Qdrant, Weaviate, or Milvus when embedding counts outgrow PostgreSQL RAM-resident `pgvector` HNSW indexes, while retaining PostgreSQL as the system of record for financial metadata and FTS.

---

## Documentation Index

- [Final Submission Checklist](SUBMISSION_CHECKLIST.md) & [Submission Email Draft](docs/SUBMISSION_EMAIL.md)
- [Architecture & Design Decisions](docs/ARCHITECTURE.md) ([SVG](docs/images/architecture.svg))
- [Database Schema & ER Diagram](docs/DATABASE.md) ([SVG](docs/images/database_er.svg))
- [Processing Pipelines & Thresholds](docs/PIPELINES.md)
- [Deployment Guide (Vercel + Render / Railway)](docs/DEPLOYMENT.md) & [Deployed QA Report](docs/DEPLOYED_QA_REPORT.md)
- [Automated Test Results](docs/TEST_RESULTS.md) & [Raw Pytest Output](docs/TEST_RESULTS.txt)
- [Security Architecture & Audits](docs/SECURITY.md)
- [Walkthrough Script & Preflight](docs/WALKTHROUGH_SCRIPT.md)
- [Extraction Prompts & Design Rationale](PROMPTS.md)
- [Configuration Catalog (`Settings` & `.env`)](docs/CONFIGURATION.md)
- [Developer & Inspection Guide](docs/DEV_GUIDE.md)
- [API Curl Examples](docs/API_CURL_EXAMPLES.md) & [Postman/Bruno Collection](docs/api-collection.json)
- [Evaluation Report (`results.json` Generated)](evaluation/EVALUATION_REPORT.md) & [Evaluation Usage](evaluation/README.md)
- [Showcase Sample Corpus Matrix](samples/README.md)
- [Agent Rules](AGENT_RULES.md) & [AI-Assisted Development Log](AI_USAGE.md)

---

## Repository Structure

```text
.
├── .github/workflows/ci.yml      # GitHub Actions CI (ruff, mypy, pytest, frontend build)
├── .env.example                  # Documented config template (no secrets)
├── LICENSE                       # MIT License
├── Makefile                      # One-command dev, test, lint, seed, eval targets
├── README.md                     # Project overview, setup, benchmarks, architecture
├── AGENT_RULES.md                # Engineering constitution & honesty contract
├── AI_USAGE.md                   # Transparent AI-assisted development log
├── PROMPTS.md                    # Runtime LLM prompt & anti-hallucination rationale
├── SUBMISSION_CHECKLIST.md       # Complete deliverable verification matrix
├── docker-compose.yml            # Full local stack (Postgres+pgvector, Redis, API, Worker, UI)
├── render.yaml                   # Render blueprint for split backend deployment
├── vercel.json                   # Vercel Services routing (frontend SPA + backend container)
├── backend/
│   ├── alembic/versions/         # Migrations 0001..0005 (users, owner_id, document_files, pgvector)
│   ├── app/
│   │   ├── api/                  # FastAPI v1 routes (auth/register/token, documents, search, SSE)
│   │   ├── core/                 # Typed Settings, structured logging, secret redaction
│   │   ├── db/models/            # SQLAlchemy 2 ORM models (8 tables)
│   │   ├── extraction/           # GeminiProvider, prompts, hallucination guard, spreadsheet heuristics
│   │   ├── ingestion/            # Magic-byte detection, filename sanitization, streaming save
│   │   ├── pipeline/             # Stage runner & processing_history audit recorder
│   │   ├── pipelines/            # PDF batched, OpenCV/Tesseract OCR, XLSX/XLS/CSV parsers
│   │   ├── processing/           # Chunking & local MiniLM-L6-v2 embedder
│   │   ├── repositories/         # Parameterized SQLAlchemy repositories
│   │   ├── search/               # Weighted RRF hybrid search & XSS-safe snippets
│   │   ├── security/             # Bcrypt, JWT, rate limiting, admin bootstrap
│   │   ├── validation/           # Decimal accounting & cross-document reconciliation rules
│   │   └── worker/               # Celery app, retry/backoff tasks, dead-letter queue
│   └── tests/                    # Unit & integration test suites
├── frontend/
│   └── src/
│       ├── api/                  # Typed /api/v1 client (auth, register, documents, search, SSE)
│       └── components/           # LoginView (Sign In/Sign Up), Upload, Dashboard, Detail, Search, Inspector
├── evaluation/
│   ├── dataset/                  # Ground-truth dataset (gitignored binaries; generator included)
│   ├── run_evaluation.py         # Real-pipeline + real-LLM evaluator
│   ├── results.json              # Machine-readable evaluation run metrics
│   └── EVALUATION_REPORT.md      # Script-generated benchmark report
├── docs/                         # Architecture, DB, Pipelines, Deployment, Security, QA, Walkthrough
├── samples/                      # Showcase test invoices (PDF, scan, JPG, PNG, TIFF, XLSX, XLS, CSV)
└── scripts/                      # Seed, smoke test, and demo helpers
```

---

## License

This project is licensed under the [MIT License](LICENSE).
