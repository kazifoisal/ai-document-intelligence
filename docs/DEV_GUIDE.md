# Developer & Inspection Guide

This guide lists every service URL/port, exact database connection details from `.env`, common operational commands, and 10 ready-to-copy SQL queries for inspecting system state directly.

---

## 1. Service URLs & Ports

All ports below reflect defaults in `.env.example` and can be overridden in `.env`.

| Service | Profile | URL / Endpoint | Host Port | Container Port | Notes |
|---|---|---|---|---|---|
| **Frontend UI** | core (`make up`) | http://localhost:5173 | `5173` (`FRONTEND_PORT`) | `80` | Serves built React app; proxies `/api/*` -> `api:8000/*`; health at `/healthz` |
| **Backend API** | core (`make up`) | http://localhost:8000 | `8000` (`API_PORT`) | `8000` | Health: `/health`, Liveness: `/health/live`, OpenAPI: `/docs`, ReDoc: `/redoc` |
| **PostgreSQL 16 + pgvector** | core (`make up`) | `localhost:5432` | `5432` (`POSTGRES_PORT`) | `5432` | Bound to `127.0.0.1` (`POSTGRES_HOST_BIND`) for `psql` / DBeaver |
| **Redis** | core (`make up`) | `localhost:6379` | `6379` (`REDIS_PORT`) | `6379` | DB `0` = Celery broker, DB `1` = Celery result backend |
| **Celery Worker** | core (`make up`) | *(internal worker)* | — | — | Observed via Flower (`:5555`) and `make logs` |
| **Adminer** | `dev` (`make dev-up`) | http://localhost:8080 | `8080` (`ADMINER_PORT`) | `8080` | Preconfigured with PostgreSQL driver (`pgsql`) and server `postgres:5432` |
| **Flower** | `dev` (`make dev-up`) | http://localhost:5555 | `5555` (`FLOWER_PORT`) | `5555` | Real-time Celery worker, task queue, retries, and runtime monitor (`/healthcheck`) |
| **RedisInsight** | `dev` (`make dev-up`) | http://localhost:5540 | `5540` (`REDISINSIGHT_PORT`) | `5540` | Preconfigured for `redis:6379` (`RI_REDIS_HOST=redis`); health at `/api/health` |

---

## 2. Database Connection Strings (from `.env`)

Copy `.env.example` to `.env` before starting:

```bash
cp .env.example .env
```

### Exact Connection Strings (Default `.env.example` Values)

- **For `psql` / CLI clients (`DATABASE_URL_PSQL`):**
  ```text
  postgresql://docintel:docintel_dev_password@localhost:5432/docintel
  ```
- **For SQLAlchemy 2 / psycopg3 (`DATABASE_URL`):**
  ```text
  postgresql+psycopg://docintel:docintel_dev_password@localhost:5432/docintel
  ```

### Connecting via `psql`

```bash
# Option A: Using Makefile (no local psql required)
make psql

# Option B: Using local psql directly against localhost:5432
psql "postgresql://docintel:docintel_dev_password@localhost:5432/docintel"
```

### Connecting via DBeaver or Adminer

| Field | DBeaver (Host) | Adminer (`http://localhost:8080`) |
|---|---|---|
| **System / Driver** | PostgreSQL | Preselected: `DocIntel PostgreSQL (postgres:5432)` |
| **Host** | `localhost` | Preconfigured (`postgres`) |
| **Port** | `5432` | `5432` |
| **Database** | `docintel` (`POSTGRES_DB`) | `docintel` (`POSTGRES_DB`) |
| **Username** | `docintel` (`POSTGRES_USER`) | `docintel` (`POSTGRES_USER`) |
| **Password** | `docintel_dev_password` (`POSTGRES_PASSWORD`) | `docintel_dev_password` (`POSTGRES_PASSWORD`) |

---

## 3. Daily Commands

```bash
make up                # Start core services (postgres, redis, migrate, api, worker, frontend)
make dev-up            # Start core services + Adminer, Flower, RedisInsight
make smoke-test        # Verify Postgres, pgvector, Redis, API /health, JWT auth, upload, worker, frontend (run before `make seed` or after `make reset-db`)
make llm-check         # Check GEMINI_API_KEY, available models, and 1 real structured JSON call
make samples           # Regenerate the 15 showcase sample files + manifest.json under samples/
make seed              # Upload the 15 showcase files under samples/ to the running API (pass WAIT=1 to await completion)
make eval-dataset      # Generate the 150-doc benchmark dataset + 1000-page stress PDF in evaluation/dataset/
make eval-run          # Run full-pipeline evaluation over evaluation/dataset/ -> evaluation/results.json + EVALUATION_REPORT.md
make eval              # Run legacy API-based 23-doc evaluation against running API (SKIP_LARGE=1 to skip 1000-page PDF)
make logs              # Tail logs across all active containers
make psql              # Open interactive psql session in the postgres container
make migrate           # Apply Alembic migrations (one-shot `migrate` service; also runs automatically on `make up`)
make reset-db          # Reset public schema, re-enable vector/pgcrypto, run Alembic migrations, re-bootstrap admin
make test-integration  # Repository + migration + pipeline + API tests against TEST_DATABASE_URL (docintel_test DB)
make test              # Run backend pytest/ruff/mypy and frontend typecheck/Vitest/build
make down              # Stop and remove all containers (including dev profile)
```

