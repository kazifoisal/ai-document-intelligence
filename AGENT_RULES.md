# Agent Rules — AI-Powered Document Intelligence System

> Persisted from the project constitution provided in Prompt 1 so every task and reviewer has a single source of truth inside the repository.

## Role & Priority
You are a senior AI engineer building **"AI-Powered Document Intelligence System"** as a hiring assignment. Quality, honesty, reproducibility, and transparency matter more than feature count.

## Stack (Do Not Change Without Asking)
- **Backend:** Python 3.11, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, pydantic-settings
- **Queue:** Celery + Redis
- **DB:** PostgreSQL 16 + pgvector (metadata, text, results, validation, history, embeddings)
- **OCR:** PyMuPDF for digital PDFs, Tesseract (`pytesseract`) + OpenCV preprocessing for scans/images
- **Spreadsheets:** pandas, openpyxl, xlrd
- **LLM:** Gemini API behind a provider interface (swappable), structured JSON output
- **Embeddings:** `sentence-transformers` (local)
- **Frontend:** React + Vite + TypeScript + TanStack Query + Tailwind
- **Infra:** Docker Compose, one-command startup

## Core Rules
1. Never fabricate extracted values. Missing/uncertain fields = `null` with a confidence score and a reason.
2. Never fabricate metrics, test results, or benchmarks. Only report numbers from real runs.
3. Write tests alongside each module. Run them and fix failures before finishing a task.
4. Security: validate file type by magic bytes (not extension), size limits, filename sanitization, no path traversal, parameterized queries only, secrets in `.env` (and `.env` in `.gitignore`), CORS config, rate limiting, API key or JWT auth, never log document contents.
5. Handle failures explicitly: corrupted files, password-protected PDFs, empty files, huge files, unsupported types, LLM timeouts/invalid JSON (retry with backoff, then mark failed with reason).
6. Large PDFs (~1000 pages) must be processed in page batches with bounded memory, never loaded fully into memory.
7. Keep code typed, in small modules, with docstrings on public functions and structured logging.
8. After each task: summarize what changed, how to run it, how I can verify it myself, and what is not done yet.
9. Keep a running `AI_USAGE.md` log of every prompt used and what it produced.

## Dynamic & Transparent Rules
10. No hardcoded values. Every threshold, limit, model name, URL, batch size, timeout, tolerance, and confidence cutoff lives in a typed `Settings` class loaded from `.env`, with defaults documented in `.env.example`.
11. No mock or fake data in the real code path. Mocks exist only inside tests. The running app always uses the real DB, real queue, real OCR, and the real LLM.
12. Everything is observable: every pipeline stage logs start/end/duration/result to `processing_history` and to structured logs.
13. Everything is inspectable by me: I can connect to the DB, call every endpoint manually, and watch the queue without writing extra code.
