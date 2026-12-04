# AI Usage Log

This document transparently discloses AI-assisted engineering during the development of the **AI-Powered Document Intelligence System** (per `AGENT_RULES.md`). Every prompt sent to the AI coding assistant (Google Antigravity / Gemini), human oversight decisions, real bugs caught during testing, and the exact verified outputs produced are logged below.

> **Verification & Honesty Principle:** All code, tests, benchmark numbers, security fixes, and command outputs reported in this repository were executed locally against real code, live Gemini API calls (when configured), and Docker/PostgreSQL/Redis runs—never fabricated or rounded up.

## Key Milestone Prompts Index

| # | Milestone / Focus Area | Primary Deliverables |
|---|---|---|
| 1 | Rules & Workspace Contract | `AGENT_RULES.md`, zero-fabrication & dynamic-config standards |
| 2 | Monorepo & Docker Compose Foundation | `docker-compose.yml` (8 services + dev profile), `Makefile`, `backend/`, `frontend/`, `docs/` |
| 3 | Architectural Trade-Off Review | Plain-English explanation of stack, schema, and bounded-memory choices |
| 4 | ORM Schema & Alembic `0001` | 6 PostgreSQL+pgvector tables, `NUMERIC(18,4)` money, secret redaction, 51 DB integration tests |
| 5 | End-to-End Ingestion, OCR, LLM, Auth & Docker Boot | Celery worker, PyMuPDF/OpenCV/Tesseract, `GeminiProvider`, JWT + Redis rate limit, initial eval & Docker health |
| 6 | Dedicated `backend/app/pipelines/` | Magic-byte router, sparse/garbled per-page OCR fallback, multi-frame TIFF, XLSX/XLS/CSV normalizer |
| 7 | Live Gemini Structured Output & React UI | Fixed `response_json_schema` compatibility, `gemini-3.5-flash-lite`, interactive React UI, live eval (`23/23`) |
| 8 | Dedicated `backend/app/extraction/` | Multi-invoice boundary splitting, JSON repair retries, locale Decimal parsing, hallucination guard, spreadsheet heuristics |
| 9 | Class-Based Validation Engine (`backend/app/validation/`) | 13 Decimal rules incl. duplicates & PDF/Excel/CSV cross-doc reconciliation |
| 10 | Live Stack Rebuild & Integration Re-Run | Fixed chunking truncation propagation, `72` Postgres integration tests passed |
| 11 | `/api/v1` REST API, SSE & OpenAPI DX | Dual JWT/API-Key auth, Swagger/ReDoc, Postman/Bruno collection, SSE stream, dead-letter queue, `API_CURL_EXAMPLES.md` |
| 12 | Weighted RRF Hybrid Search & Async Embeddings | PostgreSQL FTS + `pgvector` HNSW fusion, `<mark>` snippets, `documents.embed` Celery task, `"electricity bill"` relevance tests |
| 13 | Full React + TypeScript UI + File Preview | Split-view preview (`GET /api/v1/documents/{id}/file`), PATCH edit flow, hybrid search UI, Developer/Inspector console |
| 14 | `/samples` Corpus, API `seed` & `smoke-test` | 15 real showcase files (`BIFF8 .xls`, multi-sheet `.xlsx`, math error, duplicate, cross-doc), PASS/FAIL table |
| 15 | `/evaluation` 150-Doc + 1,000-Page Benchmark | Faker+ReportLab dataset, SROIE/CORD loaders, paced live Gemini eval -> `results.json` & `EVALUATION_REPORT.md` |
| 16 | Coverage, GitHub CI, Dynamic Config & Security/Perf Audit | `83%` unit coverage (`293 passed`), `.github/workflows/ci.yml`, `CONFIGURATION.md`, 5-setting `.env` proof, 0 CVEs (`pip-audit`/`npm audit`), zip-bomb/SQL-LIKE/N+1/index/pool fixes |
| 17 | Final Documentation (`README.md`, `PROMPTS.md`, `AI_USAGE.md`) | Complete README with Mermaid architecture, setup/tools/curl guides, limitations, roadmap, verified commands & prompt rationale |
| 18 | Hiring-Panel Audit & Fresh-Developer Live E2E Walkthrough | Fixed Node 22/Nginx SSE/container mounts/stale docs/migration test `0003`, booted full 8-service stack (`make dev-up`), verified `make smoke-test` (`15/15 PASS`), `make seed`, Swagger/Adminer/Flower/Frontend in Chrome & full SQL trace |

---

## Entry 1 — Project Constitution & Rules Setup
- **Date:** 2026-12-04
- **Prompt Summary:** Defined role, fixed technology stack (FastAPI, SQLAlchemy 2 + Alembic, Celery + Redis, PostgreSQL 16 + pgvector, PyMuPDF + Tesseract/OpenCV, pandas/openpyxl/xlrd, swappable Gemini LLM provider, local `sentence-transformers`, React + Vite + TS + TanStack Query + Tailwind, Docker Compose), 9 core rules, and 4 dynamic/transparency rules.
- **Outcome:** Inspected workspace (`/Users/kjnik/Downloads/AI-engineer-task`, initially empty), confirmed adherence to all 13 rules, and awaited Task 1 instructions without prematurely scaffolding files.

---

## Entry 2 — Task 1: Monorepo Scaffold, Docker Compose, Makefile, and Architecture/DB/Dev Docs
- **Date:** 2026-12-04
- **Prompt Summary:** Read `AGENT_RULES.md` and create the monorepo (`/backend`, `/frontend`, `/evaluation`, `/docs`, `/samples`, `docker-compose.yml`, `.env.example`, `.gitignore`, `Makefile`) with core Docker Compose services (`api`, `worker`, `redis`, `postgres` with pgvector exposed on `localhost:5432`, `frontend`), `dev` profile services (`adminer` preconfigured for Postgres, `flower`, `redisinsight`), Makefile targets (`up`, `dev-up`, `down`, `logs`, `psql`, `reset-db`, `seed`, `smoke-test`, `test`, `eval`), and docs (`ARCHITECTURE.md`, `DATABASE.md`, `DEV_GUIDE.md`). No feature code yet; healthy empty services with `/health` and dev inspection tools.
- **Outcome:**
  - Persisted the Turn 1 rules into `AGENT_RULES.md` (since the file did not yet exist in the workspace).
  - Created root monorepo structure: `/backend`, `/frontend`, `/evaluation`, `/samples`, `/docs`, `/infra`, `/scripts`, `.gitignore`, `.env.example`, `docker-compose.yml`, `Makefile`, `README.md`, and `AI_USAGE.md`.
  - Created minimal typed backend skeleton (`Settings`, `structlog` with content-redaction processor, SQLAlchemy 2 session + DB/pgvector health check, Celery app + diagnostic ping task, FastAPI `/health` + `/health/live`, Alembic scaffold, Dockerfile) with pytest suite.
  - Created minimal frontend skeleton (React + Vite + TypeScript + TanStack Query + Tailwind CSS displaying real `/health` status, Nginx Dockerfile) with Vitest tests and production build verification.
  - Authored `docs/ARCHITECTURE.md` (Mermaid pipeline diagram + technology trade-offs), `docs/DATABASE.md` (Mermaid ER diagram + 6-table PostgreSQL/pgvector schema), and `docs/DEV_GUIDE.md` (service URLs/ports, `.env` DB connection strings, 10 ready-to-copy inspection SQL queries).
  - Executed real verification runs via `make test`: backend `pytest` (17/17 passed), `ruff check` (0 errors), `mypy --strict` (0 issues across 12 source files), frontend `tsc -b --noEmit` (0 errors), `vitest run` (2/2 passed), `vite build` (built in 408ms), and `bash -n scripts/smoke_test.sh` (passed). Documented honestly that `docker` CLI is not installed in this local environment, so live `docker compose up` / `make dev-up` / `make smoke-test` runtime verification must be run on a machine with Docker installed.

