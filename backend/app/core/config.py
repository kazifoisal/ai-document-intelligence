"""Typed application settings loaded from environment variables and .env.

Rule 10: Every threshold, limit, model name, URL, batch size, timeout,
tolerance, and confidence cutoff lives in this typed Settings class with
documented defaults mirrored in .env.example.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Mirrors app.repositories.inputs.EXTRACTED_FIELDS (kept here to avoid an import cycle).
_EXTRACTABLE_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
    "line_items",
)


class Settings(BaseSettings):
    """Centralized, validated runtime configuration for API and worker."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = Field(default="AI-Powered Document Intelligence System")
    app_version: str = Field(default="0.1.0")
    app_env: Literal["development", "staging", "production", "test"] = Field(default="development")
    debug: bool = Field(default=False)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(default="INFO")
    log_format: Literal["json", "console"] = Field(default="json")

    # API Server & Security
    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_key: str = Field(default="replace-with-your-api-key")
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")
    jwt_secret_key: str = Field(default="replace-with-strong-random-jwt-secret")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = Field(default="HS256")
    jwt_access_token_expire_minutes: int = Field(default=60, ge=1, le=10080)
    jwt_issuer: str = Field(default="docintel")
    jwt_audience: str = Field(default="docintel-api")
    jwt_min_secret_length: int = Field(default=32, ge=16, le=512)
    auth_bootstrap_admin_enabled: bool = Field(default=True)
    auth_bootstrap_admin_username: str = Field(default="admin", min_length=3, max_length=64)
    auth_bootstrap_admin_password: str = Field(default="change-me-admin-password")
    auth_allow_signup: bool = Field(default=True)
    auth_signup_min_password_length: int = Field(default=8, ge=8, le=256)
    auth_min_password_length: int = Field(default=12, ge=8, le=256)
    bcrypt_rounds: int = Field(default=12, ge=4, le=16)
    rate_limit_requests_per_minute: int = Field(default=60, ge=1)
    rate_limit_upload_per_minute: int = Field(default=20, ge=1)
    rate_limit_login_per_minute: int = Field(default=10, ge=1)
    rate_limit_signup_per_minute: int = Field(default=10, ge=1)
    rate_limit_search_per_minute: int = Field(default=30, ge=1)
    rate_limit_sse_per_minute: int = Field(default=30, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_backend: Literal["redis", "memory"] = Field(default="redis")
    task_execution_mode: Literal["celery", "inline"] = Field(default="celery")
    max_upload_files_per_request: int = Field(default=20, ge=1, le=200)
    reprocess_failed_default_limit: int = Field(default=100, ge=1, le=1000)
    health_worker_ping_timeout_seconds: float = Field(default=2.0, ge=0.1, le=30.0)
    health_llm_probe_enabled: bool = Field(default=False)
    sse_poll_interval_seconds: float = Field(default=0.5, ge=0.05, le=30.0)
    sse_max_duration_seconds: float = Field(default=300.0, ge=1.0, le=3600.0)

    # PostgreSQL 16 + pgvector
    postgres_user: str = Field(default="docintel")
    postgres_password: str = Field(default="docintel_dev_password")
    postgres_db: str = Field(default="docintel")
    postgres_host: str = Field(default="localhost")
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    database_url: str = Field(
        default="postgresql+psycopg://docintel:docintel_dev_password@localhost:5432/docintel"
    )
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    db_echo: bool = Field(default=False)
    db_list_default_limit: int = Field(default=50, ge=1, le=1000)
    db_list_max_limit: int = Field(default=500, ge=1, le=10000)

    # Schema-level search configuration (read by models AND the Alembic migration;
    # changing these on an existing database requires a new migration).
    search_fts_config: str = Field(default="english", pattern=r"^[a-z_]+$")
    pgvector_hnsw_m: int = Field(default=16, ge=2, le=100)
    pgvector_hnsw_ef_construction: int = Field(default=64, ge=4, le=1000)
    pgvector_hnsw_ef_search: int = Field(default=40, ge=1, le=1000)

    # Secret redaction (applied to raw LLM prompts/outputs before persistence)
    redaction_placeholder: str = Field(default="[REDACTED]", min_length=1)
    redaction_min_secret_length: int = Field(default=8, ge=4, le=256)

    # Redis & Celery
    redis_host: str = Field(default="localhost")
    redis_port: int = Field(default=6379, ge=1, le=65535)
    redis_db: int = Field(default=0, ge=0, le=15)
    redis_url: str = Field(default="redis://localhost:6379/0")
    redis_socket_timeout_seconds: float = Field(default=3.0, ge=0.5, le=60.0)
    redis_max_connections: int = Field(default=20, ge=1, le=500)
    celery_broker_url: str = Field(default="redis://localhost:6379/0")
    celery_result_backend: str = Field(default="redis://localhost:6379/1")
    celery_worker_concurrency: int = Field(default=2, ge=1, le=64)
    celery_worker_prefetch_multiplier: int = Field(default=1, ge=1, le=64)
    celery_worker_max_tasks_per_child: int = Field(default=50, ge=1, le=10000)
    celery_task_soft_time_limit_seconds: int = Field(default=3600, ge=10)
    celery_task_time_limit_seconds: int = Field(default=3900, ge=20)
    celery_max_retries: int = Field(default=3, ge=0, le=10)
    celery_retry_backoff_base_seconds: int = Field(default=5, ge=1)
    celery_retry_backoff_max_seconds: int = Field(default=120, ge=5)
    celery_dead_letter_queue: str = Field(default="docintel:dead_letter")
    dead_letter_max_error_chars: int = Field(default=1000, ge=100, le=10000)

    # File Uploads & Ingestion Limits
    upload_dir: Path = Field(default=Path("/data/uploads"))
    max_upload_size_mb: int = Field(default=100, ge=1, le=1024)
    max_db_file_store_mb: int = Field(default=15, ge=0, le=100)
    upload_multipart_overhead_bytes: int = Field(default=1_048_576, ge=65_536, le=67_108_864)
    upload_chunk_size_bytes: int = Field(default=1_048_576, ge=4096, le=67_108_864)
    upload_sniff_bytes: int = Field(default=65_536, ge=512, le=4_194_304)
    max_filename_length: int = Field(default=255, ge=16, le=255)
    max_pdf_pages: int = Field(default=1500, ge=1, le=10000)
    allowed_mime_types: str = Field(
        default=(
            "application/pdf,image/png,image/jpeg,image/tiff,text/csv,"
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
            "application/vnd.ms-excel"
        )
    )

    # PDF / OCR / Spreadsheet Processing
    pdf_page_batch_size: int = Field(default=20, ge=1, le=200)
    pdf_min_digital_text_chars_per_page: int = Field(default=30, ge=0)
    pdf_max_garbled_char_ratio: float = Field(default=0.15, ge=0.0, le=1.0)
    pdf_min_alnum_ratio: float = Field(default=0.45, ge=0.0, le=1.0)
    ocr_dpi: int = Field(default=300, ge=72, le=600)
    ocr_language: str = Field(default="eng", pattern=r"^[a-z_+]+$")
    ocr_oem: int = Field(default=1, ge=0, le=3)
    ocr_psm: int = Field(default=3, ge=0, le=13)
    ocr_grayscale_enabled: bool = Field(default=True)
    ocr_upscale_enabled: bool = Field(default=True)
    ocr_min_dpi_for_upscale: int = Field(default=200, ge=50, le=600)
    ocr_target_dpi: int = Field(default=300, ge=72, le=600)
    ocr_upscale_min_width_px: int = Field(default=1200, ge=100, le=10000)
    ocr_upscale_max_factor: float = Field(default=3.0, ge=1.0, le=8.0)
    ocr_deskew_enabled: bool = Field(default=True)
    ocr_deskew_min_angle_degrees: float = Field(default=0.1, ge=0.0, le=5.0)
    ocr_deskew_max_angle_degrees: float = Field(default=15.0, ge=0.0, le=45.0)
    ocr_denoise_enabled: bool = Field(default=True)
    ocr_denoise_strength: int = Field(default=10, ge=1, le=50)
    ocr_adaptive_threshold_enabled: bool = Field(default=True)
    ocr_adaptive_block_size: int = Field(default=31, ge=3, le=151)
    ocr_adaptive_c: int = Field(default=10, ge=-50, le=50)
    ocr_timeout_seconds: int = Field(default=120, ge=5, le=3600)
    ocr_min_confidence_warning: float = Field(default=0.65, ge=0.0, le=1.0)
    image_max_pixels: int = Field(default=100_000_000, ge=1_000_000, le=1_000_000_000)
    spreadsheet_max_rows_per_sheet: int = Field(default=50000, ge=1)
    spreadsheet_max_sheets: int = Field(default=50, ge=1, le=1000)
    spreadsheet_max_uncompressed_mb: int = Field(default=100, ge=1, le=2048)
    spreadsheet_max_compression_ratio: float = Field(default=100.0, ge=1.0, le=1000.0)
    spreadsheet_header_scan_rows: int = Field(default=10, ge=1, le=100)
    spreadsheet_csv_encodings: str = Field(default="utf-8-sig,utf-8,cp1252,latin-1")
    spreadsheet_csv_delimiters: str = Field(default=",;|\t")
    spreadsheet_csv_sniff_lines: int = Field(default=20, ge=1, le=500)
    csv_min_printable_ratio: float = Field(default=0.95, ge=0.5, le=1.0)

    # Chunking & Local Embeddings
    embedding_model_name: str = Field(default="sentence-transformers/all-MiniLM-L6-v2")
    embedding_dimension: int = Field(default=384, ge=64, le=4096)
    embedding_batch_size: int = Field(default=32, ge=1, le=512)
    embedding_device: str = Field(default="cpu")
    embedding_cache_dir: Path = Field(default=Path("/models"))
    embedding_async_after_extraction: bool = Field(default=True)
    embedding_preload_on_startup: bool = Field(default=False)
    embedding_query_cache_size: int = Field(default=256, ge=0, le=10000)
    chunk_size_chars: int = Field(default=1000, ge=100, le=20000)
    chunk_overlap_chars: int = Field(default=150, ge=0, le=5000)
    search_default_top_k: int = Field(default=10, ge=1, le=100)
    search_max_top_k: int = Field(default=50, ge=1, le=500)
    search_semantic_weight: float = Field(default=0.7, ge=0.0, le=1.0)
    search_keyword_weight: float = Field(default=0.3, ge=0.0, le=1.0)
    search_min_semantic_score: float = Field(default=0.32, ge=0.0, le=1.0)
    search_rrf_k: int = Field(default=60, ge=1, le=1000)
    search_candidate_multiplier: int = Field(default=4, ge=1, le=50)
    search_max_query_length: int = Field(default=500, ge=1, le=10000)
    search_snippet_max_chars: int = Field(default=240, ge=60, le=2000)
    search_highlight_start_tag: str = Field(default="<mark>")
    search_highlight_stop_tag: str = Field(default="</mark>")

    # LLM Provider
    llm_provider: Literal["gemini"] = Field(default="gemini")
    gemini_api_key: str = Field(default="replace-with-your-gemini-api-key")
    gemini_use_vertexai: bool = Field(default=False)
    gemini_model: str = Field(default="gemini-3.5-flash-lite")
    llm_timeout_seconds: int = Field(default=60, ge=5, le=600)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    llm_retry_backoff_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    llm_retry_backoff_max_seconds: float = Field(default=30.0, ge=0.1, le=600.0)
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_max_output_tokens: int = Field(default=4096, ge=128, le=65536)
    llm_max_input_chars: int = Field(default=60000, ge=1000, le=500000)
    llm_repair_max_bad_output_chars: int = Field(default=2000, ge=200, le=20000)

    # Extraction, Hallucination Guard, Multi-Invoice & Spreadsheets
    extraction_hallucination_confidence_penalty: float = Field(default=0.35, ge=0.0, le=1.0)
    extraction_ungrounded_confidence_cap: float = Field(default=0.35, ge=0.0, le=1.0)
    extraction_multi_invoice_enabled: bool = Field(default=True)
    extraction_max_invoices_per_document: int = Field(default=25, ge=1, le=200)
    extraction_max_chunks_per_invoice: int = Field(default=5, ge=1, le=50)
    extraction_chunk_overlap_pages: int = Field(default=0, ge=0, le=5)
    extraction_spreadsheet_heuristics_enabled: bool = Field(default=True)
    extraction_spreadsheet_heuristic_min_confidence: float = Field(default=0.80, ge=0.0, le=1.0)

    # Validation & Confidence Cutoffs
    extraction_confidence_cutoff: float = Field(default=0.70, ge=0.0, le=1.0)
    extraction_low_confidence_warning: float = Field(default=0.85, ge=0.0, le=1.0)
    validation_amount_tolerance: Decimal = Field(default=Decimal("0.02"), ge=Decimal("0"))
    validation_tax_rate_min: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    validation_tax_rate_max: Decimal = Field(default=Decimal("0.35"), le=Decimal("1"))
    validation_allow_future_date_days: int = Field(default=1, ge=0, le=365)
    validation_required_fields: str = Field(
        default="invoice_number,invoice_date,supplier_name,total"
    )
    validation_source_grounding_enabled: bool = Field(default=True)
    validation_allow_negative_amounts: bool = Field(default=False)
    validation_max_amount: Decimal = Field(default=Decimal("1000000000"), gt=Decimal("0"))
    validation_max_quantity: Decimal = Field(default=Decimal("1000000"), gt=Decimal("0"))
    validation_min_invoice_year: int = Field(default=1990, ge=1900, le=2100)
    validation_max_past_date_days: int = Field(default=3650, ge=30, le=36500)

    @model_validator(mode="after")
    def _validate_cross_field_bounds(self) -> Settings:
        """Ensure related threshold fields remain mutually consistent."""
        if self.celery_task_time_limit_seconds <= self.celery_task_soft_time_limit_seconds:
            raise ValueError(
                "celery_task_time_limit_seconds must be greater than "
                "celery_task_soft_time_limit_seconds"
            )
        if self.chunk_overlap_chars >= self.chunk_size_chars:
            raise ValueError("chunk_overlap_chars must be less than chunk_size_chars")
        if self.search_default_top_k > self.search_max_top_k:
            raise ValueError("search_default_top_k must not exceed search_max_top_k")
        if self.validation_tax_rate_min > self.validation_tax_rate_max:
            raise ValueError("validation_tax_rate_min must not exceed validation_tax_rate_max")
        if self.db_list_default_limit > self.db_list_max_limit:
            raise ValueError("db_list_default_limit must not exceed db_list_max_limit")
        if self.pgvector_hnsw_ef_construction < 2 * self.pgvector_hnsw_m:
            raise ValueError("pgvector_hnsw_ef_construction must be at least 2 * pgvector_hnsw_m")
        if self.ocr_adaptive_block_size % 2 == 0:
            raise ValueError("ocr_adaptive_block_size must be an odd integer >= 3")
        if self.ocr_min_dpi_for_upscale > self.ocr_target_dpi:
            raise ValueError("ocr_min_dpi_for_upscale must not exceed ocr_target_dpi")
        if self.extraction_confidence_cutoff > self.extraction_low_confidence_warning:
            raise ValueError(
                "extraction_confidence_cutoff must not exceed extraction_low_confidence_warning"
            )
        unknown_required = set(self.validation_required_fields_list) - set(_EXTRACTABLE_FIELDS)
        if unknown_required:
            raise ValueError(f"validation_required_fields has unknown fields: {unknown_required}")
        if self.app_env == "production":
            problems = self.insecure_defaults()
            if problems:
                raise ValueError(f"insecure configuration for production: {problems}")
        return self

    def insecure_defaults(self) -> list[str]:
        """Return human-readable problems with secrets still at placeholder/weak values."""
        problems: list[str] = []
        if self.jwt_secret_key.startswith("replace-with") or len(self.jwt_secret_key) < (
            self.jwt_min_secret_length
        ):
            problems.append(
                f"JWT_SECRET_KEY is a placeholder or shorter than {self.jwt_min_secret_length}"
            )
        if self.auth_bootstrap_admin_enabled and (
            self.auth_bootstrap_admin_password.startswith("change-me")
            or len(self.auth_bootstrap_admin_password) < self.auth_min_password_length
        ):
            problems.append("AUTH_BOOTSTRAP_ADMIN_PASSWORD is a placeholder or too short")
        return problems

    @property
    def gemini_configured(self) -> bool:
        """True when a non-placeholder Gemini API key is configured."""
        key = self.gemini_api_key.strip()
        return bool(key) and not key.startswith("replace-with")

    @property
    def api_key_configured(self) -> bool:
        """True when a non-placeholder static X-API-Key credential is configured."""
        key = self.api_key.strip()
        return bool(key) and not key.startswith("replace-with")

    @property
    def validation_required_fields_list(self) -> list[str]:
        """Parsed list of extraction fields that must be present."""
        return [f.strip() for f in self.validation_required_fields.split(",") if f.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        """Return parsed list of allowed CORS origin URLs."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_mime_types_list(self) -> list[str]:
        """Return parsed list of allowed upload MIME types."""
        return [mime.strip() for mime in self.allowed_mime_types.split(",") if mime.strip()]

    @property
    def max_upload_size_bytes(self) -> int:
        """Return maximum allowed upload file size in bytes."""
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def max_db_file_store_bytes(self) -> int:
        """Return maximum uploaded file size persisted in DB for ephemeral preview fallback."""
        return self.max_db_file_store_mb * 1024 * 1024

    @property
    def spreadsheet_csv_encodings_list(self) -> list[str]:
        """Return ordered candidate encodings for CSV detection."""
        return [enc.strip() for enc in self.spreadsheet_csv_encodings.split(",") if enc.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()
