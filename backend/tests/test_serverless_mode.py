"""Unit tests for serverless inline execution, in-memory rate limiting, and prefix stripping."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.middleware import StripApiPrefixMiddleware
from app.core.config import Settings
from app.security.rate_limit import InMemoryRateLimiter


def test_in_memory_rate_limiter_enforces_window() -> None:
    now = [1000.0]
    limiter = InMemoryRateLimiter(window_seconds=60, clock=lambda: now[0])

    first = limiter.hit("login", "127.0.0.1", 2)
    second = limiter.hit("login", "127.0.0.1", 2)
    third = limiter.hit("login", "127.0.0.1", 2)

    assert first.allowed is True
    assert first.remaining == 1
    assert second.allowed is True
    assert second.remaining == 0
    assert third.allowed is False
    assert third.retry_after_seconds >= 1

    now[0] += 60.0
    reset = limiter.hit("login", "127.0.0.1", 2)
    assert reset.allowed is True
    assert reset.remaining == 1


def test_strip_api_prefix_middleware_normalizes_double_api_paths() -> None:
    app = FastAPI()

    @app.get("/api/v1/health")
    def v1_health() -> dict[str, str]:
        return {"ok": "v1"}

    @app.get("/health")
    def root_health() -> dict[str, str]:
        return {"ok": "root"}

    app.add_middleware(StripApiPrefixMiddleware)
    client = TestClient(app)

    assert client.get("/api/api/v1/health").json() == {"ok": "v1"}
    assert client.get("/api/v1/health").json() == {"ok": "v1"}
    assert client.get("/api/health").json() == {"ok": "root"}
    assert client.get("/health").json() == {"ok": "root"}


def test_serverless_settings_flags() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        rate_limit_backend="memory",
        task_execution_mode="inline",
        max_db_file_store_mb=15,
        embedding_preload_on_startup=True,
        embedding_query_cache_size=64,
    )
    assert settings.rate_limit_backend == "memory"
    assert settings.task_execution_mode == "inline"
    assert settings.max_db_file_store_bytes == 15 * 1024 * 1024
    assert settings.embedding_preload_on_startup is True
    assert settings.embedding_query_cache_size == 64


def test_embedder_single_query_lru_cache() -> None:
    from app.processing.embeddings import SentenceTransformerEmbedder

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        embedding_query_cache_size=2,
    )
    embedder = SentenceTransformerEmbedder(settings)
    calls = 0

    class _FakeModel:
        def encode(self, texts: list[str], **kwargs: object) -> list[list[float]]:
            nonlocal calls
            calls += 1
            return [[float(len(t)), 0.5] for t in texts]

    embedder._model = _FakeModel()

    v1 = embedder.embed(["steel bracket"])
    v2 = embedder.embed(["steel bracket"])
    v3 = embedder.embed(["other query"])
    v4 = embedder.embed(["third query"])  # evicts "steel bracket"
    v5 = embedder.embed(["steel bracket"])

    assert v1 == v2 == v5
    assert v3 != v1
    assert v4 != v1
    assert calls == 4


def test_search_min_semantic_score_validation() -> None:
    from app.repositories.embeddings import semantic_search
    from app.repositories.errors import InvalidArgumentError

    settings = Settings(_env_file=None, search_min_semantic_score=0.35)  # type: ignore[call-arg]
    assert settings.search_min_semantic_score == 0.35

    try:
        semantic_search(
            None,  # type: ignore[arg-type]
            [0.0] * 384,
            top_k=5,
            max_top_k=10,
            ef_search=40,
            expected_dimension=384,
            min_score=1.5,
        )
    except InvalidArgumentError as exc:
        assert "min_score" in str(exc)
    else:
        raise AssertionError("expected InvalidArgumentError for min_score > 1.0")
