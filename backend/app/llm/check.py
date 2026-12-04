"""Check the configured LLM: key validity, model availability, and one structured call.

Run inside the API container:  docker compose exec api python -m app.llm.check
Uses a tiny synthetic text; prints latency and token usage from the real response.
"""

from __future__ import annotations

import sys

from app.core.config import get_settings
from app.extraction import LLMError, LLMInvoice, PromptInput, build_prompt, build_provider

_SAMPLE = "INVOICE\nInvoice Number: CHECK-001\nFrom: Example Supplier Ltd\nTotal: 10.00 EUR"


def main() -> int:
    """Print diagnostics; exit non-zero if the LLM cannot be used."""
    settings = get_settings()
    print(f"provider={settings.llm_provider} model={settings.gemini_model}")
    if not settings.gemini_configured:
        print(
            "GEMINI_API_KEY is not set in .env -> extraction stage will fail "
            "with llm_not_configured"
        )
        return 1
    provider = build_provider(settings)
    try:
        from google import genai

        client = genai.Client(
            api_key=settings.gemini_api_key,
            vertexai=settings.gemini_use_vertexai,
        )
        try:
            names = sorted(
                m.name.removeprefix("models/")
                for m in client.models.list()
                if m.name and "generateContent" in (m.supported_actions or [])
            )
            print(f"models available to this key ({len(names)}): {', '.join(names[:40])}")
            if names and settings.gemini_model not in names:
                print(f"WARNING: GEMINI_MODEL={settings.gemini_model!r} is not in the list above")
        except Exception as list_exc:  # noqa: BLE001 - Express keys may not permit models.list
            print(
                f"models.list skipped ({type(list_exc).__name__}); "
                f"trying structured call (vertexai={settings.gemini_use_vertexai})"
            )
        response = provider.generate_json(build_prompt(PromptInput(_SAMPLE, False, 1)), LLMInvoice)
        parsed = LLMInvoice.model_validate_json(response.text)
    except LLMError as exc:
        print(f"LLM call failed: {exc.code.value}: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - diagnostics tool
        print(f"check failed: {type(exc).__name__}: {exc}")
        return 1
    print(
        f"structured call OK: latency={response.latency_ms}ms input_tokens={response.input_tokens} "
        f"output_tokens={response.output_tokens} invoice_number={parsed.invoice_number.value!r}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
