# System Architecture & Design Decisions

## 1. End-to-End Pipeline Architecture

Every document flows through a deterministic, stage-observable asynchronous pipeline. Each stage records start time, end time, duration, attempt count, and sanitized metadata in `processing_history` and structured JSON logs (never logging raw document contents).

```mermaid
flowchart TD
    UI["React + Vite + TypeScript UI<br/>(TanStack Query + Tailwind)"]
    API["FastAPI API Gateway<br/>(Auth, CORS, Rate Limit, Pydantic v2)"]
    UploadVal["Upload & Security Validation<br/>(Magic Bytes, Size Limit, Filename Sanitization,<br/>SHA-256 Hash, Safe Storage Path)"]
    Reject["HTTP 4xx Rejection<br/>(Unsupported MIME / Empty / Oversized)"]
    Queue["Redis Broker + Celery Queue<br/>(Retries with Exponential Backoff)"]
    Router["Worker: Document Type Router<br/>(MIME & PDF Layer Inspection)"]

    subgraph Pipelines["Bounded-Memory Ingestion Pipelines"]
        PDFDigital["Digital PDF Pipeline<br/>(PyMuPDF in Page Batches)"]
        ImageOCR["Scanned PDF & Image Pipeline<br/>(OpenCV Deskew/Denoise + Tesseract OCR<br/>in Page Batches)"]
        SheetPipe["Spreadsheet Pipeline<br/>(pandas + openpyxl / xlrd<br/>Sheet & Row Bounds)"]
    end

    FailState["Explicit Failure State<br/>(Corrupt / Encrypted / Empty /<br/>OCR or LLM Exhausted Retries)"]
    ChunkEmbed["Chunking & Local Embeddings<br/>(sentence-transformers)"]
    Extract["Structured LLM Extraction<br/>(Swappable LLMProvider -> Gemini API,<br/>JSON Schema, null + confidence + reason)"]
    Validate["Deterministic Validation Engine<br/>(Required Fields, Confidence Cutoffs,<br/>Line-Item & Tax Math, Duplicate Invoices)"]
    DB[("PostgreSQL 16 + pgvector<br/>documents, document_pages,<br/>extractions, validation_issues,<br/>processing_history, embeddings")]
    Search["Hybrid Search API<br/>(pgvector HNSW Cosine + PostgreSQL FTS)"]
    DevTools["Dev Inspection Profile<br/>(Adminer, Flower, RedisInsight)"]

    UI -->|"Upload File"| API
    API --> UploadVal
    UploadVal -->|"Invalid"| Reject
    UploadVal -->|"Valid: Insert status=queued"| DB
    UploadVal -->|"Enqueue Task"| Queue
    Queue --> Router

    Router -->|"Digital PDF"| PDFDigital
    Router -->|"Scanned PDF / Image"| ImageOCR
    Router -->|"CSV / XLSX / XLS"| SheetPipe
    Router -->|"Corrupt / Password-Protected"| FailState

    PDFDigital -->|"Persist Page Batches"| DB
    ImageOCR -->|"Persist Page Batches"| DB
    SheetPipe -->|"Persist Sheet Batches"| DB

    PDFDigital --> ChunkEmbed
    ImageOCR --> ChunkEmbed
    SheetPipe --> ChunkEmbed

    PDFDigital --> Extract
    ImageOCR --> Extract
    SheetPipe --> Extract

    Extract -->|"Retries Exhausted / Invalid JSON"| FailState
    Extract --> Validate
    Validate --> DB
    ChunkEmbed --> DB
    FailState -->|"status=failed + error_message"| DB

    DB --> Search
    Search --> API
    API -->|"Poll Status, Results, Issues, Search"| UI

    DevTools -.->|"Inspect DB"| DB
    DevTools -.->|"Inspect Broker & Tasks"| Queue
```

## 2. Core Operational Guarantees

### Bounded-Memory Processing for Large PDFs (~1,000 Pages)
- The worker never loads all rendered page images or full document text arrays into RAM simultaneously.
- PDFs are iterated in configurable windows (`PDF_PAGE_BATCH_SIZE`, default `20` pages) via PyMuPDF (`fitz`).
- Each page is inspected for extractable text length (`PDF_MIN_DIGITAL_TEXT_CHARS_PER_PAGE`). Digital pages extract text directly; scanned pages render one page at a time at `OCR_DPI`, run OpenCV preprocessing + Tesseract, release the image buffer immediately, and flush the batch to `document_pages`.
- Pages are capped safely via `MAX_PDF_PAGES` (default `1500`) to prevent denial-of-service memory or CPU exhaustion.

### Honesty & Non-Fabrication Contract
- The LLM extraction prompt and Pydantic response contract forbid guessing missing values.
- Extracted values live in typed columns (`NUMERIC(18,4)` for money); each field also has a `field_confidences` entry `{ "confidence": <0.0..1.0>, "reason": <string | null> }`, and the persistence layer rejects any null field that lacks a reason (see [DATABASE.md](DATABASE.md)).
- Fields falling below `EXTRACTION_CONFIDENCE_CUTOFF` or missing from source text remain `null` with an explicit explanation and are surfaced in `validation_issues`.

### Failure Taxonomy (Explicit Handling)
Every error maps to a stable, machine-readable reason (e.g. `password_protected_pdf`) stored in `documents.error_message` and in the failing attempt's `processing_history.error` (both secret-redacted):
- **Synchronous upload rejections (4xx):** empty file (`empty_file`), size exceeded (`file_too_large`), magic-byte mismatch / unsupported format (`unsupported_mime_type`).
- **Asynchronous worker failures (`status = failed`):** corrupted archive/PDF (`corrupted_file`), encrypted PDF (`password_protected_pdf`), page limit exceeded (`page_limit_exceeded`), spreadsheet parse error (`spreadsheet_parse_error`), OCR runtime error (`ocr_failed`), LLM timeout or schema-invalid JSON after `LLM_MAX_RETRIES` exponential backoff attempts (`llm_timeout`, `llm_invalid_json`).