---

## Entry 3 — Phase 1 Plain-English Recap & Key Design Decisions
- **Date:** 2026-12-04
- **Prompt Summary:** Requested a plain-language explanation of what was built in Phase 1 and the 3 hardest design decisions with rationale.
- **Outcome:** Provided a non-jargon walkthrough of the Phase 1 foundation and detailed the 3 primary architectural trade-offs (unified PostgreSQL + pgvector vs. separate datastores, hybrid JSONB + promoted columns for honest extraction + fast SQL queries, and bounded-memory page batching + Celery durability vs. simple in-memory processing).

---

## Entry 4 — Task 2: SQLAlchemy Models, Alembic Migration, Repository Layer
- **Date:** 2026-12-04
- **Prompt Summary:** Design and implement SQLAlchemy models + Alembic migration for `documents`, `document_pages`, `extractions`, `validation_issues`, `processing_history`, `embeddings`; indexes on sha256, status, invoice_number, supplier_name, invoice_date, GIN on tsvector, HNSW on vector; NUMERIC/Decimal for money; repository functions and tests; redact secrets from `raw_llm_prompt`.
- **Environment decision (asked user):** Docker/Postgres not installed. User approved installing `postgresql@16` + `pgvector` via Homebrew and running a throwaway cluster on port 55432 in the scratch dir. The Homebrew pgvector bottle only ships for PG 18/19, so pgvector v0.8.1 was built from source against PG16 to keep parity with `pgvector/pgvector:pg16`.
- **Outcome:**
  - Models in `backend/app/db/models/` (VARCHAR+CHECK enums, NUMERIC(18,4) money, generated tsvector columns, `lazy="raise"` collections, DB-level honesty CHECKs such as "ocr_confidence only for OCR pages" and "failed requires error").
  - Hand-written migration `0001_initial_schema` (+ `updated_at` trigger); schema-level knobs (embedding dim, FTS config, HNSW m/ef_construction) read from Settings.
  - `app/core/redaction.py` (exact-match configured secrets + credential patterns), `app/domain/money.py` (float rejection), `app/repositories/inputs.py` (persistence-boundary validation incl. "null fields need a reason"), six repository modules.
  - `migrate` one-shot Compose service, test DB init script, `make migrate` / `make test-integration`; DATABASE.md and DEV_GUIDE.md rewritten for the real schema.
  - **Bug caught by integration tests:** Alembic applied the naming convention on top of explicit CHECK names (`ck_documents_ck_documents_…`, some truncated+hashed). `compare_metadata` does not compare CHECK constraints, so a dedicated constraint-name test was added; fixed via `op.f()`.
  - **Real results:** 120 passed (69 unit + 51 integration against PG 16.16 + pgvector 0.8.1); without `TEST_DATABASE_URL`: 69 passed, 51 skipped. `ruff`: all checks passed; `mypy --strict`: no issues in 33 files. All 11 DEV_GUIDE SQL queries executed successfully against the migrated (empty) schema.

---

## Entry 5 — Task 3: Full Ingestion/OCR/LLM/Validation Pipeline, JWT Auth & Rate Limiting, Hybrid Search, Seed/Eval Harness, and Live Docker Boot
- **Date:** 2026-12-04
- **Prompt Summary:** Implement everything noted as remaining from Task 2: upload/OCR/spreadsheet/embedding/LLM/validation pipeline writing to DB tables, API endpoints with JWT auth and rate limiting, hybrid search ranking, `make seed` and `make eval` with a synthetic corpus, and boot/verify the real Docker stack.
- **Decisions confirmed with user:** Install Colima + Docker CLI/Compose + Tesseract via Homebrew and stop Colima afterwards; use JWT bearer auth; generate a clearly labeled synthetic corpus with ground truth under `samples/synthetic/`; user will supply `GEMINI_API_KEY` in `.env` separately (until then LLM fails honestly with `llm_not_configured`).
- **Outcome:**
  - **Ingestion & Security:** Content-based file-type detection (`app/ingestion/file_types.py`), filename sanitization (`filenames.py`), streamed size-capped UUID storage (`storage.py`), bcrypt+SHA-256 passwords (`app/security/passwords.py`), HS256 JWT tokens (`tokens.py`), Redis fixed-window rate limiting (`rate_limit.py`), body-size cap & access-log ASGI middleware (`app/api/middleware.py`), admin bootstrap (`bootstrap.py`), and `python -m app.cli create-user`.
  - **Processing, Extraction, Validation & Search:** OpenCV deskew/denoise + Tesseract OCR (`app/processing/ocr.py`), bounded-memory batched PyMuPDF + OCR fallback (`pdf.py`), multi-frame image OCR (`images.py`), pandas/openpyxl/xlrd spreadsheet parser (`spreadsheet.py`), page-scoped chunker (`chunking.py`), local `sentence-transformers` embedder (`embeddings.py`), swappable `LLMProvider` + `GeminiProvider` (`app/llm/`), honesty-enforcing `run_extraction` with exponential backoff (`app/extraction/llm_extraction.py`), 13 deterministic validation rules (`validation_rules.py`), `StageRecorder` + `DocumentPipeline` + Celery task `documents.process` (`app/pipeline/`, `app/worker/tasks.py`), and weighted min-max hybrid search (`app/search/hybrid.py`).
  - **API & Schema:** Migration `0002_users_and_chunk_pages` (`users` table + `embeddings.page_number`), full REST routers (`/auth/token`, `/auth/me`, `/documents`, `/documents/{id}`, `/pages`, `/extractions`, `/extractions/latest`, `/extractions/{version}`, `/validation-issues`, `PATCH /validation-issues/{id}`, `/history`, `/reprocess`, `/search`).
  - **Corpus, Seed, Eval & Docker:** Deterministic 23-document synthetic corpus (`evaluation/generate_corpus.py` -> `samples/synthetic/`), `scripts/seed.py`, `evaluation/run_eval.py`, `app/llm/check.py`, upgraded `scripts/smoke_test.sh`, `Makefile` (`samples`, `seed`, `eval`, `llm-check`, `reset-db`), and `backend/Dockerfile` with Tesseract, CPU-only torch, and pre-baked `all-MiniLM-L6-v2`.
  - **Real bugs caught & fixed during live Docker/eval runs:**
    1. Frontend clean Docker build failed (`TS2580: Cannot find name 'process'` in `vite.config.ts`, previously hidden by local `.tsbuildinfo`) -> added `@types/node` and `"types": ["node"]` in `tsconfig.node.json`.
    2. Three Compose services sharing `build: *backend-build` + `image: docintel-backend:local` raced on parallel export and exhausted low host disk -> built once on `migrate`, reused via `pull_policy: never` on `api`/`worker`.
    3. Celery 5.7 / Kombu 5.7 failed on live worker start with `VersionMismatch: Redis transport requires redis-py >= 6.1.0 (had 5.3.1)` -> updated `pyproject.toml` to `celery[redis]` + `redis>=6.1.0,<8.0.0`.
    4. `mher/flower:2.0` healthcheck returned 404 on `/alive` -> switched to `/healthcheck` (all 8 containers healthy).
    5. `httpx.Client` reuse in `scripts/common.py`, 429 rate-limit handling during sequential 23-doc `make eval`, PyMuPDF partial recovery of `corrupted.pdf`, and admin re-bootstrap after `make reset-db` -> all fixed and re-verified live.
  - **Real results:**
    - `make dev-up`: all 8 containers `(healthy)` (`postgres`, `redis`, `api`, `worker`, `frontend`, `adminer`, `flower`, `redisinsight`) + `migrate` exited 0 at head `0002_users_and_chunk_pages`.
    - `make smoke-test`: `ALL SMOKE CHECKS PASSED.`
    - `make test-integration` against live Docker Postgres: `72 passed` in `9.84s`.
    - Full `make test` (unit + integration + ruff + mypy + frontend): `220 passed` backend, `0` ruff errors, `0` mypy issues across 72 files, `2 passed` frontend + clean Vite build.
    - Live `make eval` (23 synthetic docs, without `GEMINI_API_KEY`): 23/23 upload outcomes correct, OCR CER `0.0000` across all 6 scanned PDFs/images, 1,000-page PDF extracted in `437 ms` and embedded in `4,940 ms` (`6.14 s` e2e), extraction reported honestly as `n/a (llm_not_configured)`, live hybrid search ranked the exact target invoice #1 (`score=0.93905`, `semantic=0.4818`, `keyword=0.2684`), and tightened `corrupted.pdf` verified live (`corrupted_file: PDF could not be opened (FileDataError)`). Stopped Docker stack and Colima cleanly afterwards.

