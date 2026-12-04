# Video Walkthrough Script (6–8 Minutes)

This script guides a concise, end-to-end engineering walkthrough for reviewers covering live Docker services, multi-format extraction, human-in-the-loop review, hybrid search, developer observability, database internals, and automated evaluation.

---

## Pre-Recording Checklist

1. Ensure the dev stack is running cleanly with the 15 seeded showcase documents:
   ```bash
   make dev-up
   make reset-db && make smoke-test
   ```
2. Open 5 clean browser tabs (keep `.env` closed and off-screen at all times):
   - **Tab 1:** Frontend App — `http://localhost:5173`
   - **Tab 2:** Inspector — `http://localhost:5173/inspector`
   - **Tab 3:** Swagger UI — `http://localhost:8000/docs`
   - **Tab 4:** Adminer — `http://localhost:8080`
   - **Tab 5:** Flower — `http://localhost:5555`
3. Have a terminal ready at `/Users/kjnik/Downloads/AI-engineer-task` and open Finder/terminal window with `samples/` (`01_clean_digital_invoice.pdf`, `02_scanned_invoice.pdf`, `11_math_error_invoice.pdf`, `09_corrupted.pdf`).

---

## Scene-by-Scene Script

### Scene 1 — System Startup & Health Architecture (0:00 – 0:50)
- **On Screen:** Terminal window.
- **Run:**
  ```bash
  docker compose --profile dev ps
  curl -sS http://localhost:8000/api/v1/health | python3 -m json.tool
  ```
- **Narration Points:**
  - *"This is an asynchronous document intelligence pipeline built on FastAPI, Celery + Redis, PostgreSQL 16 with pgvector, and React + TypeScript."*
  - Point out all 8 healthy containers (`api`, `worker`, `postgres`, `redis`, `frontend`, plus dev inspection services `adminer`, `flower`, `redisinsight`).
  - Highlight how `/api/v1/health` independently checks PostgreSQL (`pgvector_installed: true`), Redis, active Celery workers, and LLM configuration.

### Scene 2 — Login, Multi-File Upload & Live SSE Updates (0:50 – 2:10)
- **On Screen:** **Tab 1** (`http://localhost:5173`) — open DevTools Console briefly (`Cmd+Opt+J` on macOS) to show zero console errors, then close DevTools.
- **Actions:**
  1. Log in using your bootstrap admin username/password.
  2. Navigate to **Upload** and drag-and-drop 2–3 files simultaneously (e.g., `samples/01_clean_digital_invoice.pdf`, `samples/02_scanned_invoice.pdf`, `samples/11_math_error_invoice.pdf`).
  3. Switch to **Dashboard** as uploads queue.
- **Narration Points:**
  - *"POST /api/v1/documents validates magic bytes and size limits via streaming chunks, saves SHA-256 content-addressed copies, and returns Celery job IDs immediately."*
  - Point to live SSE status transitions (`queued` -> `processing` -> `completed` / `needs_review` / `failed`) without manual page refreshes.
  - Mention status filters, search filters, and clear error feedback if an invalid/corrupted file (`09_corrupted.pdf`) fails cleanly without crashing the worker.

### Scene 3 — Split-View Document Inspection, Validation & Inline Edit (2:10 – 3:50)
- **On Screen:** Click `11_math_error_invoice.pdf` from Dashboard (`needs_review`).
- **Actions:**
  1. Point out the left **Original File Preview** and right **Extracted Fields + Line Items** panel.
  2. Show the validation error banner (`TOTAL_MISMATCH`) linked directly to the `total` field and inspect per-field confidence badges.
  3. Click **Edit**, fix the incorrect monetary field inline, add a brief correction note if applicable, and click **Save**.
  4. Open any `failed` sample (e.g., `09_corrupted.pdf`) briefly to show the **Reprocess** button and error reason.
- **Narration Points:**
  - *"Validation runs deterministic checks — required fields, arithmetic line-item/total reconciliation within configured tolerance, duplicate invoice/SHA-256 detection, and source-text grounding."*
  - *"Manual edits call PATCH /api/v1/documents/{id}/result, creating a new immutable extraction version, recording who edited and when, and re-running validation instantly."*

### Scene 4 — Hybrid Search (Keyword vs. Semantic vs. Hybrid) (3:50 – 4:45)
- **On Screen:** Navigate to the **Search** tab (`http://localhost:5173`).
- **Actions:**
  1. Search for an exact invoice number or supplier in **Keyword** mode (PostgreSQL `tsvector` + GIN).
  2. Switch to **Semantic** or **Hybrid** mode and search a conceptual phrase (e.g., `"office furniture workstation"` or `"industrial bracket"`) to show cosine similarity hits (`sentence-transformers/all-MiniLM-L6-v2` + `pgvector`) + Reciprocal Rank Fusion (`SEARCH_SEMANTIC_WEIGHT=0.7`, `SEARCH_KEYWORD_WEIGHT=0.3`) with `<mark>` highlighted snippets.

### Scene 5 — Developer / Inspector View (4:45 – 5:55)
- **On Screen:** **Tab 2** (`http://localhost:5173/inspector`).
- **Actions:**
  1. Show the live **System Status** panel (API, DB, Redis, worker concurrency, queue depth).
  2. Select a processed document (`02_scanned_invoice.pdf`) and step through:
     - **Timeline:** `file_check`, `text_extraction` (OCR fallback + confidence), `llm_extraction`, `validation`, `embedding` with exact millisecond durations.
     - **Raw View Tabs:** Per-page OCR text & confidence vs digital text, **redacted** LLM prompt/output, structured JSON, and validation issue rule codes.
     - **Live Log Stream** filtered by `document_id`.
     - **Runtime Config** tab served from `GET /api/v1/config` (non-secret values only).

### Scene 6 — Swagger UI, Adminer Database Inspection & Flower (5:55 – 6:55)
- **On Screen:** Switch cleanly across **Tabs 3, 4, 5**.
- **Actions:**
  1. **Swagger UI (`http://localhost:8000/docs`):** Click **Authorize**, log in or enter API key, execute `GET /api/v1/metrics` live, and show documented error schemas (`{code, message, details, request_id}`).
  2. **Adminer (`http://localhost:8080`):** Log in (`PostgreSQL`, server `postgres`, user `docintel`, db `docintel`), open `documents`, `extractions` (showing `NUMERIC` exact monetary columns and `version`), and `processing_history`.
  3. **Flower (`http://localhost:5555`):** Show live Celery worker status and recent succeeded/failed tasks with retries/dead-letter safety.

### Scene 7 — Automated Verification & Evaluation Closeout (6:55 – 7:30)
- **On Screen:** Open [EVALUATION_REPORT.md](file:///Users/kjnik/Downloads/AI-engineer-task/EVALUATION_REPORT.md) and [TEST_RESULTS.md](file:///Users/kjnik/Downloads/AI-engineer-task/docs/TEST_RESULTS.md) in IDE or terminal.
- **Narration Points:**
  - Summarize test coverage (`367/367` backend unit + DB integration tests passing, `ruff`, strict `mypy`, frontend TypeScript + Vitest passing), dynamic `.env` configurability (`docs/CONFIGURATION.md`), and real benchmark metrics from [EVALUATION_REPORT.md](file:///Users/kjnik/Downloads/AI-engineer-task/EVALUATION_REPORT.md) (`96.31%` exact field accuracy, `0%` absent-field hallucination rate, and `1,000-page` PDF processed in `3.49 s` with bounded memory).
  - Close honestly with 1–2 production readiness next steps (managed secrets + TLS + multi-tenant RBAC).
