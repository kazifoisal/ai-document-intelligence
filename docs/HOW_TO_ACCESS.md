# How to Access & Operate the System

This document lists every service URL, port, credential location in `.env`, DBeaver database connection setting, and start/stop command for the **AI-Powered Document Intelligence System**.

> **Security note:** Never commit `.env` or paste live secret values into documentation or issue trackers. All credentials live in your local `.env` file (copied from `.env.example`).

---

## 1. Service URLs & Ports

### Core Stack (`make up` / `docker compose up --build -d`)

| Service | URL / Address | Port | Purpose |
| --- | --- | --- | --- |
| **Frontend (React + TypeScript)** | `http://localhost:5173` | `5173` | Upload, Dashboard, Document Split-View/Edit, Hybrid Search, Inspector (`http://localhost:5173/inspector`) |
| **FastAPI Backend** | `http://localhost:8000` | `8000` | REST API under `/api/v1` (also proxied through Frontend Nginx at `http://localhost:5173/api/...`) |
| **Swagger UI (OpenAPI)** | `http://localhost:8000/docs` | `8000` | Interactive API documentation with **Authorize** button (`Bearer` JWT or `X-API-Key`) |
| **ReDoc** | `http://localhost:8000/redoc` | `8000` | Reference OpenAPI documentation |
| **OpenAPI Schema JSON** | `http://localhost:8000/openapi.json` | `8000` | Machine-readable OpenAPI specification |
| **API Liveness Check** | `http://localhost:8000/health` | `8000` | Lightweight process health probe (`{"status":"ok",...}`) |
| **API Deep Health Check** | `http://localhost:8000/api/v1/health` | `8000` | Reports PostgreSQL, Redis, Celery worker, and LLM status separately |
| **PostgreSQL 16 + pgvector** | `127.0.0.1:5432` (host) / `postgres:5432` (Docker) | `5432` | Relational store, FTS (`tsvector` + GIN), and vector embeddings (`pgvector` HNSW) |
| **Redis 7** | `127.0.0.1:6379` (host) / `redis:6379` (Docker) | `6379` | Celery broker, result backend (DB `1`), rate limits, dead-letter queue |
| **Celery Worker** | _(no HTTP port)_ | — | Asynchronous PDF/OCR/Spreadsheet extraction, validation, and embedding worker |

### Developer Inspection Profile (`make dev-up` / `docker compose --profile dev up --build -d`)

| Service | URL | Port | Purpose |
| --- | --- | --- | --- |
| **Adminer** | `http://localhost:8080` | `8080` | Lightweight browser SQL UI pre-configured for `postgres` |
| **Flower** | `http://localhost:5555` | `5555` | Real-time Celery worker, task queue, retry, and execution monitor |
| **RedisInsight** | `http://localhost:5540` | `5540` | Visual Redis inspector for broker queues, rate-limit keys, and `docintel:dead_letter` |