---

## Entry 6 — Task 4: Dedicated `backend/app/pipelines/` Modules & Fixture Tests
- **Date:** 2026-12-04
- **Prompt Summary:** Implement `backend/app/pipelines/` (`file_router.py`, `pdf_pipeline.py`, `image_pipeline.py`, `spreadsheet_pipeline.py`) driven by `Settings`, supporting per-page digital-vs-OCR fallback (sparse/garbled), bounded-memory 1,000+ page batching with progress callbacks, toggleable OpenCV preprocessing (grayscale, denoise, deskew, adaptive threshold, upscale low-DPI), multi-frame TIFFs, all-sheet XLSX/XLS/CSV parsing (header-row detection, merged cells, empty rows, CSV encoding & delimiter detection, structured rows + text output), explicit typed failures, and fixture tests.
- **Outcome:**
  - Added typed pipeline thresholds, OpenCV toggles, and CSV/header knobs to `Settings` (`backend/app/core/config.py`) and `.env.example` (with odd-block-size and DPI bounds validation).
  - Created `backend/app/pipelines/`:
    - `file_router.py` (`detect_file_kind`, `route_file`, `RoutedFile`) for magic-byte routing and typed rejection.
    - `image_pipeline.py` (`preprocess_image`, `OcrEngine`, `process_image`, `iter_image_results`, `iter_image_page_batches`, `count_frames`) with toggleable grayscale, low-DPI upscaling, denoising, deskewing, adaptive thresholding, and multi-frame TIFF support.
    - `pdf_pipeline.py` (`open_pdf`, `is_text_sparse_or_garbled`, `iter_pdf_page_batches`, `process_pdf`, `PdfProgress`) with sparse/garbled per-page OCR fallback, bounded-memory page batching, PyMuPDF store shrinking, and batch progress callbacks.
    - `spreadsheet_pipeline.py` (`process_spreadsheet`, `iter_spreadsheet_pages`, `detect_csv_encoding`, `detect_csv_delimiter`, `detect_header_row`) supporting XLSX/XLS/CSV, all sheets, merged-cell propagation, empty-row skipping, header-row detection, and normalized `structured_rows` + text rendering.
  - Re-exported legacy `app/ingestion/file_types.py` and `app/processing/{ocr,images,pdf,spreadsheet}.py` from `app.pipelines.*` and wired `DocumentPipeline`, `storage.py`, and `worker/tasks.py` directly to `app.pipelines.*` (including `pdf_batch_processed` structured progress logging).
  - Added 14 fixture-driven tests in `backend/tests/test_pipelines.py` (corrupted PDF, password-protected PDF, mixed sparse/garbled PDF, 1,005-page bounded-memory PDF with progress callbacks, toggleable OpenCV steps, blurry low-DPI PNG OCR, 3-frame TIFF OCR, multi-sheet merged-cell XLSX, semicolon cp1252 CSV, and worker failure-safety checks).
  - Verified with `make test` (`pytest`, `ruff`, `mypy --strict`, and frontend `tsc`/`vitest`/`vite build`).

---

## Entry 7 — Live Gemini Structured Output Fix, Full Frontend UI & End-to-End Evaluation
- **Date:** 2026-12-04
- **Prompt Summary:** Configure the supplied `GEMINI_API_KEY` cleanly in gitignored `.env`, build the full React + Vite + TypeScript + TanStack Query + Tailwind frontend UI, rebuild the Docker stack with `backend/app/pipelines/` and the frontend UI, and run `make llm-check`, `make eval`, `make smoke-test`, and `make test-integration`.
- **Outcome:**
  - **Gemini API & Structured Output Fix:**
    - Diagnosed three live-API issues during `make llm-check`: (1) `GEMINI_USE_VERTEXAI="auto"` sending `AQ.*` keys to Vertex AI (`403 PERMISSION_DENIED`), (2) `gemini-2.5-flash` returning `404 NOT_FOUND` (deprecated for new users), and (3) `response_schema=LLMInvoice` failing with `400 INVALID_ARGUMENT` (`Unknown name "additional_properties"` because `LLMField`/`LLMLineItem`/`LLMInvoice` set `ConfigDict(extra="forbid")`).
    - Updated `Settings` (`backend/app/core/config.py`), `.env.example`, and gitignored `.env` to default `gemini_use_vertexai: bool = False` and `gemini_model: str = "gemini-3.5-flash-lite"`, updated `GeminiProvider.generate_json` (`backend/app/llm/gemini.py`) to pass `response_json_schema=schema.model_json_schema()` (preserving strict local `LLMInvoice.model_validate_json` validation), updated `backend/app/llm/check.py` and `backend/app/core/redaction.py` (added `AQ.*` key redaction), and added `backend/tests/test_gemini_provider.py`.
  - **Full Frontend UI (`/frontend`):**
    - Added runtime-configurable Vite polling/pagination/search defaults in `frontend/src/config.ts`, `frontend/Dockerfile`, `docker-compose.yml`, and `.env.example`.
    - Built typed API client (`frontend/src/api/`) and modular UI views (`frontend/src/components/` & `frontend/src/App.tsx`): live `/health` status pill, JWT login, drag-and-drop upload dropzone, filtered/paginated document list, tabbed document detail (extraction + inline manual correction editor creating versioned extractions, paginated page viewer, validation-issue review, processing-history timeline), and hybrid/semantic/keyword search with page citations, plus Vitest suites in `frontend/src/__tests__/`.
  - **Real Live Verification Results (all against the rebuilt 8-service Docker Compose stack):**
    - `make llm-check`: exited `0` (`provider=gemini model=gemini-3.5-flash-lite`, 49 models listed, `latency=4818ms`, `input_tokens=373`, `output_tokens=416`, `invoice_number='CHECK-001'`).
    - `make reset-db && make eval` (`evaluation/reports/eval_20261204T000221Z.md`, 23 synthetic documents):
      - Upload outcomes: `23/23` expected (`400 empty_file`, `415 unsupported_file_type`).
      - Final statuses: `21/21` expected (`16 completed`, `3 needs_review`, `2 failed`), failure reasons `4/4` expected (`corrupted_file`, `password_protected_pdf`, `empty_file`, `unsupported_file_type`).
      - Extraction accuracy (`19` documents extracted): `1.0` overall field accuracy (`150/150` correct at `conf>=0.7`), `0.0` hallucination rate on intentionally absent fields.
      - Validation rules & OCR: `3/3` expected rules detected (`MISSING_REQUIRED_FIELD`, `TOTAL_MISMATCH`, `DUPLICATE_INVOICE`), `0/16` false-positive `needs_review` on clean docs; OCR CER `0.0` across `n=6` rendered scans/images (`max=0.0`).
      - Latencies (excluding 1,000-page PDF, `n=20`): mean `8.2s`, p50 `4.1s`, p95 `19.2s`, max `39.4s`; `large_1000_pages.pdf` `completed` in `16.17s` end-to-end (`file_check=2ms`, `text_extraction=631ms`, `embedding=5213ms`, `llm_extraction=3916ms`, `validation=50ms`, `LLM_INPUT_TRUNCATED`).
    - Frontend container (`http://localhost:5173/` and `/api/health`): served built Vite HTML and healthy API JSON proxy (`200 OK`).
    - `make smoke-test`: `ALL SMOKE CHECKS PASSED.`
    - `make test-integration`: `72 passed` in `8.68s` against Docker Postgres.
    - Clean shutdown (`make down && colima stop`) followed by `make test`: backend `166 passed, 72 skipped` in `11.09s`, `ruff` `All checks passed!`, `mypy` `0` issues across `77` source files, frontend `tsc -b --noEmit`, `vitest run` (`6/6` tests across `2` files), and `vite build` (`90` modules in `477ms`).