Verify dynamic `.env` reloads change runtime behavior cleanly:

```bash
backend/.venv/bin/python scripts/prove_dynamic_config.py
```

Manual API authentication, upload, inspection, and search via `curl` (against `/api/v1`):

```bash
# Load .env so AUTH_BOOTSTRAP_ADMIN_PASSWORD (and optional API_KEY) is available
set -a && source .env && set +a

# 1. Health checks (public)
curl -sS http://localhost:8000/api/v1/health | python3 -m json.tool

# 2. Obtain a JWT bearer token (credentials from .env)
TOKEN=$(curl -fsS -X POST http://localhost:8000/api/v1/auth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=${AUTH_BOOTSTRAP_ADMIN_USERNAME:-admin}" \
  --data-urlencode "password=${AUTH_BOOTSTRAP_ADMIN_PASSWORD}" \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# 3. Upload a showcase document (magic-byte validated, async Celery processing)
curl -sS -X POST -H "Authorization: Bearer $TOKEN" \
  -F "files=@samples/01_clean_digital_invoice.pdf" \
  http://localhost:8000/api/v1/documents | python3 -m json.tool

# 4. Inspect list, document progress, extraction result, and stage history
curl -sS -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v1/documents | python3 -m json.tool
curl -sS -H "Authorization: Bearer $TOKEN" "http://localhost:8000/api/v1/documents/<DOC_ID>/result" | python3 -m json.tool
curl -sS -H "Authorization: Bearer $TOKEN" "http://localhost:8000/api/v1/documents/<DOC_ID>/history" | python3 -m json.tool

# 5. Hybrid / semantic / keyword search
curl -sS -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/v1/search?q=invoice+total&mode=hybrid&top_k=5" | python3 -m json.tool

# 6. Create an additional API user
docker compose exec api python -m app.cli create-user --username reviewer
```

---

## 4. Migrations & Integration Tests

- `make up` runs a one-shot `migrate` service (`alembic upgrade head`) before `api` and `worker` start.
- Current revision: `make psql` then `SELECT version_num FROM alembic_version;`
- Exact DDL without a DB: `cd backend && .venv/bin/alembic upgrade head --sql`
- Integration tests use a **separate** database, `docintel_test` (`POSTGRES_TEST_DB`), created by
  `infra/postgres/02-create-test-db.sh` on first Postgres start. The tests run
  `alembic downgrade base` + `upgrade head` on it and refuse to run if the DB name lacks "test".
  If your Postgres volume predates this script: `make psql` → `CREATE DATABASE docintel_test;`
- Run them: `make test-integration` (reads `TEST_DATABASE_URL` from `.env`).

---

## 5. Ready-to-Copy Inspection SQL Queries

> Target the schema in [DATABASE.md](DATABASE.md). Paste into `make psql`, DBeaver, or Adminer → *SQL command*.
> Every query below was executed against the freshly migrated (empty) schema on PostgreSQL 16 + pgvector to verify syntax and column names.

### Query 1 — Documents by status
```sql
SELECT
    status,
    COUNT(*)                                        AS documents,
    ROUND(SUM(size_bytes) / (1024.0 * 1024.0), 2)   AS total_mb,
    MIN(created_at)                                 AS oldest,
    MAX(created_at)                                 AS newest
FROM documents
GROUP BY status
ORDER BY documents DESC;
```

### Query 2 — Processing history of one document
```sql
-- Replace the UUID with a real documents.id
SELECT stage, attempt, status, started_at, finished_at, duration_ms, error, details
FROM processing_history
WHERE document_id = '00000000-0000-0000-0000-000000000000'::uuid
ORDER BY started_at, attempt;
```

### Query 3 — Validation issues by rule_code
```sql
SELECT
    rule_code,
    severity,
    COUNT(*)                               AS issues,
    COUNT(*) FILTER (WHERE NOT resolved)   AS open_issues,
    COUNT(DISTINCT document_id)            AS documents
FROM validation_issues
GROUP BY rule_code, severity
ORDER BY CASE severity WHEN 'error' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, issues DESC;
```

