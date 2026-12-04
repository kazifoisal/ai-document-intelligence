"""Secret redaction for text that is persisted (e.g. raw LLM prompts and outputs).

Two complementary strategies are applied:

1. **Exact-match redaction** of secrets this process actually knows about
   (API keys, JWT secret, DB password from Settings). This catches secrets of
   any shape, including ones no regex would recognise.
2. **Pattern-based redaction** of well-known credential shapes (Google API keys,
   bearer tokens, JWTs, AWS access keys, ``sk-`` style keys, private-key blocks,
   credentials embedded in URLs, and ``password=...``-style key/value pairs).

Redaction is intentionally conservative toward over-redaction: losing a few
characters of audit text is preferable to persisting a credential.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.core.config import Settings

# (pattern, replacement-template). ``{p}`` is substituted with the placeholder.
_PATTERN_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # PEM private key blocks
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "{p}",
    ),
    # Credentials embedded in URLs: scheme://user:password@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^:/\s@]+:)([^@\s/]+)(@)"), r"\g<1>{p}\g<3>"),
    # Authorization: Bearer <token>
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/\-]+=*"), r"\g<1>{p}"),
    # JSON Web Tokens
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "{p}"),
    # Google API keys (AI Studio AIza* and Vertex AI Express AQ.*)
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"), "{p}"),
    (re.compile(r"\bAQ\.[0-9A-Za-z_\-]{30,}"), "{p}"),
    # OpenAI / Anthropic style secret keys
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), "{p}"),
    # AWS access key ids
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "{p}"),
    # key=value / key: value pairs whose key names a secret
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_\-]*(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|"
            r"auth[_-]?token|refresh[_-]?token|password|passwd|client[_-]?secret)"
            r"[\"']?\s*[:=]\s*[\"']?)([^\s\"',;}]+)"
        ),
        r"\g<1>{p}",
    ),
)


@dataclass(frozen=True, slots=True)
class SecretRedactor:
    """Redacts known secret values and common credential patterns from text."""

    placeholder: str
    known_secrets: tuple[str, ...] = field(default_factory=tuple)

    def redact(self, text: str | None) -> str | None:
        """Return ``text`` with secrets replaced by the placeholder (``None`` passes through)."""
        if text is None:
            return None
        redacted = text
        for secret in self.known_secrets:
            redacted = redacted.replace(secret, self.placeholder)
        for pattern, template in _PATTERN_RULES:
            redacted = pattern.sub(template.replace("{p}", self.placeholder), redacted)
        return redacted


def _password_from_url(url: str) -> str | None:
    """Extract the password component of a URL, if present."""
    try:
        return urlsplit(url).password
    except ValueError:
        return None


def _filter_secrets(candidates: Iterable[str | None], min_length: int) -> tuple[str, ...]:
    """Deduplicate, drop short/empty values, and sort longest-first for safe replacement."""
    unique = {c for c in candidates if c and len(c) >= min_length}
    return tuple(sorted(unique, key=len, reverse=True))


def build_redactor(settings: Settings) -> SecretRedactor:
    """Create a redactor that knows every secret configured in ``settings``."""
    candidates = (
        settings.api_key,
        settings.gemini_api_key,
        settings.jwt_secret_key,
        settings.auth_bootstrap_admin_password,
        settings.postgres_password,
        _password_from_url(settings.database_url),
        _password_from_url(settings.redis_url),
        _password_from_url(settings.celery_broker_url),
        _password_from_url(settings.celery_result_backend),
    )
    return SecretRedactor(
        placeholder=settings.redaction_placeholder,
        known_secrets=_filter_secrets(candidates, settings.redaction_min_secret_length),
    )
