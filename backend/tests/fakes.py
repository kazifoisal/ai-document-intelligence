"""Test doubles for the LLM provider and embedder. Used ONLY in tests (Rule 11)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from app.llm.base import LLMError, LLMResponse


def field(
    value: str | None,
    confidence: float = 0.95,
    reason: str | None = None,
    evidence: str | None = None,
) -> dict[str, Any]:
    return {"value": value, "confidence": confidence, "evidence": evidence, "reason": reason}


def invoice_payload(**overrides: Any) -> dict[str, Any]:
    """A schema-valid LLMInvoice JSON payload matching tests.files.INVOICE_LINES."""
    payload: dict[str, Any] = {
        "invoice_number": field("INV-2026-0042"),
        "invoice_date": field("2026-11-15"),
        "supplier_name": field("ACME Industrial GmbH"),
        "customer_name": field("Globex Corporation"),
        "subtotal": field("100.00"),
        "tax": field("19.00"),
        "total": field("119.00"),
        "currency": field("EUR"),
        "line_items": [
            {"description": "Widget A", "quantity": "2", "unit_price": "50.00", "amount": "100.00"}
        ],
        "line_items_confidence": 0.9,
        "line_items_reason": None,
    }
    payload.update(overrides)
    return payload


class ScriptedProvider:
    """Returns scripted responses / raises scripted errors, in order."""

    def __init__(self, script: Sequence[str | dict[str, Any] | LLMError]) -> None:
        self._script = list(script)
        self.calls: list[str] = []

    @property
    def name(self) -> str:
        return "scripted"

    @property
    def model(self) -> str:
        return "scripted-model"

    def generate_json(self, prompt: str, schema: type[BaseModel]) -> LLMResponse:
        self.calls.append(prompt)
        item = self._script.pop(0)
        if isinstance(item, LLMError):
            raise item
        text = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            text=text, model=self.model, input_tokens=100, output_tokens=50, latency_ms=5
        )


class HashEmbedder:
    """Deterministic hashing embedder: test-only stand-in for sentence-transformers."""

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension

    @property
    def model_name(self) -> str:
        return "test-hash-embedder"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dimension
            for token in text.lower().split():
                vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dimension] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out