---

## Entry 8 — `backend/app/extraction/`: Providers, Evidence Guard, Repair Retry, Multi-Invoice Chunking & Spreadsheet Heuristics
- **Date:** 2026-12-04
- **Prompt Summary:** Implement `backend/app/extraction/` with `LLMProvider` + Gemini implementation (timeout, backoff, JSON-schema constrained output, Settings-driven), evidence snippets in prompt & output, chunking + multi-invoice boundary detection, heuristics-first/LLM-second spreadsheets, locale-aware number/date/currency post-processing, hallucination guard, JSON repair retries, redacted prompt/response persistence, and mocked-LLM tests.
- **Outcome:**
  - Added 9 typed extraction/repair/guard/multi-invoice/spreadsheet settings to `Settings` (`backend/app/core/config.py`) and `.env.example`, and added optional `evidence: str | None` to `FieldConfidence` (`backend/app/repositories/inputs.py`).
  - Organized `backend/app/extraction/`:
    - `providers.py`: `LLMProvider` protocol, error taxonomy, `GeminiProvider` (`response_json_schema`, timeout, HTTP error mapping), and `build_provider(settings)`; kept `app/llm/{base,gemini}.py` as backward-compatible re-exports.
    - `schemas.py`: `LLMField`, `LLMLineItem`, `LLMInvoice` (with verbatim `evidence` snippets and `reason`), `PageText`, `InvoiceSegment`, `DocumentExtractionResult`, `ExtractionOutcome`, `AttemptRecord`, `ExtractionFailedError`.
    - `postprocess.py`: `parse_locale_decimal` (US `1,234.56` vs EU `1.234,56`, spaces, accounting parentheses, no floats), `normalize_date` (ISO, named months, rejects ambiguous `05/06/2026` as null with reason), `normalize_currency` (ISO 4217 + unambiguous symbols/names, rejects bare `$`), and `apply_hallucination_guard` (lowers confidence when evidence snippet/value is absent from source text).
    - `chunking.py`: `detect_invoice_boundaries` (bounded-memory page scan with page-1 resets, changing invoice numbers, banner-after-total boundaries), `chunk_segment`, and `merge_chunk_extractions`.
    - `spreadsheet_extractor.py`: `extract_spreadsheet_heuristic` (key-value preambles, long-format `field|value` tables, wide tabular columns) and `extract_spreadsheet` (heuristics first with 0 LLM calls, LLM fallback second with column hints).
    - `llm_extraction.py` & `__init__.py`: prompt template requiring verbatim evidence & never-guess rules, `build_repair_prompt` on invalid JSON/schema retry, `run_extraction`, and `extract_document_invoices`.
  - Wired `DocumentPipeline` (`backend/app/pipeline/runner.py`) to run spreadsheets via `extract_spreadsheet`, PDFs/images via `extract_document_invoices`, persist multiple extractions for multi-invoice documents (adding `MULTI_INVOICE_DOCUMENT` info issue), and store secret-redacted prompts/outputs cleanly.
  - Added `backend/tests/test_extraction_package.py` and updated `tests/fakes.py`, `tests/test_gemini_provider.py`, and `tests/test_extraction_validation.py`.
  - **Verification (`make test`):** Backend `202 passed, 72 skipped` in `13.36s` (integration suite deselected without live Postgres), `ruff check` `All checks passed!`, `mypy app tests/test_extraction_package.py` `0` issues in `83` files (`82` in `app`); Frontend `tsc -b --noEmit`, `vitest run` (`6/6`), and `vite build` (`90` modules in `501ms`) all clean.

---

## Entry 9 — Class-Based Validation Engine (`backend/app/validation/`), Cross-Doc Reconciliation & Parametrized Tests
- **Date:** 2026-12-04
- **Prompt Summary:** Implement `backend/app/validation/` as a class-based rules engine (`Decimal` arithmetic, `Settings`-driven thresholds) with `MISSING_REQUIRED_FIELD`, `INVALID_NUMERIC`, `INVALID_DATE`, `LINE_ITEM_MATH`, `SUBTOTAL_MISMATCH`, `TOTAL_MISMATCH`, `TAX_RATE_SUSPICIOUS`, `DUPLICATE_INVOICE` (exact supplier+invoice_number, identical SHA-256, and supplier+date+total near-duplicates), `LOW_CONFIDENCE_FIELD`, `LOW_OCR_CONFIDENCE`, and `CROSS_DOC_MISMATCH` (PDF vs PDF and PDF vs Excel/CSV reconciliation), plus parametrized rounding, zero-tax, and multi-currency tests.
- **Outcome:**
  - Added 5 typed validation thresholds (`VALIDATION_ALLOW_NEGATIVE_AMOUNTS`, `VALIDATION_MAX_AMOUNT`, `VALIDATION_MAX_QUANTITY`, `VALIDATION_MIN_INVOICE_YEAR`, `VALIDATION_MAX_PAST_DATE_DAYS`) to `Settings` (`backend/app/core/config.py`) and `.env.example`.
  - Built `backend/app/validation/`:
    - `base.py`: `ValidationRule` ABC (`code`, `severity`, `message`, `evaluate`), `ValidationContext`, `DuplicateCandidate`, `NearDuplicateCandidate`, `CrossDocCandidate`, and Decimal grounding helpers.
    - `rules.py`: rule classes for every requested code plus supporting pipeline rules (`BELOW_REVIEW_CONFIDENCE`, `VALUE_NOT_IN_SOURCE`, `UNPARSABLE_LLM_VALUE`, `LLM_INPUT_TRUNCATED`).
    - `engine.py` & `__init__.py`: `ValidationEngine`, `DEFAULT_RULES`, `validate_extraction`, and `needs_review` (triggers `needs_review` on any `ERROR`/`WARNING` issue or any non-null field below `EXTRACTION_CONFIDENCE_CUTOFF`). Kept `app/extraction/validation_rules.py` as thin re-exports.
  - Added `find_near_duplicate_invoices` and `find_extractions_by_invoice_number` in `backend/app/repositories/extractions.py` using shared `_latest_extractions_subquery`, and wired SHA-256 duplicates, near-duplicates, and cross-document peers into `store_and_validate` (`backend/app/pipeline/runner.py`).
  - Added `backend/tests/test_validation_engine.py` (parametrized rounding, zero tax, negative/absurd amounts, implausible/future/unparsable dates, 3-way duplicates with multi-currency isolation, low confidence/OCR, and PDF-vs-PDF / PDF-vs-Excel/CSV reconciliation) and updated `backend/tests/test_extraction_validation.py`.
  - **Verification (`make test`):** Backend `251 passed, 72 skipped` in `13.63s` (integration tests skipped while Postgres container is stopped), `ruff check` `All checks passed!`, `mypy app` `0` issues across `86` source files; Frontend `tsc -b --noEmit`, `vitest run` (`6/6` in `1.26s`), and `vite build` (`90` modules in `466ms`) all clean.

