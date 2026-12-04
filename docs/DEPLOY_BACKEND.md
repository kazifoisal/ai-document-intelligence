# Deploying the Backend Stack (Vercel Services / Render / Railway)

The frontend (`frontend/`) reads its API base URL exclusively from **`VITE_API_BASE_URL`** in [config.ts](file:///Users/kjnik/Downloads/AI-engineer-task/frontend/src/config.ts) (default `/api`, never `localhost`), and [vercel.json](file:///Users/kjnik/Downloads/AI-engineer-task/vercel.json) handles both:
- Frontend SPA deep links: `/(.*)` -> `frontend` (`/index.html`)
- Backend API routes: `/api/(.*)` -> `backend` ([Dockerfile.vercel](file:///Users/kjnik/Downloads/AI-engineer-task/backend/Dockerfile.vercel))

Your **current live Vercel deployment** already runs both services together at **`https://ai-document-intelligence-eight.vercel.app`** connected to **Neon PostgreSQL 16 + `pgvector`**.

If you want to run the **full split Docker architecture** (`api` + separate async `worker` + `redis` + `postgres` with `pgvector`) on dedicated container hosting, follow either **Render** or **Railway** below.

---

## Option A — Render (Blueprint via `render.yaml`)

This repository includes [render.yaml](file:///Users/kjnik/Downloads/AI-engineer-task/render.yaml) wired directly to [backend/Dockerfile](file:///Users/kjnik/Downloads/AI-engineer-task/backend/Dockerfile).

1. **Provision PostgreSQL with `pgvector`:**
   - Either use your existing Neon project (`tiny-thunder-34290371`, `vector` extension enabled) or create a PostgreSQL 16 DB with `CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pgcrypto;`.
2. **Create Blueprint on Render:**
   - Open https://dashboard.render.com/blueprints -> **New Blueprint Instance** -> connect `kazifoisal/ai-document-intelligence` (`main` branch).
   - Render detects [render.yaml](file:///Users/kjnik/Downloads/AI-engineer-task/render.yaml) (`docintel-api`, `docintel-worker`, `docintel-redis`).
   - Supply the prompted secret env vars (`DATABASE_URL` with `postgresql+psycopg://...`, `GEMINI_API_KEY`, `AUTH_BOOTSTRAP_ADMIN_PASSWORD`).
3. **Note on Shared Uploads Across Separate Containers:**
   - Render disks attach per service. Either replace local `UPLOAD_DIR` with object storage (S3/R2) for multi-container async workers, **or** set `TASK_EXECUTION_MODE=inline`, `RATE_LIMIT_BACKEND=memory`, `EMBEDDING_ASYNC_AFTER_EXTRACTION=false` on `docintel-api` so single-container execution needs zero shared filesystem.
4. **Point Vercel Frontend to Render API:**
   - In Vercel **Settings -> Environment Variables**, set `VITE_API_BASE_URL=https://<your-render-api>.onrender.com` and redeploy.
   - Update `CORS_ORIGINS` on Render (`docintel-api`) to include `https://ai-document-intelligence-eight.vercel.app`.

---

## Option B — Railway (4-Service Setup from `docker-compose.yml`)

Create a new Railway project (`https://railway.app/new`) and add 4 services:

1. **PostgreSQL (`pgvector/pgvector:pg16` image):**
   - Deploy from Docker image `pgvector/pgvector:pg16`.
   - Set `POSTGRES_USER=docintel`, `POSTGRES_DB=docintel`, `POSTGRES_PASSWORD=<strong-password>`.
   - After deploy, run once in Postgres console/CLI:
     ```sql
     CREATE EXTENSION IF NOT EXISTS vector;
     CREATE EXTENSION IF NOT EXISTS pgcrypto;
     ```
2. **Redis (`redis:7-alpine` image):**
   - Add Railway Redis template (or Docker image `redis:7-alpine`).
   - Copy its internal `REDIS_URL` (`redis://...`).
3. **Backend API (`docintel-api`) & Worker (`docintel-worker`) from GitHub (`kazifoisal/ai-document-intelligence`):**
   - Set **Root Directory** = `/backend`, Builder = **Dockerfile** (`Dockerfile`).
   - Attach a **Railway Volume** mounted at `/data/uploads` (shared via S3/R2 in multi-instance production; or attach volume / run `TASK_EXECUTION_MODE=inline` if single container).
   - **API Service:**
     - **Start Command:** `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
     - Enable public networking to get `https://<api>.up.railway.app`.
   - **Worker Service:**
     - **Start Command:** `celery -A app.worker.celery_app worker --loglevel=info --concurrency=2`

### Exact Environment Variables Required (API & Worker)

| Variable | Example / Value |
| --- | --- |
| `APP_ENV` | `production` |
| `DATABASE_URL` | `postgresql+psycopg://<user>:<pass>@<pg-host>:5432/docintel?sslmode=require` |
| `REDIS_URL` | `redis://<redis-host>:6379/0` |
| `CELERY_BROKER_URL` | `${REDIS_URL}` |
| `CELERY_RESULT_BACKEND` | `redis://<redis-host>:6379/1` |
| `TASK_EXECUTION_MODE` | `celery` *(set `inline` if running API without Redis/worker)* |
| `RATE_LIMIT_BACKEND` | `redis` *(set `memory` if running without Redis)* |
| `UPLOAD_DIR` | `/data/uploads` |
| `CORS_ORIGINS` | `https://ai-document-intelligence-eight.vercel.app,https://ai-document-intelligence-git-main-kazi-md-foisal.vercel.app,http://localhost:5173` |
| `GEMINI_API_KEY` | `<your-gemini-api-key>` |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` |
| `GEMINI_USE_VERTEXAI` | `false` |
| `JWT_SECRET_KEY` | `<random-32+-char-secret>` |
| `AUTH_BOOTSTRAP_ADMIN_USERNAME` | `admin` |
| `AUTH_BOOTSTRAP_ADMIN_PASSWORD` | `<strong-admin-password>` |

---

## Free-Tier Limits & Production Recommendations

| Platform | Free-Tier Constraints | Impact on This System | Recommendation |
| --- | --- | --- | --- |
| **Vercel Hobby (current)** | 4.5 MB max request body; 300s max Fluid Compute duration; ephemeral container disk; no background Celery worker | Uploads > 4.5 MB fail with HTTP 413; very large PDFs (e.g. 1,000 pages) or synchronous batches can hit function timeouts; raw previews rely on Postgres `document_files` table (`MAX_DB_FILE_STORE_BYTES=10 MB`) | Co-locate Neon DB in `aws-us-east-1` (`iad1`) and set `EMBEDDING_PRELOAD_ON_STARTUP=true` for low-volume demos; move backend to Render/Railway for heavy batches or >4.5 MB files |
| **Render Free** | Web services spin down after 15 min idle (30–60s cold start); 512 MB RAM; **no persistent disk**; **no free background workers** | `sentence-transformers/all-MiniLM-L6-v2` + PyTorch CPU exceeds 512 MB RAM (OOM crash); Celery worker requires a paid plan | Minimum **Render Starter (\$7/mo API + \$7/mo Worker + \$10/mo Redis)** or **Standard (2 GB RAM)** + Neon Postgres + S3/R2 for uploads |
| **Railway Trial / Hobby** | Trial expires / limited free credit; Hobby is \$5/mo usage-based with persistent volumes and 8 GB RAM per service | Runs `api` + `worker` + `redis` + `pgvector` comfortably with zero cold-start sleep | **Recommended** for full split Docker (`docker-compose.yml`) architecture with durable Celery queues and large PDFs |
| **Neon Free** | 0.5 GB storage; computes auto-suspend after 5 min idle (~500ms–1s wake) | Works well with `pgvector`; region mismatch (`ap-southeast-1` DB + `iad1` API) adds ~1,000 ms RTT per query | Always provision Neon in the **same AWS region** as your API (`aws-us-east-1` for Vercel `iad1`) |
