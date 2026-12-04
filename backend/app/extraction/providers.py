"""Provider-agnostic LLM interface, error taxonomy, and Gemini implementation."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from app.core.config import Settings
from app.domain.errors import ErrorCode

_NON_RETRYABLE_CLIENT_CODES = {400, 401, 403, 404}


class LLMError(Exception):
    """Base LLM failure. ``retryable`` decides whether the extraction loop tries again."""

    code: ErrorCode = ErrorCode.LLM_PROVIDER_ERROR
    retryable: bool = False

    def __init__(self, message: str, *, retryable: bool | None = None) -> None:
        super().__init__(message)
        if retryable is not None:
            self.retryable = retryable


class LLMConfigurationError(LLMError):
    """Missing/invalid API key or model — retrying cannot help."""

    code = ErrorCode.LLM_NOT_CONFIGURED
    retryable = False


class LLMTimeoutError(LLMError):
    """The request exceeded ``LLM_TIMEOUT_SECONDS``."""

    code = ErrorCode.LLM_TIMEOUT
    retryable = True


class LLMRateLimitError(LLMError):
    """HTTP 429 / quota exhausted."""

    code = ErrorCode.LLM_RATE_LIMITED
    retryable = True


class LLMInvalidResponseError(LLMError):
    """Empty, non-JSON, or schema-violating output."""

    code = ErrorCode.LLM_INVALID_JSON
    retryable = True


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Raw provider output plus usage metadata."""

    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int


class LLMProvider(Protocol):
    """Swappable structured-output LLM provider."""

    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    def generate_json(self, prompt: str, schema: type[BaseModel]) -> LLMResponse:
        """Return JSON text that should conform to ``schema``."""
        ...


class GeminiProvider:
    """Structured JSON generation with Gemini (``response_json_schema`` + ``application/json``)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: genai.Client | None = None

    @property
    def name(self) -> str:
        return "gemini"

    @property
    def model(self) -> str:
        return self._settings.gemini_model

    def _get_client(self) -> genai.Client:
        if not self._settings.gemini_configured:
            raise LLMConfigurationError("GEMINI_API_KEY is not set (still the .env placeholder)")
        if self._client is None:
            timeout_ms = self._settings.llm_timeout_seconds * 1000
            kwargs: dict[str, Any] = {
                "api_key": self._settings.gemini_api_key,
                "vertexai": self._settings.gemini_use_vertexai,
                "http_options": types.HttpOptions(timeout=timeout_ms),
            }
            self._client = genai.Client(**kwargs)
        return self._client

    def generate_json(self, prompt: str, schema: type[BaseModel]) -> LLMResponse:
        """Call Gemini and map every failure to a typed ``LLMError``."""
        client = self._get_client()
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema.model_json_schema(),
            temperature=self._settings.llm_temperature,
            max_output_tokens=self._settings.llm_max_output_tokens,
        )
        started = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=self._settings.gemini_model, contents=prompt, config=config
            )
        except genai_errors.ClientError as exc:
            if exc.code == 429:
                raise LLMRateLimitError(f"Gemini rate limited (HTTP {exc.code})") from exc
            if exc.code in _NON_RETRYABLE_CLIENT_CODES:
                raise LLMConfigurationError(
                    f"Gemini rejected the request (HTTP {exc.code}: {exc.status}); "
                    "check GEMINI_API_KEY / GEMINI_MODEL"
                ) from exc
            raise LLMError(f"Gemini client error (HTTP {exc.code})", retryable=False) from exc
        except genai_errors.ServerError as exc:
            raise LLMError(f"Gemini server error (HTTP {exc.code})", retryable=True) from exc
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise LLMTimeoutError(
                f"Gemini did not answer within {self._settings.llm_timeout_seconds}s"
            ) from exc
        except httpx.TransportError as exc:
            raise LLMError(
                f"network error calling Gemini ({type(exc).__name__})", retryable=True
            ) from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        text = response.text
        if not text:
            reason = _finish_reason(response)
            raise LLMInvalidResponseError(f"Gemini returned no text (finish_reason={reason})")
        usage = response.usage_metadata
        return LLMResponse(
            text=text,
            model=self._settings.gemini_model,
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
            latency_ms=latency_ms,
        )


def _finish_reason(response: Any) -> str:
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        return str(getattr(candidates[0], "finish_reason", "unknown"))
    return "no_candidates"


def build_provider(settings: Settings) -> LLMProvider:
    """Factory for the configured provider (``LLM_PROVIDER``)."""
    if settings.llm_provider == "gemini":
        return GeminiProvider(settings)
    raise LLMConfigurationError(f"unsupported LLM_PROVIDER={settings.llm_provider!r}")