---

## Entry 10 — Live Docker Rebuild, Integration Re-Run & Full Evaluation (`app/extraction/` + `app/validation/`)
- **Date:** 2026-12-04
- **Prompt Summary:** Rebuild and boot the Docker Compose stack with the new `backend/app/extraction/` and `backend/app/validation/` modules, verify `make smoke-test`, `make test-integration`, `make llm-check`, and `make reset-db && make eval`, then shut down cleanly and run `make test`.
- **Outcome:**
  - Caught and fixed one real chunking integration bug in `backend/app/extraction/llm_extraction.py` (`extract_document_invoices`): when a multi-chunk segment stopped early after chunk 1 (`test_large_pdf_batches_and_truncated_llm_input`), chunk 0's `PromptInput` now sets `truncated=True` so `processing_history.details["input_truncated"]` accurately matches `LLM_INPUT_TRUNCATED`.
  - Restarted `frontend` after `api` container recreation so nginx refreshed the `api` upstream DNS entry.
  - **Real Live Results (rebuilt 8-service stack, all `(healthy)`):**
    - `make test-integration`: **`72 passed`** in `8.82s` against live Docker Postgres.
    - `make smoke-test`: **`ALL SMOKE CHECKS PASSED.`**
    - `make llm-check`: exited `0` after retrying one transient HTTP 503 (`gemini-3.5-flash-lite`, `latency=2588ms`, `input_tokens=375`, `output_tokens=457`, `invoice_number='CHECK-001'`).
    - `make reset-db && make eval` (`evaluation/reports/eval_20261204T003027Z.md`, 23 synthetic docs): `23/23` expected upload outcomes, `21/21` expected final statuses (`16 completed`, `3 needs_review`, `2 failed`), `4/4` expected failures, `1.0` field accuracy (`150/150` at `conf>=0.7`), `0.0` hallucination rate on absent fields, `3/3` expected validation rules (`MISSING_REQUIRED_FIELD`, `TOTAL_MISMATCH`, `DUPLICATE_INVOICE`), `0/16` clean docs flagged `needs_review`, OCR CER `0.0` (`n=6`), end-to-end latency mean `8.0s` (`p50=8.1s`, `p95=16.4s`, `max=21.1s`), `spreadsheet_invoice_02.csv` `2.04s` via `spreadsheet_heuristic` (0 LLM calls), and `large_1000_pages.pdf` `completed` in `16.19s` (`LLM_INPUT_TRUNCATED`).
    - Clean shutdown (`make down && colima stop`) + `make test`: Backend `251 passed, 72 skipped` in `12.40s`, `ruff check` `All checks passed!`, `mypy app` `0` issues across `86` source files, Frontend `tsc -b --noEmit`, `vitest run` (`6/6`), and `vite build` (`90` modules in `454ms`).

---

## Entry 11 — `/api/v1` REST API, Dual Auth, SSE Streaming, Dead-Letter State, Postman Collection & Curl Docs
- **Date:** 2026-12-04
- **Prompt Summary:** Implement `/api/v1` FastAPI endpoints (multi-file upload, filtered list, stage progress, consolidated result, history, PATCH result, reprocess & bulk reprocess-failed, hybrid search, metrics, 4-way health, non-secret config, queue stats, SSE streaming), Celery `process_document` dead-letter state, uniform `{code, message, details, request_id}` + `X-Request-ID` logging, OpenAPI Swagger/ReDoc docs with working Authorize button, `/docs/api-collection.json`, `/docs/API_CURL_EXAMPLES.md`, and `httpx`/`pytest` API tests.
- **Outcome:**
  - Added 8 typed runtime settings (`API_KEY`, `MAX_UPLOAD_FILES_PER_REQUEST`, `REPROCESS_FAILED_DEFAULT_LIMIT`, `HEALTH_WORKER_PING_TIMEOUT_SECONDS`, `HEALTH_LLM_PROBE_ENABLED`, `SSE_POLL_INTERVAL_SECONDS`, `SSE_MAX_DURATION_SECONDS`, `CELERY_DEAD_LETTER_QUEUE`) to `backend/app/core/config.py`, `.env.example`, and `build_redactor` (`backend/app/core/redaction.py`).
  - Built uniform `{code, message, details, request_id}` exception handlers in `backend/app/api/errors.py` and `X-Request-ID` structlog contextvar binding + response header echoing in `backend/app/api/middleware.py`, plus aligned `frontend/src/api/client.ts` and `evaluation/run_eval.py`.
  - Added dual `X-API-Key` + Bearer JWT auth in `backend/app/api/deps.py`, filtered document & metrics queries in `backend/app/repositories/documents.py` and `backend/app/repositories/metrics.py`, Celery worker/queue probing (`check_worker_health`, `get_queue_stats`) in `backend/app/worker/celery_app.py`, and `_DocumentTask.on_failure` -> `record_dead_letter` in `backend/app/worker/tasks.py` (`process_document`).
  - Implemented `backend/app/api/v1_documents.py` (including SSE `GET /api/v1/documents/{id}/events`), `backend/app/api/system.py` (4-way `/health`, `/metrics`, secret-free `/config`, `/queue/stats`), and updated `backend/app/api/health.py`, `auth.py`, `search.py`, `schemas.py`, and `main.py` (OpenAPI tags, Swagger `persistAuthorization`, and legacy unprefixed aliases).
  - Created `docs/api-collection.json` (Postman/Bruno collection) and `docs/API_CURL_EXAMPLES.md` (every endpoint + failure scenarios), updated `tests/integration/test_api.py`, and wrote `backend/tests/test_api_v1.py`.
  - **Verification (`make test`):** Backend `256 passed, 72 skipped` in `19.80s` (integration tests skipped offline), `ruff check` `All checks passed!`, `mypy app` `0` issues across `90` source files; Frontend `tsc -b --noEmit`, `vitest run` (`6/6` in `1.18s`), and `vite build` (`90` modules in `442ms`) all clean.

