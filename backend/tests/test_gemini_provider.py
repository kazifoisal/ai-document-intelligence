"""Unit tests for GeminiProvider client configuration and structured JSON schema."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.extraction.llm_extraction import LLMInvoice
from app.llm.gemini import GeminiProvider


def test_gemini_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default Settings must use standard Gemini API and gemini-3.5-flash-lite."""
    monkeypatch.delenv("GEMINI_USE_VERTEXAI", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    settings = Settings(_env_file=None)
    assert settings.gemini_use_vertexai is False
    assert settings.gemini_model == "gemini-3.5-flash-lite"


@pytest.mark.parametrize("use_vertexai", [False, True])
def test_gemini_provider_uses_response_json_schema_and_vertex_flag(
    monkeypatch: pytest.MonkeyPatch, use_vertexai: bool
) -> None:
    """Provider must pass response_json_schema (no response_schema) and explicit vertexai flag."""
    captured: dict[str, Any] = {}

    class FakeModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            captured["model"] = model
            captured["contents"] = contents
            captured["config"] = config
            return SimpleNamespace(
                text='{"ok": true}',
                usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=8),
                candidates=[],
            )

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured["client_kwargs"] = kwargs
            self.models = FakeModels()

    monkeypatch.setattr("app.extraction.providers.genai.Client", FakeClient)

    settings = Settings(
        _env_file=None,
        gemini_api_key="test-key-not-real",
        gemini_use_vertexai=use_vertexai,
        gemini_model="gemini-3.5-flash-lite",
    )
    provider = GeminiProvider(settings)
    response = provider.generate_json("extract this", LLMInvoice)

    assert captured["client_kwargs"]["api_key"] == "test-key-not-real"
    assert captured["client_kwargs"]["vertexai"] is use_vertexai
    assert captured["model"] == "gemini-3.5-flash-lite"

    cfg = captured["config"]
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_schema is None
    assert cfg.response_json_schema == LLMInvoice.model_json_schema()

    assert response.text == '{"ok": true}'
    assert response.input_tokens == 12
    assert response.output_tokens == 8
