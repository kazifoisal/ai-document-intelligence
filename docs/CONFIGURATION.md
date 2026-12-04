# Configuration Reference

All backend runtime knobs, limits, thresholds, model identifiers, and URLs are defined cleanly in [config.py](file:///Users/kjnik/Downloads/AI-engineer-task/backend/app/core/config.py) (`Settings`), mirrored in [.env.example](file:///Users/kjnik/Downloads/AI-engineer-task/.env.example), and loaded from `.env` + process environment variables. Frontend Vite build/dev settings live in [config.ts](file:///Users/kjnik/Downloads/AI-engineer-task/frontend/src/config.ts).

To verify that changing `.env` values alters runtime behavior across process restarts without touching code, run [prove_dynamic_config.py](file:///Users/kjnik/Downloads/AI-engineer-task/scripts/prove_dynamic_config.py):

```bash
backend/.venv/bin/python scripts/prove_dynamic_config.py
```

---

## 1. Application

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `APP_NAME` | `AI-Powered Document Intelligence System` | Service title shown in OpenAPI and health payloads | `backend/app/main.py`, `backend/app/api/health.py`, `backend/app/api/system.py` |
| `APP_VERSION` | `0.1.0` | Application version metadata | `backend/app/main.py`, `backend/app/api/health.py` |
| `APP_ENV` | `development` | Runtime environment (`development`, `staging`, `production`, `test`); enforces secret validation when `production` | `backend/app/core/config.py`, `backend/app/api/health.py` |
| `DEBUG` | `false` | FastAPI debug flag | `backend/app/main.py` |
| `LOG_LEVEL` | `INFO` | Minimum log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) | `backend/app/main.py`, `backend/app/worker/celery_app.py`, `backend/app/cli.py` |
| `LOG_FORMAT` | `json` | Log renderer (`json` or `console`) | `backend/app/core/logging.py`, `backend/app/main.py`, `backend/app/worker/celery_app.py` |

## 2. API Server & Security

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `API_HOST` | `0.0.0.0` | Bind host for Uvicorn | `backend/app/core/config.py`, `Makefile` |
| `API_PORT` | `8000` | Bind port for FastAPI HTTP server | `docker-compose.yml`, `Makefile`, `backend/app/core/config.py` |
| `API_KEY` | `replace-with-your-api-key` | Static `X-API-Key` secret for scripts/Swagger (placeholder disables static key auth) | `backend/app/api/deps.py`, `backend/app/core/redaction.py` |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed CORS origins | `backend/app/main.py`, `backend/app/api/system.py` |
| `JWT_SECRET_KEY` | `replace-with-strong-random-jwt-secret` | HMAC signing key for Bearer JWTs | `backend/app/security/tokens.py`, `backend/app/core/redaction.py` |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm (`HS256`, `HS384`, `HS512`) | `backend/app/security/tokens.py` |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | Access token TTL in minutes | `backend/app/security/tokens.py` |
| `JWT_ISSUER` | `docintel` | Expected `iss` claim in JWT tokens | `backend/app/security/tokens.py` |
| `JWT_AUDIENCE` | `docintel-api` | Expected `aud` claim in JWT tokens | `backend/app/security/tokens.py` |
| `JWT_MIN_SECRET_LENGTH` | `32` | Minimum HMAC key length enforced in production | `backend/app/core/config.py` |
| `AUTH_BOOTSTRAP_ADMIN_ENABLED` | `true` | Seed initial admin user when `users` table is empty | `backend/app/main.py`, `backend/app/security/bootstrap.py` |
| `AUTH_BOOTSTRAP_ADMIN_USERNAME` | `admin` | Bootstrap admin username | `backend/app/security/bootstrap.py`, `scripts/common.py` |
| `AUTH_BOOTSTRAP_ADMIN_PASSWORD` | `change-me-admin-password` | Bootstrap admin password (redacted from logs/DB dumps) | `backend/app/security/bootstrap.py`, `backend/app/core/redaction.py` |
| `AUTH_MIN_PASSWORD_LENGTH` | `12` | Minimum length for bootstrap admin password in production | `backend/app/core/config.py` |
| `BCRYPT_ROUNDS` | `12` | Password hashing cost factor (`4`–`16`) | `backend/app/security/passwords.py` |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | `60` | Global authenticated per-caller API limit per window | `backend/app/api/deps.py` |
| `RATE_LIMIT_UPLOAD_PER_MINUTE` | `20` | Upload endpoint limit per caller per window | `backend/app/api/v1_documents.py`, `backend/app/api/documents.py` |
| `RATE_LIMIT_LOGIN_PER_MINUTE` | `10` | Login attempt limit per client IP per window | `backend/app/api/auth.py` |
| `RATE_LIMIT_SEARCH_PER_MINUTE` | `30` | Search endpoint limit per caller per window | `backend/app/api/search.py` |
| `RATE_LIMIT_SSE_PER_MINUTE` | `30` | SSE live stream connection limit per caller per window | `backend/app/api/v1_documents.py` |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding/fixed rate-limit window duration in seconds | `backend/app/main.py`, `backend/app/security/rate_limit.py` |
| `MAX_UPLOAD_FILES_PER_REQUEST` | `20` | Maximum files accepted in a single multipart `POST /documents` call | `backend/app/api/v1_documents.py` |
| `REPROCESS_FAILED_DEFAULT_LIMIT` | `100` | Default max failed documents requeued by `POST /documents/reprocess-failed` | `backend/app/api/v1_documents.py` |
| `HEALTH_WORKER_PING_TIMEOUT_SECONDS` | `2.0` | Timeout waiting for Celery worker inspect replies | `backend/app/worker/celery_app.py` |
| `HEALTH_LLM_PROBE_ENABLED` | `false` | Whether `/health` sends a minimal live prompt to the LLM | `backend/app/api/health.py` |
| `SSE_POLL_INTERVAL_SECONDS` | `0.5` | DB poll cadence while streaming SSE document events | `backend/app/api/v1_documents.py` |
| `SSE_MAX_DURATION_SECONDS` | `300.0` | Maximum lifetime of an SSE event stream before server timeout | `backend/app/api/v1_documents.py` |

## 3. PostgreSQL 16 + pgvector & Schema

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `POSTGRES_USER` | `docintel` | Postgres role name | `docker-compose.yml`, `backend/app/core/config.py` |
| `POSTGRES_PASSWORD` | `docintel_dev_password` | Postgres password (redacted before persistence) | `docker-compose.yml`, `backend/app/core/redaction.py` |
| `POSTGRES_DB` | `docintel` | Primary database name | `docker-compose.yml`, `backend/app/core/config.py` |
| `POSTGRES_HOST` | `localhost` | Database hostname | `docker-compose.yml`, `backend/app/core/config.py` |
| `POSTGRES_PORT` | `5432` | Database TCP port | `docker-compose.yml`, `backend/app/core/config.py` |
| `DATABASE_URL` | `postgresql+psycopg://docintel:...@localhost:5432/docintel` | SQLAlchemy connection DSN (redacted before persistence) | `backend/app/db/session.py`, `backend/alembic/env.py` |
| `DB_POOL_SIZE` | `10` | SQLAlchemy steady connection pool size | `backend/app/db/session.py` |
| `DB_MAX_OVERFLOW` | `20` | Extra connections allowed above `DB_POOL_SIZE` under burst load | `backend/app/db/session.py` |
| `DB_POOL_TIMEOUT_SECONDS` | `30` | Seconds to wait for a pooled DB connection before failing | `backend/app/db/session.py` |
| `DB_POOL_RECYCLE_SECONDS` | `1800` | Recycle pooled connections after N seconds to prevent stale sockets | `backend/app/db/session.py` |
| `DB_ECHO` | `false` | Enable SQLAlchemy SQL statement echoing | `backend/app/db/session.py` |
| `DB_LIST_DEFAULT_LIMIT` | `50` | Default page size for list queries | `backend/app/repositories/inputs.py` |
| `DB_LIST_MAX_LIMIT` | `500` | Maximum allowed page size for list/reprocess queries | `backend/app/repositories/inputs.py`, `backend/app/api/v1_documents.py` |
| `SEARCH_FTS_CONFIG` | `english` | PostgreSQL `tsvector` text-search dictionary | `backend/app/db/models/page.py`, `embedding.py`, `repositories/embeddings.py` |
| `PGVECTOR_HNSW_M` | `16` | HNSW graph neighbors per node (schema/migration setting) | `backend/app/db/models/embedding.py`, `backend/alembic/versions/` |
| `PGVECTOR_HNSW_EF_CONSTRUCTION` | `64` | HNSW index build search width (>= `2 * PGVECTOR_HNSW_M`) | `backend/app/db/models/embedding.py`, `backend/alembic/versions/` |
| `PGVECTOR_HNSW_EF_SEARCH` | `40` | Per-query HNSW `ef_search` recall parameter | `backend/app/repositories/embeddings.py` |

## 4. Secret Redaction

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `REDACTION_PLACEHOLDER` | `[REDACTED]` | Replacement token for secrets/DSNs in stored prompts/errors | `backend/app/core/redaction.py` |
| `REDACTION_MIN_SECRET_LENGTH` | `8` | Minimum secret string length eligible for exact-match scrubbing | `backend/app/core/redaction.py` |

## 5. Redis & Celery Worker

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `REDIS_HOST` | `localhost` | Redis hostname | `backend/app/core/config.py`, `docker-compose.yml` |
| `REDIS_PORT` | `6379` | Redis TCP port | `backend/app/core/config.py`, `docker-compose.yml` |
| `REDIS_DB` | `0` | Redis logical database index | `backend/app/core/config.py` |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis URL for API rate limiter & health probes | `backend/app/main.py`, `backend/app/worker/celery_app.py` |
| `REDIS_SOCKET_TIMEOUT_SECONDS` | `3.0` | Connect and read timeout for Redis operations | `backend/app/main.py`, `backend/app/worker/celery_app.py`, `backend/app/worker/tasks.py` |
| `REDIS_MAX_CONNECTIONS` | `20` | Connection pool ceiling for Redis clients | `backend/app/main.py`, `backend/app/worker/celery_app.py`, `backend/app/worker/tasks.py` |
| `CELERY_BROKER_URL` | `redis://localhost:6379/0` | Celery broker URL | `backend/app/worker/celery_app.py`, `backend/app/worker/tasks.py` |
| `CELERY_RESULT_BACKEND` | `redis://localhost:6379/1` | Celery task result backend URL | `backend/app/worker/celery_app.py` |
| `CELERY_WORKER_CONCURRENCY` | `2` | Worker process/thread concurrency | `backend/app/worker/celery_app.py`, `docker-compose.yml` |
| `CELERY_WORKER_PREFETCH_MULTIPLIER` | `1` | Tasks prefetched per worker slot (keeps long OCR tasks fair) | `backend/app/worker/celery_app.py` |
| `CELERY_WORKER_MAX_TASKS_PER_CHILD` | `50` | Recycle Celery worker processes after N tasks to bound native C/PyTorch memory | `backend/app/worker/celery_app.py` |
| `CELERY_TASK_SOFT_TIME_LIMIT_SECONDS` | `3600` | Soft task timeout (`SoftTimeLimitExceeded`) | `backend/app/worker/celery_app.py` |
| `CELERY_TASK_TIME_LIMIT_SECONDS` | `3900` | Hard task kill timeout (must exceed soft limit) | `backend/app/worker/celery_app.py` |
| `CELERY_MAX_RETRIES` | `3` | Automatic Celery task retries on transient DB/Redis faults | `backend/app/worker/tasks.py` |
| `CELERY_RETRY_BACKOFF_BASE_SECONDS` | `5` | Exponential retry backoff base delay in seconds | `backend/app/worker/tasks.py` |
| `CELERY_RETRY_BACKOFF_MAX_SECONDS` | `120` | Maximum retry backoff cap in seconds | `backend/app/worker/tasks.py` |
| `CELERY_DEAD_LETTER_QUEUE` | `docintel:dead_letter` | Redis list key storing exhausted-retry task payloads | `backend/app/worker/tasks.py`, `backend/app/worker/celery_app.py` |
| `DEAD_LETTER_MAX_ERROR_CHARS` | `1000` | Maximum truncated characters persisted per dead-letter error message | `backend/app/worker/tasks.py` |

## 6. File Uploads & Ingestion Limits

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `UPLOAD_DIR` | `/data/uploads` | Base directory for persisted uploaded files | `backend/app/ingestion/storage.py`, `backend/app/api/v1_documents.py`, `backend/app/api/documents.py` |
| `MAX_UPLOAD_SIZE_MB` | `100` | Maximum per-file upload size in MiB | `backend/app/ingestion/storage.py`, `backend/app/main.py`, `backend/app/pipelines/file_router.py` |
| `UPLOAD_MULTIPART_OVERHEAD_BYTES` | `1048576` | Extra request-body allowance above `MAX_UPLOAD_SIZE_MB` for multipart headers | `backend/app/main.py` |
| `UPLOAD_CHUNK_SIZE_BYTES` | `1048576` | Streaming read/write chunk size while hashing/storing uploads | `backend/app/ingestion/storage.py` |
| `UPLOAD_SNIFF_BYTES` | `65536` | Prefix bytes inspected for magic-byte / CSV detection | `backend/app/ingestion/storage.py`, `backend/app/pipelines/file_router.py` |
| `MAX_FILENAME_LENGTH` | `255` | Maximum sanitized filename length | `backend/app/ingestion/storage.py`, `backend/app/ingestion/filenames.py` |
| `MAX_PDF_PAGES` | `1500` | Hard upper bound on accepted PDF pages | `backend/app/pipelines/pdf_pipeline.py` |
| `ALLOWED_MIME_TYPES` | `application/pdf,image/png,image/jpeg,image/tiff,text/csv,...xlsx,...xls` | Allowed upload MIME types enforced after content sniffing | `backend/app/ingestion/storage.py`, `backend/app/pipelines/file_router.py` |

## 7. PDF, OCR & Spreadsheet Processing

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `PDF_PAGE_BATCH_SIZE` | `20` | Pages processed per batch (bounds memory on 1,000+ page PDFs) | `backend/app/pipelines/pdf_pipeline.py` |
| `PDF_MIN_DIGITAL_TEXT_CHARS_PER_PAGE` | `30` | Minimum characters before falling back to page OCR | `backend/app/pipelines/pdf_pipeline.py` |
| `PDF_MAX_GARBLED_CHAR_RATIO` | `0.15` | Garbled character threshold triggering per-page OCR fallback | `backend/app/pipelines/pdf_pipeline.py` |
| `PDF_MIN_ALNUM_RATIO` | `0.45` | Minimum alphanumeric ratio required to trust digital PDF text | `backend/app/pipelines/pdf_pipeline.py` |
| `OCR_DPI` | `300` | Rasterization DPI when rendering PDF pages for OCR | `backend/app/pipelines/pdf_pipeline.py`, `backend/app/pipelines/image_pipeline.py` |
| `OCR_LANGUAGE` | `eng` | Tesseract language pack(s), e.g. `eng` or `eng+deu` | `backend/app/pipelines/image_pipeline.py` |
| `OCR_OEM` | `1` | Tesseract OCR Engine Mode (`0`–`3`) | `backend/app/pipelines/image_pipeline.py` |
| `OCR_PSM` | `3` | Tesseract Page Segmentation Mode (`0`–`13`) | `backend/app/pipelines/image_pipeline.py` |
| `OCR_GRAYSCALE_ENABLED` | `true` | Toggle grayscale conversion before OCR | `backend/app/pipelines/image_pipeline.py` |
| `OCR_UPSCALE_ENABLED` | `true` | Toggle bicubic upscaling on low-DPI/low-width images | `backend/app/pipelines/image_pipeline.py` |
| `OCR_MIN_DPI_FOR_UPSCALE` | `200` | Source DPI threshold below which upscaling runs | `backend/app/pipelines/image_pipeline.py` |
| `OCR_TARGET_DPI` | `300` | Target DPI when upscaling low-DPI images | `backend/app/pipelines/image_pipeline.py` |
| `OCR_UPSCALE_MIN_WIDTH_PX` | `1200` | Minimum pixel width when source DPI metadata is absent | `backend/app/pipelines/image_pipeline.py` |
| `OCR_UPSCALE_MAX_FACTOR` | `3.0` | Maximum upscale multiplier cap | `backend/app/pipelines/image_pipeline.py` |
| `OCR_DESKEW_ENABLED` | `true` | Toggle OpenCV skew estimation & rotation | `backend/app/pipelines/image_pipeline.py` |
| `OCR_DESKEW_MIN_ANGLE_DEGREES` | `0.1` | Ignore tiny skew estimates below this threshold (degrees) | `backend/app/pipelines/image_pipeline.py` |
| `OCR_DESKEW_MAX_ANGLE_DEGREES` | `15.0` | Maximum absolute rotation angle allowed for deskew | `backend/app/pipelines/image_pipeline.py` |
| `OCR_DENOISE_ENABLED` | `true` | Toggle OpenCV `fastNlMeansDenoising` | `backend/app/pipelines/image_pipeline.py` |
| `OCR_DENOISE_STRENGTH` | `10` | Denoising filter strength `h` (`1`–`50`) | `backend/app/pipelines/image_pipeline.py` |
| `OCR_ADAPTIVE_THRESHOLD_ENABLED` | `true` | Toggle Gaussian adaptive binarization | `backend/app/pipelines/image_pipeline.py` |
| `OCR_ADAPTIVE_BLOCK_SIZE` | `31` | Odd block size (`>= 3`) for adaptive thresholding | `backend/app/pipelines/image_pipeline.py` |
| `OCR_ADAPTIVE_C` | `10` | Constant subtracted from local mean during adaptive threshold | `backend/app/pipelines/image_pipeline.py` |
| `OCR_TIMEOUT_SECONDS` | `120` | Per-page Tesseract subprocess timeout | `backend/app/pipelines/image_pipeline.py` |
| `OCR_MIN_CONFIDENCE_WARNING` | `0.65` | Threshold below which OCR pages trigger `LOW_OCR_CONFIDENCE` | `backend/app/pipeline/runner.py`, `backend/app/api/v1_documents.py` |
| `IMAGE_MAX_PIXELS` | `100000000` | Decompression-bomb pixel cap for Pillow/OpenCV image loading | `backend/app/pipelines/image_pipeline.py` |
| `SPREADSHEET_MAX_ROWS_PER_SHEET` | `50000` | Row cap per sheet before marking truncated | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `SPREADSHEET_MAX_SHEETS` | `50` | Maximum sheets accepted per workbook | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `SPREADSHEET_MAX_UNCOMPRESSED_MB` | `100` | Zip-bomb uncompressed size cap (MiB) for XLSX archives | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `SPREADSHEET_MAX_COMPRESSION_RATIO` | `100.0` | Zip-bomb per-entry inflation ratio cap for XLSX archives | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `SPREADSHEET_HEADER_SCAN_ROWS` | `10` | Candidate top rows scanned to detect table header row | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `SPREADSHEET_CSV_ENCODINGS` | `utf-8-sig,utf-8,cp1252,latin-1` | Ordered candidate encodings probed for CSV files | `backend/app/pipelines/spreadsheet_pipeline.py`, `backend/app/pipelines/file_router.py` |
| `SPREADSHEET_CSV_DELIMITERS` | `,;|\t` | Allowed delimiters probed when sniffing CSVs | `backend/app/pipelines/spreadsheet_pipeline.py`, `backend/app/pipelines/file_router.py` |
| `SPREADSHEET_CSV_SNIFF_LINES` | `20` | Non-empty lines sampled for CSV delimiter sniffing | `backend/app/pipelines/spreadsheet_pipeline.py` |
| `CSV_MIN_PRINTABLE_RATIO` | `0.95` | Minimum printable character ratio required to treat bytes as CSV | `backend/app/pipelines/file_router.py` |

## 8. Chunking, Embeddings & Search

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `EMBEDDING_MODEL_NAME` | `sentence-transformers/all-MiniLM-L6-v2` | Local `sentence-transformers` model for semantic vectors | `backend/app/processing/embeddings.py`, `docker-compose.yml` |
| `EMBEDDING_DIMENSION` | `384` | Vector dimensionality matching DB schema | `backend/app/db/models/embedding.py`, `backend/app/repositories/embeddings.py` |
| `EMBEDDING_BATCH_SIZE` | `32` | Batch size passed to `SentenceTransformer.encode` | `backend/app/processing/embeddings.py` |
| `EMBEDDING_DEVICE` | `cpu` | Inference device (`cpu`, `cuda`, `mps`) | `backend/app/processing/embeddings.py` |
| `EMBEDDING_CACHE_DIR` | `/models` | Model cache directory | `backend/app/processing/embeddings.py`, `docker-compose.yml` |
| `EMBEDDING_ASYNC_AFTER_EXTRACTION` | `true` | Dispatch `documents.embed` Celery task asynchronously after extraction | `backend/app/worker/tasks.py` |
| `CHUNK_SIZE_CHARS` | `1000` | Target text chunk size for search indexing | `backend/app/processing/chunking.py` |
| `CHUNK_OVERLAP_CHARS` | `150` | Overlap characters between adjacent chunks | `backend/app/processing/chunking.py` |
| `SEARCH_DEFAULT_TOP_K` | `10` | Default search results returned when `top_k` is omitted | `backend/app/api/search.py`, `backend/app/search/hybrid.py` |
| `SEARCH_MAX_TOP_K` | `50` | Maximum allowed `top_k` query parameter | `backend/app/api/search.py`, `backend/app/repositories/embeddings.py` |
| `SEARCH_SEMANTIC_WEIGHT` | `0.7` | Weight on vector cosine RRF score in hybrid search | `backend/app/search/hybrid.py`, `backend/app/api/search.py` |
| `SEARCH_KEYWORD_WEIGHT` | `0.3` | Weight on PostgreSQL FTS RRF score in hybrid search | `backend/app/search/hybrid.py`, `backend/app/api/search.py` |
| `SEARCH_RRF_K` | `60` | Reciprocal Rank Fusion dampening constant `k` | `backend/app/search/hybrid.py` |
| `SEARCH_CANDIDATE_MULTIPLIER` | `4` | Per-retriever candidate multiplier before RRF fusion | `backend/app/search/hybrid.py` |
| `SEARCH_MAX_QUERY_LENGTH` | `500` | Maximum allowed search query string length | `backend/app/repositories/embeddings.py` |
| `SEARCH_SNIPPET_MAX_CHARS` | `240` | Maximum highlighted snippet length returned per hit | `backend/app/search/snippets.py` |
| `SEARCH_HIGHLIGHT_START_TAG` | `<mark>` | Opening HTML tag around highlighted snippet terms (XSS-escaped context) | `backend/app/search/snippets.py`, `backend/app/repositories/embeddings.py` |
| `SEARCH_HIGHLIGHT_STOP_TAG` | `</mark>` | Closing HTML tag around highlighted snippet terms | `backend/app/search/snippets.py`, `backend/app/repositories/embeddings.py` |

## 9. LLM Provider, Extraction & Hallucination Guard

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `LLM_PROVIDER` | `gemini` | Active LLM backend selector | `backend/app/extraction/providers.py` |
| `GEMINI_API_KEY` | `replace-with-your-gemini-api-key` | Gemini API credential (auto-redacted) | `backend/app/extraction/providers.py`, `backend/app/core/redaction.py` |
| `GEMINI_USE_VERTEXAI` | `false` | Use Vertex AI Express mode when `true` | `backend/app/extraction/providers.py` |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Target Gemini model ID | `backend/app/extraction/providers.py`, `backend/app/api/health.py` |
| `LLM_TIMEOUT_SECONDS` | `60` | Per-request LLM HTTP timeout | `backend/app/extraction/providers.py` |
| `LLM_MAX_RETRIES` | `3` | Retry attempts on transient LLM/JSON errors | `backend/app/extraction/llm_extraction.py` |
| `LLM_RETRY_BACKOFF_SECONDS` | `2.0` | Initial exponential backoff base between LLM retries | `backend/app/extraction/llm_extraction.py` |
| `LLM_RETRY_BACKOFF_MAX_SECONDS` | `30.0` | Maximum delay cap between LLM retries | `backend/app/extraction/llm_extraction.py` |
| `LLM_TEMPERATURE` | `0.0` | Sampling temperature passed to provider | `backend/app/extraction/providers.py` |
| `LLM_MAX_OUTPUT_TOKENS` | `4096` | Maximum output token budget per LLM response | `backend/app/extraction/providers.py` |
| `LLM_MAX_INPUT_CHARS` | `60000` | Prompt character budget before chunked/truncated handling | `backend/app/extraction/chunking.py`, `backend/app/extraction/llm_extraction.py` |
| `LLM_REPAIR_MAX_BAD_OUTPUT_CHARS` | `2000` | Maximum malformed output excerpt included in JSON repair prompt | `backend/app/extraction/llm_extraction.py` |
| `EXTRACTION_HALLUCINATION_CONFIDENCE_PENALTY` | `0.35` | Confidence reduction applied when evidence snippet is not found in source text | `backend/app/extraction/postprocess.py` |
| `EXTRACTION_UNGROUNDED_CONFIDENCE_CAP` | `0.35` | Upper confidence cap on ungrounded field values | `backend/app/extraction/postprocess.py` |
| `EXTRACTION_MULTI_INVOICE_ENABLED` | `true` | Enable multi-invoice boundary splitting across multi-page PDFs | `backend/app/extraction/chunking.py`, `backend/app/extraction/llm_extraction.py` |
| `EXTRACTION_MAX_INVOICES_PER_DOCUMENT` | `25` | Cap on segmented invoices extracted per file | `backend/app/extraction/llm_extraction.py` |
| `EXTRACTION_MAX_CHUNKS_PER_INVOICE` | `5` | Cap on prompt chunks merged per single invoice | `backend/app/extraction/llm_extraction.py` |
| `EXTRACTION_CHUNK_OVERLAP_PAGES` | `0` | Page overlap when chunking long documents | `backend/app/extraction/chunking.py` |
| `EXTRACTION_SPREADSHEET_HEURISTICS_ENABLED` | `true` | Prefer deterministic column-mapping heuristics before LLM fallback | `backend/app/extraction/spreadsheet_extractor.py` |
| `EXTRACTION_SPREADSHEET_HEURISTIC_MIN_CONFIDENCE` | `0.80` | Minimum heuristic score required to skip LLM fallback | `backend/app/extraction/spreadsheet_extractor.py` |

## 10. Validation Rules & Confidence Cutoffs

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `EXTRACTION_CONFIDENCE_CUTOFF` | `0.70` | Minimum extraction/field confidence; lower values trigger `needs_review` / `LOW_CONFIDENCE_FIELD` | `backend/app/validation/rules.py`, `backend/app/validation/engine.py` |
| `EXTRACTION_LOW_CONFIDENCE_WARNING` | `0.85` | Advisory warning threshold for borderline field confidence | `backend/app/validation/rules.py` |
| `VALIDATION_AMOUNT_TOLERANCE` | `0.02` | Allowed Decimal rounding tolerance (`subtotal + tax` vs `total`, line-item math, near-duplicates) | `backend/app/validation/rules.py` |
| `VALIDATION_TAX_RATE_MIN` | `0` | Minimum non-suspicious tax fraction | `backend/app/validation/rules.py` |
| `VALIDATION_TAX_RATE_MAX` | `0.35` | Maximum non-suspicious tax fraction before raising `TAX_RATE_SUSPICIOUS` | `backend/app/validation/rules.py` |
| `VALIDATION_ALLOW_FUTURE_DATE_DAYS` | `1` | Days ahead of `today` tolerated before flagging future `INVALID_DATE` | `backend/app/validation/rules.py` |
| `VALIDATION_REQUIRED_FIELDS` | `invoice_number,invoice_date,supplier_name,total` | Comma-separated required extraction fields (`MISSING_REQUIRED_FIELD`) | `backend/app/validation/rules.py` |
| `VALIDATION_SOURCE_GROUNDING_ENABLED` | `true` | Enable source-text presence check (`VALUE_NOT_IN_SOURCE`) | `backend/app/validation/rules.py` |
| `VALIDATION_ALLOW_NEGATIVE_AMOUNTS` | `false` | Permit negative invoice amounts (e.g. credit notes) when `true` | `backend/app/validation/rules.py` |
| `VALIDATION_MAX_AMOUNT` | `1000000000` | Magnitude sanity cap on money totals (`INVALID_NUMERIC`) | `backend/app/validation/rules.py` |
| `VALIDATION_MAX_QUANTITY` | `1000000` | Magnitude sanity cap on line-item quantity (`INVALID_NUMERIC`) | `backend/app/validation/rules.py` |
| `VALIDATION_MIN_INVOICE_YEAR` | `1990` | Earliest plausible invoice year (`INVALID_DATE`) | `backend/app/validation/rules.py` |
| `VALIDATION_MAX_PAST_DATE_DAYS` | `3650` | Maximum days in the past before flagging implausible `INVALID_DATE` | `backend/app/validation/rules.py` |

## 11. Frontend Build & Runtime Settings

| Setting | Default | Purpose | Where Used |
|---|---|---|---|
| `VITE_API_BASE_URL` | `/api` | Base URL prefix for frontend API requests | `frontend/src/config.ts`, `frontend/vite.config.ts` |
| `VITE_API_PROXY_TARGET` | `http://localhost:8000` | Vite dev server proxy target for `/api` | `frontend/vite.config.ts`, `docker-compose.yml` |
| `VITE_HEALTH_POLL_INTERVAL_MS` | `15000` | Polling interval (ms) for system status panel | `frontend/src/config.ts`, `frontend/src/components/InspectorPage.tsx` |
| `VITE_DOCUMENTS_POLL_INTERVAL_MS` | `3000` | Polling interval (ms) fallback on dashboard list | `frontend/src/config.ts`, `frontend/src/components/DashboardPage.tsx` |
| `VITE_DOCUMENTS_PAGE_SIZE` | `20` | Default documents per page in dashboard UI | `frontend/src/config.ts`, `frontend/src/components/DashboardPage.tsx` |
| `VITE_PAGES_PAGE_SIZE` | `5` | Default pages fetched per batch in document detail/raw inspector | `frontend/src/config.ts`, `frontend/src/components/DocumentDetailPage.tsx` |
| `VITE_SEARCH_DEFAULT_TOP_K` | `10` | Default search result limit in Search UI | `frontend/src/config.ts`, `frontend/src/components/SearchPanel.tsx` |
| `NGINX_CLIENT_MAX_BODY_SIZE` | `101m` | Nginx proxy max body size matching `MAX_UPLOAD_SIZE_MB` + multipart overhead | `docker-compose.yml`, `frontend/Dockerfile` |
