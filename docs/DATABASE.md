# Database Schema & ER Diagram

PostgreSQL 16 + `pgvector`. The schema is defined by the SQLAlchemy 2 models in
[`backend/app/db/models/`](../backend/app/db/models/) and created by the Alembic migrations
[`0001_initial_schema`](../backend/alembic/versions/20261204_0001_initial_schema.py),
[`0002_users_and_chunk_pages`](../backend/alembic/versions/20261204_0002_users_and_chunk_pages.py),
[`0003_security_perf_indexes`](../backend/alembic/versions/20261204_0003_security_perf_indexes.py),
[`0004_document_files`](../backend/alembic/versions/20261205_0004_document_files.py), and
[`0005_user_signup_ownership`](../backend/alembic/versions/20261210_0005_user_signup_and_ownership.py).
Verified against live PostgreSQL 16 (`psql \d+` on Neon `0005_user_signup_ownership (head)`).

![Database ER Diagram](images/database_er.svg)
An integration test asserts the two never diverge (columns, types, indexes, FKs, and every
constraint name).

> To see the exact DDL the migration emits, without a database:
> `cd backend && .venv/bin/alembic upgrade head --sql`

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o{ DOCUMENTS : "owns"
    DOCUMENTS ||--o| DOCUMENT_FILES : "persists raw bytes"
    DOCUMENTS ||--o{ DOCUMENT_PAGES : "has pages"
    DOCUMENTS ||--o{ EXTRACTIONS : "has versions"
    DOCUMENTS ||--o{ VALIDATION_ISSUES : "has issues"
    DOCUMENTS ||--o{ PROCESSING_HISTORY : "has stage log"
    DOCUMENTS ||--o{ EMBEDDINGS : "has chunks"
    EXTRACTIONS ||--o{ VALIDATION_ISSUES : "raised against"

    DOCUMENTS {
        uuid id PK
        uuid owner_id FK "indexed, SET NULL"
        varchar original_filename
        text stored_path UK
        varchar mime_type
        bigint size_bytes
        varchar sha256 "indexed"
        varchar status "indexed"
        int page_count
        text error_message
        timestamptz created_at
        timestamptz updated_at
    }
    DOCUMENT_PAGES {
        uuid id PK
        uuid document_id FK
        int page_number
        text extracted_text
        varchar extraction_method
        float ocr_confidence
        tsvector text_search "generated, GIN"
        timestamptz created_at
    }
    EXTRACTIONS {
        uuid id PK
        uuid document_id FK
        int version
        varchar invoice_number "indexed"
        date invoice_date "indexed"
        varchar supplier_name "indexed"
        varchar customer_name
        numeric subtotal "18,4"
        numeric tax "18,4"
        numeric total "18,4"
        varchar currency
        jsonb line_items
        jsonb field_confidences
        text raw_llm_prompt "redacted"
        text raw_llm_output "redacted"
        bool is_manual_correction
        varchar corrected_by
        timestamptz created_at
    }
    VALIDATION_ISSUES {
        uuid id PK
        uuid document_id FK
        uuid extraction_id FK
        varchar rule_code "indexed"
        varchar severity
        varchar field
        text message
        bool resolved
        timestamptz created_at
    }
    PROCESSING_HISTORY {
        uuid id PK
        uuid document_id FK
        varchar stage
        varchar status
        timestamptz started_at
        timestamptz finished_at
        int duration_ms
        int attempt
        text error "redacted"
        jsonb details
    }
    EMBEDDINGS {
        uuid id PK
        uuid document_id FK
        int chunk_index
        int page_number
        text chunk_text
        vector embedding "dim from EMBEDDING_DIMENSION, HNSW"
        varchar embedding_model
        tsvector text_search "generated, GIN"
        timestamptz created_at
    }
    USERS {
        uuid id PK
        varchar username UK
        varchar password_hash "bcrypt"
        bool is_active
        timestamptz created_at
    }
```

All foreign keys are `ON DELETE CASCADE`: deleting a document removes everything derived from it.

---

## 2. Tables

### `documents`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | `gen_random_uuid()` |
| `original_filename` | VARCHAR(255) | sanitized display name only; never used as a path |
| `stored_path` | TEXT UNIQUE | server-generated path |
| `mime_type` | VARCHAR(127) | detected from magic bytes |
| `size_bytes` | BIGINT | CHECK ≥ 0 |
| `sha256` | VARCHAR(64) | CHECK `^[0-9a-f]{64}$`; **not unique** (re-uploads allowed and detectable) |
| `status` | VARCHAR(32) | CHECK in `queued, processing, completed, failed, needs_review`; default `queued` |
| `page_count` | INT NULL | CHECK ≥ 0 |
| `error_message` | TEXT NULL | CHECK: required when `status = 'failed'` |
| `created_at`, `updated_at` | TIMESTAMPTZ | `updated_at` maintained by trigger `trg_documents_set_updated_at` (also for manual edits) |

Indexes: `ix_documents_sha256`, `ix_documents_status`, `ix_documents_created_at`, `ix_documents_status_created_at`.

Allowed status transitions (enforced by the repository with a row lock):

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> processing
    queued --> failed
    processing --> completed
    processing --> needs_review
    processing --> failed
    processing --> queued : worker lost / re-enqueued
    needs_review --> completed
    needs_review --> processing
    needs_review --> failed
    completed --> processing : reprocess
    completed --> needs_review
    failed --> queued : explicit retry
```

### `document_pages`
| Column | Type | Notes |
|---|---|---|
| `document_id` | UUID FK | |
| `page_number` | INT | CHECK ≥ 1; UNIQUE (`document_id`, `page_number`) → batch writes are idempotent upserts |
| `extracted_text` | TEXT | NUL bytes stripped (PostgreSQL cannot store them) |
| `extraction_method` | VARCHAR(16) | CHECK in `digital, ocr, spreadsheet` |
| `ocr_confidence` | FLOAT NULL | CHECK 0–1, and **must be NULL unless method = `ocr`** (no invented confidences) |
| `text_search` | TSVECTOR | `GENERATED ALWAYS AS (to_tsvector(<SEARCH_FTS_CONFIG>, extracted_text)) STORED` |

Indexes: `ix_document_pages_text_search` (GIN).

### `extractions`
Append-only and versioned: a re-extraction or manual correction inserts version *n+1*; nothing is overwritten.

| Column | Type | Notes |
|---|---|---|
| `version` | INT | CHECK ≥ 1; UNIQUE (`document_id`, `version`) |
| `invoice_number` | VARCHAR(128) NULL | indexed |
| `invoice_date` | DATE NULL | indexed |
| `supplier_name` | VARCHAR(255) NULL | indexed |
| `customer_name` | VARCHAR(255) NULL | |
| `subtotal`, `tax`, `total` | **NUMERIC(18,4)** NULL | exact decimals; floats are rejected before reaching the DB |
| `currency` | VARCHAR(3) NULL | CHECK `^[A-Z]{3}$` (ISO 4217) |
| `line_items` | JSONB | CHECK is array; amounts stored as **decimal strings** (`"100.00"`), never JSON floats |
| `field_confidences` | JSONB | CHECK is object; `{field: {"confidence": 0..1, "reason": str|null}}` |
| `raw_llm_prompt`, `raw_llm_output` | TEXT NULL | **secret-redacted before insert** |
| `is_manual_correction` | BOOL | |
| `corrected_by` | VARCHAR(255) NULL | CHECK: required when `is_manual_correction` |

Indexes: `ix_extractions_invoice_number`, `ix_extractions_supplier_name`, `ix_extractions_invoice_date`, `ix_extractions_total`.

Honesty contract (enforced at the persistence boundary, `ExtractionCreate`): every one of
`invoice_number, invoice_date, supplier_name, customer_name, subtotal, tax, total, currency,
line_items` must have a `field_confidences` entry, and **every null/empty field must carry a
non-empty `reason`**. Example:

```json
{
  "invoice_number": {"confidence": 0.97, "reason": null},
  "customer_name":  {"confidence": 0.0,  "reason": "No customer block on the document"}
}
```

### `validation_issues`
| Column | Type | Notes |
|---|---|---|
| `extraction_id` | UUID FK NULL | pins the issue to the extraction version it was raised against |
| `rule_code` | VARCHAR(64) | e.g. `TOTAL_MISMATCH`; indexed |
| `severity` | VARCHAR(16) | CHECK in `error, warning, info` |
| `field` | VARCHAR(128) NULL | |
| `message` | TEXT | |
| `resolved` | BOOL | default false |

Indexes: `ix_validation_issues_document_resolved`, `ix_validation_issues_rule_code`, `ix_validation_issues_extraction_id`.

### `processing_history`
One row per **attempt** of each pipeline stage (Rule 12).

| Column | Type | Notes |
|---|---|---|
| `stage` | VARCHAR(64) | e.g. `text_extraction`, `llm_extraction` |
| `status` | VARCHAR(16) | CHECK in `started, succeeded, failed, retrying, skipped` |
| `started_at`, `finished_at` | TIMESTAMPTZ | CHECK `finished_at ≥ started_at`; CHECK `finished_at IS NULL` ⇔ `status = 'started'` |
| `duration_ms` | INT NULL | CHECK ≥ 0 |
| `attempt` | INT | CHECK ≥ 1 |
| `error` | TEXT NULL | CHECK: required for `failed`/`retrying`; secret-redacted |
| `details` | JSONB | small content-free result summary (counts, method, model) |

Indexes: `ix_processing_history_document_started`, `ix_processing_history_stage_status`.

### `embeddings`
| Column | Type | Notes |
|---|---|---|
| `chunk_index` | INT | CHECK ≥ 0; UNIQUE (`document_id`, `chunk_index`) |
| `page_number` | INT NULL | CHECK ≥ 1; lets search hits cite their source page |
| `chunk_text` | TEXT | |
| `embedding` | VECTOR(`EMBEDDING_DIMENSION`) | default 384; length validated before insert |
| `embedding_model` | VARCHAR(255) | which model produced the vector (reproducibility) |
| `text_search` | TSVECTOR | generated from `chunk_text` |

Indexes: `ix_embeddings_embedding_hnsw` (`hnsw (embedding vector_cosine_ops) WITH (m, ef_construction)`),
`ix_embeddings_text_search` (GIN).

### `users`
| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | `gen_random_uuid()` |
| `username` | VARCHAR(64) UNIQUE | CHECK `^[A-Za-z0-9_.@-]{3,64}$` |
| `email` | VARCHAR(255) NULL | Case-insensitive partial UNIQUE index `uq_users_email_lower` (`lower(email) WHERE email IS NOT NULL`); CHECK `position('@' in email) > 1` |
| `full_name` | VARCHAR(120) NULL | Optional display name captured at signup |
| `role` | VARCHAR(32) | default `'user'`; CHECK `role IN ('admin', 'user')` (`admin` sees all workspace docs; `user` sees only `documents.owner_id = user.id`) |
| `password_hash` | VARCHAR(255) | bcrypt hash of SHA-256 prehashed password |
| `is_active` | BOOL | default `true` |
| `created_at` | TIMESTAMPTZ | |

### `document_files` (Migration `0004_document_files`)
| Column | Type | Notes |
|---|---|---|
| `document_id` | UUID PK, FK | `REFERENCES documents(id) ON DELETE CASCADE` |
| `content` | BYTEA | Raw uploaded file bytes persisted up to `MAX_DB_FILE_STORE_MB` (default `10 MB`) so previews and reprocessing survive ephemeral container restarts |
| `created_at` | TIMESTAMPTZ | default `now()` |

> **Schema Verification (`psql \d+`):** Verified on live Neon PostgreSQL 16 (`0005_user_signup_ownership (head)`): 9 relations (`alembic_version`, `users`, `documents`, `document_files`, `document_pages`, `extractions`, `validation_issues`, `processing_history`, `embeddings`) with all indexes (`ix_documents_owner_id`, `uq_users_email_lower`, `ix_embeddings_embedding_hnsw`, `ix_embeddings_text_search`) and triggers (`trg_documents_set_updated_at`) confirmed present.

---

## 3. Design Notes

1. **Money is NUMERIC, end to end.** Columns are `NUMERIC(18,4)`; the input layer rejects Python
   floats and values with more than 4 decimal places (rejected, not rounded, so data is never
   silently altered); JSONB line items store decimal strings.
2. **Enums as VARCHAR + CHECK, not native PG ENUM.** Same integrity, but adding a status later is a
   one-line constraint change instead of `ALTER TYPE` gymnastics, and values are readable in any tool.
3. **Schema-level settings.** `EMBEDDING_DIMENSION`, `SEARCH_FTS_CONFIG`, `PGVECTOR_HNSW_M`, and
   `PGVECTOR_HNSW_EF_CONSTRUCTION` are read from Settings by both the models and the migration.
   They are baked into the schema at migration time; changing them on an existing database needs
   a new migration (and a re-embed for the dimension). `PGVECTOR_HNSW_EF_SEARCH` is per-query.
4. **Bounded memory.** ORM collections on `Document` use `lazy="raise"` so a 1,000-page document can
   never be loaded implicitly; pages are written/read in batches (`upsert_pages`, `iter_page_batches`).
5. **Idempotent retries.** Pages and embeddings are upserted on their natural keys, so a retried
   Celery task re-writes a batch instead of duplicating it.
6. **Secrets never persisted.** `raw_llm_prompt`, `raw_llm_output`, and `processing_history.error`
   pass through `SecretRedactor` (exact match on configured secrets + credential patterns).