---

## Entry 12 — Weighted RRF Hybrid Search, Structured Search Filters, Snippets & Async Post-Extraction Embeddings
- **Date:** 2026-12-04
- **Prompt Summary:** Upgrade search to PostgreSQL full-text (`tsvector` + GIN) with structured filters, pgvector semantic search with `sentence-transformers`, weighted Reciprocal Rank Fusion (RRF) with weights/`k` from `Settings`, post-extraction background Celery embeddings (`documents.embed`), XSS-safe highlighted snippets & scores, and corpus relevance tests (`"electricity bill"` finding utility invoices without exact keywords).
- **Outcome:**
  - Added `embedding_async_after_extraction`, `search_rrf_k`, `search_snippet_max_chars`, `search_highlight_start_tag`, and `search_highlight_stop_tag` to `backend/app/core/config.py` and `.env.example`.
  - Created `backend/app/search/snippets.py` (`SENTINEL_START`/`SENTINEL_STOP`, `finalize_headline`, `highlight_snippet`) to produce bounded, word-aligned, HTML-escaped `<mark>` excerpts for both PostgreSQL `ts_headline` and vector-only hits.
  - Added `SearchFilters`, `SearchHit.snippet`, `_apply_search_filters`, and filtered/highlighted queries in `backend/app/repositories/embeddings.py`, and replaced min-max fusion with weighted RRF (`w / (rrf_k + rank)`) + `semantic_rank`/`keyword_rank` in `backend/app/search/hybrid.py`.
  - Added `DocumentPipeline.embed_document()` and optional `enqueue_embeddings` dispatch after extraction/validation in `backend/app/pipeline/runner.py`, wired the Celery `documents.embed` (`generate_embeddings`, `_EmbeddingTask`) background task in `backend/app/worker/tasks.py`, and added structured filter query params + `422` range validation in `backend/app/api/search.py`, `schemas.py`, and `frontend/src/api/types.ts`.
  - Updated `TestFusion` in `backend/tests/test_extraction_validation.py` and created `backend/tests/test_search.py` covering weighted RRF math, HTML-injection snippet safety, real local `sentence-transformers/all-MiniLM-L6-v2` relevance checks (`"electricity bill"` -> kWh utility invoice `#1` without exact keywords; `"office rent"`; `"cloud server hosting"`), SQL filter compilation, post-extraction async embedding dispatch, and `/api/v1/search` filters/`422` validation.
  - **Verification (`make test` + `mypy app tests/test_search.py`):** `mypy app tests/test_search.py` `0` issues across `92` files; Backend `271 passed, 72 skipped` in `29.48s` (`72` Postgres/Docker integration tests skipped while Colima is stopped), `ruff check` `All checks passed!`, `mypy app` `0` issues across `91` source files; Frontend `tsc -b --noEmit`, `vitest run` (`6/6` in `1.18s`), and `vite build` (`90` modules in `445ms`) all clean.

---

## Entry 13 — Full React + TypeScript Frontend UI (`/api/v1`) & File Preview Endpoint
- **Date:** 2026-12-04
- **Prompt Summary:** Build the full React + TypeScript UI using real backend data only: multi-file drag-and-drop Upload page with validation & progress bars, Dashboard with live SSE status/filters/pagination/reprocess, Split-View Document Detail with original file preview & inline PATCH corrections with instant revalidation, Search page with Keyword/Semantic/Hybrid toggle & highlighted snippets, Developer/Inspector page (live system status, timeline, raw tabs, filtered SSE log stream, `/api/v1/config` viewer), and Vitest/RTL tests.
- **Outcome:**
  - Added `GET /api/v1/documents/{id}/file` in `backend/app/api/v1_documents.py` to stream safely stored original PDFs/images/spreadsheets inline with `X-Content-Type-Options: nosniff` and `file_missing` `404` checks (plus coverage in `backend/tests/test_api_v1.py`).
  - Migrated `frontend/src/api/` (`client.ts`, `types.ts`, `auth.ts`, `health.ts`, `documents.ts`, `search.ts`, plus new `system.ts` and `sse.ts`) to `/api/v1` endpoints, XHR upload progress (`uploadDocumentWithProgress`), authenticated blob fetching (`apiFetchBlob`), and streaming SSE reader (`subscribeDocumentEvents`).
  - Implemented `UploadPage.tsx`, `DashboardPage.tsx`, `FilePreviewPane.tsx`, `DocumentDetailPage.tsx`, `HighlightedSnippet.tsx`, updated `SearchPanel.tsx`, `InspectorPage.tsx`, `HeaderBar.tsx`, `LoginView.tsx`, and `App.tsx`.
  - Updated `frontend/src/__tests__/App.test.tsx`, `Workspace.test.tsx`, and created `InspectorAndSearch.test.tsx`.
  - **Verification (`make test`):** Backend `271 passed, 72 skipped` in `42.79s` (Postgres integration tests skipped while Colima is stopped), `ruff check` `All checks passed!`, `mypy app` `0` issues across `91` source files; Frontend `tsc -b --noEmit` clean, `vitest run` `3 files, 7/7 passed` in `1.48s`, `vite build` `91 modules` built in `542ms`.

---

## Entry 14 — `/samples` Showcase Corpus, `make seed`, and `make smoke-test` (PASS/FAIL Table)
- **Date:** 2026-12-04
- **Prompt Summary:** Create `/samples` (clean digital PDF, scanned PDF, blurry JPG, PNG, TIFF, multi-sheet XLSX, BIFF8 XLS, semicolon CSV, corrupted PDF, password-protected PDF, math-error invoice, duplicate invoice pair, and PDF + Excel cross-verification pair) + `samples/README.md`, API-only `make seed`, and `make smoke-test` with PASS/FAIL table.
- **Outcome:**
  - Created `scripts/generate_samples.py` (with pure-Python OLE2/BIFF8 `.xls` writer verified by `xlrd.open_workbook(..., formatting_info=True)`) generating all 15 sample files + `samples/manifest.json` under `/samples/`, and documented expected behavior per file in `samples/README.md`.
  - Fixed a subtle heuristic bug caught while testing `06_multisheet_invoice.xlsx` in `backend/app/extraction/spreadsheet_extractor.py` (`_scan_sheet`), excluding line-item columns (`Amount`) from `meta_col_map` so line-item values never conflict with sheet `Subtotal`.
  - Updated `scripts/common.py` (`/api/v1/auth/token`, `upload_document_v1`, `wait_for_document`), `scripts/seed.py` (strictly API-only via `POST /api/v1/documents`, honoring `wait_before_next` for duplicate & cross-doc pairs), `scripts/smoke_test.py` (`evaluate_sample`, `format_results_table`, `run_smoke_suite`), `scripts/smoke_test.sh`, and `Makefile` (`samples`, `seed`, `smoke-test`).
  - Added `backend/tests/test_samples_and_scripts.py` exercising routing, PyMuPDF/OCR/spreadsheet extraction (all 4 spreadsheets with 0 LLM fallback calls), typed failures, validation rules (`TOTAL_MISMATCH`, `CROSS_DOC_MISMATCH`), API-only seeding, and smoke-test PASS/FAIL reporting.
  - **Verification (`make test` + `ruff` + `mypy`):** `test_samples_and_scripts.py` `4 passed` in `9.89s`; `ruff check` (`app`, `tests`, `alembic`, `scripts/`) `All checks passed!`; `mypy app` `0` issues across `91` source files (`92` with test); Backend `275 passed, 72 skipped` in `37.77s` (integration tests skipped while Colima is stopped); Frontend `tsc -b --noEmit` clean, `vitest run` `3 files, 7/7 passed` in `1.29s`, `vite build` `91 modules` built in `471ms`.

