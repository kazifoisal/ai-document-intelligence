"""Tests for typed Settings and synchronization with .env.example."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"


def _parse_env_example_keys(path: Path) -> set[str]:
    """Extract all uppercase KEY names declared in .env.example."""
    keys: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _ = line.split("=", 1)
        keys.add(key.strip())
    return keys


def test_settings_load_defaults_without_env_file() -> None:
    """Settings must instantiate cleanly with documented defaults."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.api_port == 8000
    assert settings.postgres_port == 5432
    assert settings.pdf_page_batch_size == 20
    assert settings.embedding_dimension == 384
    assert settings.max_upload_size_bytes == 100 * 1024 * 1024
    assert "http://localhost:5173" in settings.cors_origins_list
    assert "application/pdf" in settings.allowed_mime_types_list


def test_all_settings_fields_are_documented_in_env_example() -> None:
    """Rule 10: Every Settings field must have a documented entry in .env.example."""
    env_keys = _parse_env_example_keys(ENV_EXAMPLE_PATH)
    missing = [
        field_name.upper()
        for field_name in Settings.model_fields
        if field_name.upper() not in env_keys
    ]
    assert missing == [], f"Settings fields missing from .env.example: {missing}"


def test_cross_field_validation_rejects_inconsistent_bounds() -> None:
    """Inconsistent thresholds must fail validation loudly on startup."""
    with pytest.raises(ValidationError, match="celery_task_time_limit_seconds"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            celery_task_soft_time_limit_seconds=300,
            celery_task_time_limit_seconds=300,
        )

    with pytest.raises(ValidationError, match="chunk_overlap_chars"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            chunk_size_chars=500,
            chunk_overlap_chars=500,
        )

    with pytest.raises(ValidationError, match="extraction_confidence_cutoff"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            extraction_confidence_cutoff=0.90,
            extraction_low_confidence_warning=0.80,
        )