### Query 4 — Average / p95 duration per stage
```sql
SELECT
    stage,
    COUNT(*)                                                     AS attempts,
    COUNT(*) FILTER (WHERE status = 'succeeded')                 AS succeeded,
    COUNT(*) FILTER (WHERE status IN ('failed', 'retrying'))     AS failed_or_retried,
    ROUND(AVG(duration_ms)::numeric, 1)                          AS avg_ms,
    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)    AS p95_ms,
    MAX(duration_ms)                                             AS max_ms
FROM processing_history
WHERE duration_ms IS NOT NULL
GROUP BY stage
ORDER BY avg_ms DESC;
```

### Query 5 — Failed documents with their last failing stage
```sql
SELECT
    d.id, d.original_filename, d.mime_type, d.error_message, d.updated_at,
    f.stage AS failed_stage, f.attempt, f.error AS stage_error, f.finished_at
FROM documents d
LEFT JOIN LATERAL (
    SELECT stage, attempt, error, finished_at
    FROM processing_history ph
    WHERE ph.document_id = d.id AND ph.status IN ('failed', 'retrying')
    ORDER BY ph.started_at DESC
    LIMIT 1
) f ON TRUE
WHERE d.status = 'failed'
ORDER BY d.updated_at DESC
LIMIT 50;
```

### Query 6 — Duplicate invoices (latest extraction per document)
```sql
WITH latest AS (
    SELECT DISTINCT ON (document_id) *
    FROM extractions
    ORDER BY document_id, version DESC
)
SELECT
    invoice_number,
    lower(trim(supplier_name))                     AS supplier,
    COUNT(*)                                       AS copies,
    ARRAY_AGG(document_id ORDER BY created_at)     AS document_ids,
    ARRAY_AGG(total ORDER BY created_at)           AS totals
FROM latest
WHERE invoice_number IS NOT NULL
GROUP BY invoice_number, lower(trim(supplier_name))
HAVING COUNT(*) > 1
ORDER BY copies DESC;
```

### Query 7 — Same file uploaded more than once (sha256)
```sql
SELECT sha256, COUNT(*) AS uploads, ARRAY_AGG(original_filename ORDER BY created_at) AS names
FROM documents
GROUP BY sha256
HAVING COUNT(*) > 1
ORDER BY uploads DESC;
```

### Query 8 — Null or low-confidence fields (honesty audit)
```sql
-- 0.70 mirrors EXTRACTION_CONFIDENCE_CUTOFF in .env; adjust if you changed it
WITH latest AS (
    SELECT DISTINCT ON (document_id) *
    FROM extractions
    ORDER BY document_id, version DESC
)
SELECT
    l.document_id, l.version, f.key AS field,
    (f.value ->> 'confidence')::float AS confidence,
    f.value ->> 'reason'              AS reason
FROM latest l
CROSS JOIN LATERAL jsonb_each(l.field_confidences) AS f(key, value)
WHERE (f.value ->> 'confidence')::float < 0.70
ORDER BY confidence, l.document_id;
```

### Query 9 — Page extraction methods and OCR quality per document
```sql
SELECT
    d.id, d.original_filename, d.page_count,
    COUNT(p.id)                                                  AS stored_pages,
    COUNT(*) FILTER (WHERE p.extraction_method = 'digital')      AS digital,
    COUNT(*) FILTER (WHERE p.extraction_method = 'ocr')          AS ocr,
    COUNT(*) FILTER (WHERE p.extraction_method = 'spreadsheet')  AS spreadsheet,
    ROUND(AVG(p.ocr_confidence)::numeric, 3)                     AS avg_ocr_confidence,
    MIN(p.ocr_confidence)                                        AS worst_ocr_page
FROM documents d
JOIN document_pages p ON p.document_id = d.id
GROUP BY d.id
ORDER BY avg_ocr_confidence NULLS LAST
LIMIT 50;
```

### Query 10 — Full-text search over chunks (uses the GIN index)
```sql
SELECT document_id, chunk_index,
       ts_rank(text_search, q) AS rank,
       left(chunk_text, 120)   AS preview
FROM embeddings, websearch_to_tsquery('english', 'invoice total') AS q
WHERE text_search @@ q
ORDER BY rank DESC
LIMIT 10;
```

### Bonus — Extraction version history for one document (incl. manual corrections)
```sql
SELECT version, is_manual_correction, corrected_by, invoice_number, supplier_name,
       subtotal, tax, total, currency, created_at
FROM extractions
WHERE document_id = '00000000-0000-0000-0000-000000000000'::uuid
ORDER BY version;
```