---

## Entry 15 — `/evaluation` Benchmark Suite, 1,000-Page Stress Test, and Auto-Generated `EVALUATION_REPORT.md`
- **Date:** 2026-12-04
- **Prompt Summary:** Create `/evaluation` with `generate_dataset.py` (~150 synthetic invoices with Faker + ReportLab, multi-currency/locale/layout variants, multi-page, multi-invoice PDFs, scanned/noisy images, multi-sheet XLSX, CSV, deliberately bad files, and a ~1,000-page stress PDF), optional SROIE/CORD support with download instructions, `run_evaluation.py` computing real pipeline metrics into `evaluation/results.json` and auto-generating `EVALUATION_REPORT.md` without hand-typed numbers.
- **Outcome:**
  - Added `"faker>=30.0.0,<40.0.0"` and `"reportlab>=4.2.0,<5.0.0"` to `backend/pyproject.toml` (`[project.optional-dependencies].dev`).
  - Created `evaluation/generate_dataset.py` producing 150 core files across 14 categories (`digital_pdf`: 36, `multipage_pdf`: 10, `multi_invoice_pdf`: 8, `scanned_pdf`: 20, `noisy_jpg`: 12, `noisy_png`: 10, `tiff`: 8, `xlsx`: 12, `csv`: 10, `missing_fields`: 6, `math_error`: 6, `duplicate_baseline`: 3, `duplicate_copy`: 3, `corrupted_file`: 6) + `stress_1000_pages.pdf` (1,000 pages) + `evaluation/dataset/ground_truth.json`.
  - Created `evaluation/public_datasets.py` (SROIE 2019 & CORD v2 loaders + `DOWNLOAD_INSTRUCTIONS`), updated `evaluation/README.md`, and added `eval-dataset` / `eval-run` targets in `Makefile`.
  - Built `evaluation/run_evaluation.py` with `_RequestPacer` (`--min-interval 2.5`) and `llm_rate_limited`/`llm_provider_error` cooldown retries so Gemini free-tier RPM limits do not distort metrics, plus `compute_metrics`, `render_report`, and `--render-only`.
  - Executed the full paced live Gemini evaluation (`gemini-3.5-flash-lite`, `632.18 s` total wall-clock time), writing `evaluation/results.json` and `EVALUATION_REPORT.md`: `137 / 150` expected outcomes passed (`0.9133`), `0` unexpected failures (`0.0`), `0` rate-limit errors, `0.9631` overall exact field accuracy (`0.9663` tolerance, `0.0` absent-field hallucination rate `0/6`), `1.0` line-item F1 (`TP=774, FP=0, FN=0`), `0.3438` mean OCR CER (`50` OCR docs), `1.0` injected validation recall (`0.2459` precision), `7.9866 s` mean per-doc latency (`p50=6.195 s`, `p95=24.4311 s`), and `stress_1000_pages.pdf` (`1000` pages in `3.485 s`, `286.94 pages/s`, `1.98 MiB` peak Python heap, `708.77 MiB` process RSS, `completed`).
  - **Verification (`make test` + `ruff` + `mypy` + `test_evaluation_suite.py`):** `ruff check` (`evaluation/*.py`, `tests/test_evaluation_suite.py`, `app`, `tests`) `All checks passed!`; `mypy app tests/test_evaluation_suite.py` `0` issues across `92` source files; `test_evaluation_suite.py` `4 passed` in `3.07s` (including verbatim `EVALUATION_REPORT.md` reproduction from `evaluation/results.json`); `make test` backend `279 passed, 72 skipped` in `37.22s` (DB/API integration tests skipped while Colima is stopped), frontend `tsc -b --noEmit`, `vitest run` (`3 files, 7/7 passed` in `1.26s`), and `vite build` (`91 modules` in `482ms`) all clean.

---

## Entry 16 — Test Coverage, GitHub Actions CI, Dynamic Configuration Proof & Security/Performance Hardening (Parts 1–3)
- **Date:** 2026-12-04
- **Prompt Summary:** Audit tests & add coverage + GitHub Actions CI (Part 1); audit hardcoded values/TODOs/placeholders, externalize all remaining knobs into `Settings`/`.env`, prove 5 `.env` changes alter runtime behavior on restart, and write `docs/CONFIGURATION.md` (Part 2); audit and fix dependency vulnerabilities, upload abuse cases, SQL injection, SSRF, rate limits, N+1 queries, indexes, connection pooling, and worker concurrency (Part 3).
- **Outcome:**
  - **Part 2 (Dynamic Config Audit & `docs/CONFIGURATION.md`):** Moved 13 remaining tunables into `backend/app/core/config.py` + `.env.example` (`RATE_LIMIT_SEARCH_PER_MINUTE`, `RATE_LIMIT_SSE_PER_MINUTE`, `DB_POOL_RECYCLE_SECONDS`, `REDIS_MAX_CONNECTIONS`, `CELERY_WORKER_PREFETCH_MULTIPLIER`, `CELERY_WORKER_MAX_TASKS_PER_CHILD`, `DEAD_LETTER_MAX_ERROR_CHARS`, `UPLOAD_MULTIPART_OVERHEAD_BYTES`, `CSV_MIN_PRINTABLE_RATIO`, `OCR_DESKEW_MIN_ANGLE_DEGREES`, `SPREADSHEET_MAX_UNCOMPRESSED_MB`, `SPREADSHEET_MAX_COMPRESSION_RATIO`, `SPREADSHEET_CSV_SNIFF_LINES`), authored `docs/CONFIGURATION.md`, and created & executed `scripts/prove_dynamic_config.py` — proving via separate fresh subprocesses that updating `VALIDATION_AMOUNT_TOLERANCE`, `VALIDATION_REQUIRED_FIELDS`, `VALIDATION_TAX_RATE_MAX`, `SEARCH_SEMANTIC_WEIGHT`/`SEARCH_KEYWORD_WEIGHT`, and `ALLOWED_MIME_TYPES` in `.env` changed live validation rules, search ranking, and upload MIME rejection, then restored `.env` byte-for-byte.
  - **Part 3 (Security & Performance Fixes):**
    - *Dependencies:* `pip-audit` identified 42 CVEs in `pillow 12.3.0` (fixed in `13.0.0`) and 1 CVE in `pytest 8.4.2` (fixed in `9.0.3`); `npm audit` identified 1 moderate (`@vitest/mocker`) + 2 critical (`tinypool`) dev-only CVEs under `vitest 3.x`. Upgraded `pillow>=13.0.0` + `pytest>=9.0.3` in `backend/pyproject.toml` and `vitest@^5.1.2` in `frontend/package.json`; both `pip-audit --skip-editable` and `npm audit` now report `0` vulnerabilities.
    - *Upload & Path Containment:* Added `_validate_xlsx_archive` zip-bomb / zip-slip check in `backend/app/pipelines/spreadsheet_pipeline.py` and `safe_unlink` in `backend/app/ingestion/storage.py` wired into `delete_document_v1` / `delete_document`.
    - *SQL & Rate Limits & Headers:* Escaped SQL `LIKE`/`ILIKE` wildcards (`escape_like`, `ESCAPE '\\'`) in `repositories/documents.py` and `embeddings.py`, enforced `rate_limit_search_per_minute` on `/search` and `rate_limit_sse_per_minute` on `/documents/{id}/events`, and added `SecurityHeadersMiddleware` in `app/api/middleware.py`.
    - *Queries, Indexes, Pooling & Worker:* Eliminated N+1 queries via `find_documents_by_sha256_batch` + `bulk_requeue_failed_documents`, added DB indexes `ix_documents_status_created_at` & `ix_extractions_total` (+ Alembic migration `20261204_0003_security_perf_indexes.py`), wired `pool_recycle` & `redis_max_connections`, and configured `worker_concurrency`, `worker_prefetch_multiplier`, `worker_max_tasks_per_child`, and `task_reject_on_worker_lost`.
  - **Part 1 (Tests & CI):** Added `backend/tests/test_security_and_perf.py` (9 tests), `backend/tests/test_coverage_gaps.py` (5 tests), and `.github/workflows/ci.yml` (`backend-lint`, `backend-unit-tests`, `backend-integration-tests`, `frontend`, `dependency-audit`).
  - **Verification:** `pytest --cov=app --cov-report=term-missing -q` achieved `83%` statement coverage (`5632 stmts, 960 miss`) with `293 passed, 72 skipped` in `53.25s`; `make test` passed cleanly (Backend `293 passed, 72 skipped` in `45.76s` while Postgres/Colima integration DB was stopped, `ruff check` `All checks passed!`, `mypy app` `0` issues across `91` files / `93` with new tests; Frontend `tsc -b --noEmit`, `vitest run` `v5.1.2` `3 files, 7/7 passed` in `1.02s`, `vite build` `91 modules` in `483ms`).