### Security Boundaries
- **Magic-byte validation:** File type detection inspects raw header bytes rather than trusting the uploaded filename extension or HTTP `Content-Type`.
- **Path traversal & filename hygiene:** Uploaded filenames are sanitized for display only (`original_filename`), while disk storage uses server-generated UUID paths under `UPLOAD_DIR` with resolved-path containment checks.
- **Database safety:** SQLAlchemy 2 parameterized queries exclusively; zero string-interpolated SQL.
- **Secrets & logging:** Credentials live only in `.env` (gitignored). The `structlog` pipeline includes a mandatory key-redaction processor that replaces any sensitive or document-text keys before emission.
- **API edge protections:** Strict CORS origins from `.env`, configurable rate limits (`RATE_LIMIT_REQUESTS_PER_MINUTE`, `RATE_LIMIT_UPLOAD_PER_MINUTE`), and API-key / JWT authentication.

---

## 3. Technology Choices & Trade-offs

| Layer | Chosen Technology | Why Chosen | Key Trade-offs & Mitigations |
|---|---|---|---|
| **Backend API** | Python 3.11, FastAPI, Pydantic v2, `pydantic-settings` | Native typing, automatic OpenAPI docs for manual inspection, fast JSON/schema validation, clean dependency injection for testing, and unified Python ecosystem for OCR/ML/data tools. | Python GIL limits CPU-bound concurrency inside a single API process. Mitigated by offloading all OCR, parsing, embedding, and LLM calls to Celery workers. |
| **ORM & Migrations** | SQLAlchemy 2 + Alembic | Explicit typed `Mapped[...]` models, strict parameterized queries, first-class PostgreSQL/JSONB/pgvector support, and reproducible versioned migrations. | Slightly more boilerplate than lightweight micro-ORMs, repaid in schema clarity, transaction control, and safe migrations. |
| **Queue & Broker** | Celery + Redis | Battle-tested task durability (`task_acks_late=True`), exponential retry backoff, soft/hard task time limits, independent worker scaling, and rich real-time inspection via Flower and RedisInsight. | Adds Redis and a worker process compared to FastAPI `BackgroundTasks`. Essential because OCR + LLM jobs can run minutes and must survive API restarts. |
| **Database & Vectors** | PostgreSQL 16 + `pgvector` | Single ACID datastore for relational metadata, raw page text, JSONB extraction payloads, validation issues, audit history, full-text `tsvector`, and HNSW vector embeddings. | Dedicated vector DBs (Qdrant/Pinecone) can scale to hundreds of millions of vectors faster, but introduce sync bugs, dual-write failure modes, and extra infra. PostgreSQL + pgvector gives transactional consistency and trivial SQL inspection for this workload. |
| **Digital PDF & OCR** | PyMuPDF + Tesseract (`pytesseract`) + OpenCV | PyMuPDF is fast and supports page-by-page streaming without full-doc memory spikes. OpenCV (grayscale, deskew, denoise, adaptive threshold) + Tesseract gives reproducible, zero-cost, privacy-preserving local OCR. | Local Tesseract trails commercial vision APIs on severe handwriting or warped scans. Mitigated via OpenCV preprocessing, per-page OCR confidence logging, and explicit `LOW_OCR_CONFIDENCE` warnings. |
| **Spreadsheets** | `pandas`, `openpyxl`, `xlrd` | Handles modern `.xlsx`, legacy `.xls`, and `.csv` consistently with schema/type inspection and bounded row chunking. | `pandas` can consume significant RAM on huge sheets. Mitigated with `SPREADSHEET_MAX_ROWS_PER_SHEET` and chunked/read-only iteration (`read_only=True` in openpyxl). |
| **LLM Extraction** | Gemini API behind `LLMProvider` interface | Gemini offers strong structured JSON output and large context windows at low latency/cost. Wrapping it behind an abstract `LLMProvider` keeps prompts, retries, and schema parsing provider-agnostic so Anthropic/OpenAI/local vLLM can be swapped via `.env`. | External API introduces latency, rate limits, and occasional malformed output. Mitigated with strict timeouts, exponential retry backoff, Pydantic validation, and marking exhausted jobs `failed` rather than fabricating data. |
| **Embeddings** | Local `sentence-transformers` (`all-MiniLM-L6-v2`) | Runs locally in the worker with zero per-token API cost, no external data leakage for chunk indexing, deterministic outputs across evaluation runs, and compact 384-dim vectors ideal for pgvector HNSW. | CPU embedding throughput is slower than GPU/hosted APIs and image build size is larger once installed. Mitigated via configurable `EMBEDDING_BATCH_SIZE` and cached model weights in a container volume. |
| **Frontend** | React + Vite + TypeScript + TanStack Query + Tailwind | Strict TypeScript contracts matching OpenAPI schemas, TanStack Query handles polling/caching/invalidation for async document jobs cleanly without boilerplate Redux, and Tailwind enables rapid, clean inspection UIs. | Static Nginx bundle in Docker Compose trades live HMR inside the container for fast, predictable startup. Developers needing HMR run `npm run dev` locally against the Dockerized API. |
| **Observability & Dev Infra** | Docker Compose + `dev` profile (Adminer, Flower, RedisInsight) + `structlog` | One-command startup (`make up`), instant visual inspection (`make dev-up`), and direct `localhost:5432` access for `psql`/DBeaver without writing custom debug scripts. | Keeping inspection tools behind `--profile dev` prevents unnecessary memory footprint during core runs or CI smoke tests while keeping them one command away. |
