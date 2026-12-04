"""Unit tests for secret redaction applied to persisted LLM prompts/outputs."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.redaction import SecretRedactor, build_redactor

P = "[REDACTED]"


@pytest.fixture
def redactor() -> SecretRedactor:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        gemini_api_key="custom-gemini-secret-value-123",
        auth_bootstrap_admin_password="internal-admin-password-abcdef",
        jwt_secret_key="jwt-signing-secret-xyz789",
        postgres_password="pg-pass-0001",
        database_url="postgresql+psycopg://docintel:dbpass-from-url@localhost:5432/docintel",
    )
    return build_redactor(settings)


def test_none_passes_through(redactor: SecretRedactor) -> None:
    assert redactor.redact(None) is None


def test_configured_secrets_are_redacted_exactly(redactor: SecretRedactor) -> None:
    text = (
        "gemini custom-gemini-secret-value-123 / internal-admin-password-abcdef / "
        "jwt-signing-secret-xyz789 / pg-pass-0001 / dbpass-from-url"
    )
    out = redactor.redact(text)
    assert out is not None
    for secret in (
        "custom-gemini-secret-value-123",
        "internal-admin-password-abcdef",
        "jwt-signing-secret-xyz789",
        "pg-pass-0001",
        "dbpass-from-url",
    ):
        assert secret not in out
    assert out.count(P) == 5


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        (
            "key AIzaSyA1234567890abcdefghijklmnopqrstuv end",
            "AIzaSyA1234567890abcdefghijklmnopqrstuv",
        ),
        (
            "vertex key AQ.FakeTestExpressKey1234567890abcdefghij end",
            "AQ.FakeTestExpressKey1234567890abcdefghij",
        ),
        ("Authorization: Bearer abc.def-ghi_jkl", "abc.def-ghi_jkl"),
        (
            "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
            "eyJhbGciOiJIUzI1NiJ9",
        ),
        ("openai sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX", "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX"),
        ("aws AKIAIOSFODNN7EXAMPLE here", "AKIAIOSFODNN7EXAMPLE"),
        ("url redis://user:s3cr3tpw@redis:6379/0", "s3cr3tpw"),
        ('config {"api_key": "zzz-top-secret"}', "zzz-top-secret"),
        ("password=hunter2hunter2", "hunter2hunter2"),
        ("GEMINI_API_KEY=abc123abc123", "abc123abc123"),
        ("client_secret: cs-998877", "cs-998877"),
        (
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
            "MIIEow",
        ),
    ],
)
def test_credential_patterns_are_redacted(redactor: SecretRedactor, raw: str, leaked: str) -> None:
    out = redactor.redact(raw)
    assert out is not None
    assert leaked not in out
    assert P in out


def test_ordinary_invoice_text_is_untouched(redactor: SecretRedactor) -> None:
    text = "Invoice INV-2026-0042 from ACME GmbH. Total: 1,234.50 EUR. Tokens used: 512."
    assert redactor.redact(text) == text


def test_redaction_is_idempotent(redactor: SecretRedactor) -> None:
    raw = "Bearer abc.def password=hunter2hunter2 custom-gemini-secret-value-123"
    once = redactor.redact(raw)
    assert redactor.redact(once) == once


def test_short_configured_secrets_are_not_used_for_exact_matching() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        jwt_secret_key="abc",  # shorter than REDACTION_MIN_SECRET_LENGTH
        redaction_min_secret_length=8,
    )
    redactor = build_redactor(settings)
    assert "abc" not in redactor.known_secrets
    assert redactor.redact("abcdef alphabet") == "abcdef alphabet"


def test_placeholder_comes_from_settings() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        redaction_placeholder="<secret>",
    )
    assert build_redactor(settings).redact("password=hunter2hunter2") == "password=<secret>"
