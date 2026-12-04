"""Backward-compatible re-exports of Gemini provider from ``app.extraction.providers``."""

from __future__ import annotations

from google import genai

from app.extraction.providers import GeminiProvider, _finish_reason, build_provider

__all__ = ["GeminiProvider", "_finish_reason", "build_provider", "genai"]