---

## Entry 17 — Final `README.md`, `PROMPTS.md`, AI Disclosure Index & Command Verification
- **Date:** 2026-12-04
- **Prompt Summary:** Write final `README.md` (overview, features, Mermaid architecture diagram, tech choices & trade-offs, Docker/local setup, env vars, tests/eval/seed/smoke-test, Swagger/Adminer/Flower/Inspector guides, curl API examples, screenshot placeholders, honest known limitations, future improvements), enrich `AI_USAGE.md` with AI-assisted disclosure & key prompts index, author `PROMPTS.md` with extraction prompts & rule rationale, and verify every documented command works.
- **Outcome:**
  - Created `PROMPTS.md` containing the verbatim `invoice-v1` extraction prompt, truncation clause, JSON repair prompt, Pydantic schema contract, rule-by-rule rationale, and observed empirical metrics from `EVALUATION_REPORT.md`.
  - Replaced `README.md` with comprehensive documentation tailored to the verified `/api/v1` endpoints, `Makefile` targets, Compose services, `docs/CONFIGURATION.md`, `EVALUATION_REPORT.md`, and screenshot placeholders (`docs/screenshots/*.png`).
  - Added the top-level **AI-Assisted Development Disclosure** & **Key Milestone Prompts Index** to `AI_USAGE.md`.
  - **Verification:** Ran and verified `make help`, `docker compose --profile dev config --quiet`, `bash -n scripts/smoke_test.sh`, `make samples`, `evaluation/run_evaluation.py --render-only`, `scripts/prove_dynamic_config.py`, `alembic heads`, `uvicorn --version`, `celery --version`, OpenAPI route checks + Markdown link resolution checks, `pip-audit --skip-editable`, `npm audit`, and `make test`.

---

## Entry 18 — Skeptical Hiring-Panel Audit & Live Fresh-Developer Walkthrough
- **Date:** 2026-12-04
- **Prompt Summary:** Review the repository critically against every assignment deliverable (Part 1 PASS/FAIL + fixes), then walk through setup from scratch following only `README.md` and `docs/DEV_GUIDE.md` — starting services, opening Swagger/Adminer/Flower/Frontend, running `make seed` and `make smoke-test`, tracing a document through Postgres SQL queries, fixing every issue, and reporting real evidence (Part 2).
- **Outcome:**
  - **Part 1 Audit Fixes:**
    - Upgraded `frontend/Dockerfile` builder from `node:20-alpine` to `node:22-alpine` and added `proxy_set_header Connection "";` in `frontend/nginx/default.conf.template` for reliable HTTP/1.1 SSE streaming.
    - Mounted `./scripts:/scripts:ro` and `./samples:/samples:ro` in `docker-compose.yml` (`api`), and updated `Makefile` (`seed`) + `scripts/smoke_test.sh` to fall back to `docker compose exec api python ...` when host Python lacks `httpx`.
    - Updated `scripts/smoke_test.py` to detect `duplicate_of` against previously seeded DB rows and emit an explicit `'make reset-db'` hint; ignored `evaluation/dataset/` in `.gitignore` while keeping tracked `evaluation/results.json` & `EVALUATION_REPORT.md`.
    - Fixed stale paths/routes (`samples/synthetic/...` -> `samples/...`, unprefixed endpoints -> `/api/v1/...`, `set -a && source .env`, `0003` indexes) in `docs/DEV_GUIDE.md`, `docs/DATABASE.md`, `docs/API_CURL_EXAMPLES.md`, and `README.md`, plus added `0003` index checks to `backend/tests/integration/test_migration.py`.
  - **Part 2 Live Walkthrough Verification:**
    - `colima start && make dev-up`: All 8 services (`postgres`, `redis`, `api`, `worker`, `frontend`, `adminer`, `flower`, `redisinsight`) healthy + `migrate` at `0003_security_perf_indexes`.
    - `make llm-check`: `structured call OK: latency=1787ms input_tokens=375 output_tokens=452 invoice_number='CHECK-001'`.
    - `make test-integration`: `74 passed` in `12.47s` against live Docker Postgres.
    - `make reset-db && make smoke-test`: `Smoke Summary: 15/15 PASSED` (`ALL SMOKE CHECKS PASSED.`).
    - `make seed WAIT=1`: Seeded all 15 showcase documents (`9 completed`, `4 needs_review`, `2 failed`).
    - Executed all 10+1 `docs/DEV_GUIDE.md` SQL queries via `psql`, tracing `01_clean_digital_invoice.pdf` (`2c5377dd-63c6-42a9-aab9-67d07541bae4`) through `documents`, `processing_history` (`5` stages), `document_pages`, `extractions` (`INV-2026-1001`, `499.8000 EUR`), and `embeddings` (`384`-dim `all-MiniLM-L6-v2`).
    - Browser verified live Chrome UIs: Swagger (`http://localhost:8000/docs`), Adminer (`http://localhost:8080`, noting one upstream Adminer 4.8.1 inline JS `onchange` TypeError when `login-servers` replaces driver dropdown), Flower (`http://localhost:5555`, worker `celery@7210038c9146` Online, `56` succeeded), and Frontend (`http://localhost:5173`, admin login, 15-doc Dashboard, inline PDF preview Detail view, and live Developer / Inspector).
    - `make test`: Verified after final edits (Backend unit tests, `ruff`, `mypy`, Frontend `typecheck`, `vitest`, `vite build`).