*(Host ports are configurable via `.env`: `FRONTEND_PORT`, `API_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `ADMINER_PORT`, `FLOWER_PORT`, `REDISINSIGHT_PORT`.)*

---

## 2. Credential Locations (in `.env`)

All runtime secrets and credentials are read from `.env` in the repository root. Never expose `.env` values in source control.

| Credential / Secret | `.env` Key(s) | `.env.example` Default | Used By |
| --- | --- | --- | --- |
| **UI / API Admin Login** | `AUTH_BOOTSTRAP_ADMIN_USERNAME`, `AUTH_BOOTSTRAP_ADMIN_PASSWORD` | `admin` / `change-me-admin-password` | Frontend login modal, `POST /api/v1/auth/token`, Swagger **Authorize**, `make seed`, `make smoke-test` |
| **Optional Static API Key** | `API_KEY` | `replace-with-your-api-key` _(placeholder disables key auth)_ | `X-API-Key` header for scripts/Swagger if set to a non-placeholder value |
| **JWT Signing Secret** | `JWT_SECRET_KEY` | `replace-with-strong-random-jwt-secret` | FastAPI JWT token issuance and verification (`HS256`) |
| **PostgreSQL Database** | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `docintel` / `docintel_dev_password` / `docintel` | API, Worker, Alembic, `psql`, DBeaver, Adminer |
| **PostgreSQL Connection URL** | `DATABASE_URL`, `DATABASE_URL_PSQL` | `postgresql+psycopg://docintel:...@localhost:5432/docintel` | Host scripts and `alembic` (Docker Compose overrides host to `postgres`) |
| **Integration Test DB** | `POSTGRES_TEST_DB`, `TEST_DATABASE_URL` | `docintel_test` | `pytest -m integration` only |
| **Redis** | `REDIS_HOST`, `REDIS_PORT`, `REDIS_DB` | `localhost` / `6379` / `0` | No password by default in local Docker Compose (`127.0.0.1` bound) |
| **Gemini LLM API Key** | `GEMINI_API_KEY` | `replace-with-your-gemini-api-key` | Structured invoice extraction (`LLM_PROVIDER`, `GEMINI_MODEL`) |
| **Flower Monitoring UI** | `FLOWER_UNAUTHENTICATED_API` | `true` | Local dev access at `http://localhost:5555` without login |

---

## 3. Connecting with DBeaver (and Adminer / `psql`)

### DBeaver (PostgreSQL Driver)

Create a **New Database Connection -> PostgreSQL** with these exact settings:

| Field | Value |
| --- | --- |
| **Host** | `localhost` (bound to `127.0.0.1` via `POSTGRES_HOST_BIND`) |
| **Port** | `5432` (from `POSTGRES_PORT`) |
| **Database** | `docintel` (from `POSTGRES_DB`) |
| **Username** | `docintel` (from `POSTGRES_USER`) |
| **Password** | Value of `POSTGRES_PASSWORD` in `.env` (`.env.example` default: `docintel_dev_password`) |
| **SSL mode** | `disable` (local Docker Compose) |

### Adminer (`http://localhost:8080`)

Adminer runs inside the `docintel_net` Docker network:
- **System:** `PostgreSQL`
- **Server:** `postgres`
- **Username:** `docintel` (or `POSTGRES_USER` in `.env`)
- **Password:** value of `POSTGRES_PASSWORD` in `.env`
- **Database:** `docintel` (or `POSTGRES_DB` in `.env`)

### `psql` inside Docker

```bash
docker compose exec postgres psql -U docintel -d docintel
# or:
make psql
```

---

## 4. Start, Stop & Operational Commands

### First-Time Setup

```bash
cp .env.example .env
# Edit .env and set GEMINI_API_KEY, JWT_SECRET_KEY, AUTH_BOOTSTRAP_ADMIN_PASSWORD, POSTGRES_PASSWORD
```

### macOS Container Runtime (Colima)

If you use Colima instead of Docker Desktop on macOS:

```bash
colima start --cpu 4 --memory 6 --disk 40   # start container VM
colima status                               # verify VM is running
colima stop                                 # stop container VM when finished
```

### Start Services

```bash
# Core stack (postgres, redis, migrate, api, worker, frontend)
docker compose up --build -d
# equivalent Makefile shortcut:
make up

# Core stack + Adminer, Flower, and RedisInsight
docker compose --profile dev up --build -d
# equivalent Makefile shortcut:
make dev-up
```

### Check Status & Logs

```bash
docker compose ps
docker compose --profile dev ps
docker compose logs -f api worker
# or tail all services:
make logs
```

### Stop Services

```bash
# Stop and remove all containers (keeps named volumes postgres_data, redis_data, uploads_data, model_cache)
docker compose --profile dev down
# equivalent Makefile shortcut:
make down

# WARNING: adds -v to ALSO delete all database, Redis, upload, and model cache volumes
docker compose --profile dev down -v
```

### Database Migrations, Sample Seeding & Smoke Test

```bash
# Apply migrations explicitly
docker compose exec -T api alembic upgrade head
# or run the one-shot migrate container:
make migrate

# Verify LLM connectivity inside API container
make llm-check

# Upload all 15 files in samples/ through POST /api/v1/documents and wait for completion
make seed WAIT=1

# Run full readiness + sample PASS/FAIL verification table
make smoke-test
```

### Local Non-Docker Development (Alternative)

Start `postgres` and `redis` via Docker, then run backend/worker/frontend locally:

```bash
docker compose up -d postgres redis
cd backend && source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
celery -A app.worker.celery_app worker --loglevel=info --concurrency=2
```

```bash
cd frontend
npm run dev   # http://localhost:5173
```
