"""Tests for keyword, semantic, and weighted-RRF hybrid search, filters, and async embeddings."""

from __future__ import annotations

import math
import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fakeredis
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.api import search as search_api
from app.api.deps import get_db
from app.core.config import Settings
from app.core.redaction import build_redactor
from app.db.models import Embedding
from app.domain.enums import DocumentStatus
from app.domain.errors import ErrorCode
from app.extraction.schemas import ExtractionFailedError
from app.main import create_app
from app.pipeline.runner import DocumentPipeline, PipelineDeps
from app.processing.embeddings import SentenceTransformerEmbedder
from app.repositories import documents as doc_repo
from app.repositories import embeddings as emb_repo
from app.repositories.embeddings import SearchFilters, SearchHit, _apply_search_filters
from app.repositories.errors import InvalidArgumentError
from app.search.hybrid import RankedHit, SearchMode, fuse, search
from app.search.snippets import (
    SENTINEL_START,
    SENTINEL_STOP,
    finalize_headline,
    highlight_snippet,
)
from app.security.rate_limit import RateLimiter
from app.worker import tasks as worker_tasks
from tests.fakes import HashEmbedder

API_KEY = "search-test-api-key-0123456789"


def _hit(
    doc_int: int,
    chunk: int,
    score: float,
    *,
    text: str = "sample chunk",
    snippet: str | None = None,
) -> SearchHit:
    return SearchHit(
        document_id=uuid.UUID(int=doc_int),
        chunk_index=chunk,
        page_number=1,
        chunk_text=text,
        score=score,
        snippet=snippet,
    )


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class TestWeightedRRF:
    def test_dual_retriever_hit_is_boosted_and_sensitive_to_rrf_k(self) -> None:
        sem = [_hit(1, 0, 0.91), _hit(2, 0, 0.75)]
        kw = [_hit(2, 0, 0.85, snippet="<mark>grid</mark> invoice"), _hit(3, 0, 0.60)]

        ranked_k60 = fuse(sem, kw, 0.7, 0.3, top_k=5, rrf_k=60, query="grid")
        assert [h.document_id.int for h in ranked_k60] == [2, 1, 3]
        assert ranked_k60[0].snippet == "<mark>grid</mark> invoice"
        assert ranked_k60[0].semantic_rank == 2
        assert ranked_k60[0].keyword_rank == 1

        ranked_k2 = fuse(sem, kw, 0.7, 0.3, top_k=5, rrf_k=2)
        assert ranked_k2[0].score > ranked_k60[0].score
        expected_doc2_k2 = round(0.7 / (2 + 2) + 0.3 / (2 + 1), 6)
        assert ranked_k2[0].score == pytest.approx(expected_doc2_k2)

    def test_tie_breaking_is_deterministic_by_document_id_and_chunk(self) -> None:
        sem = [_hit(3, 1, 0.5), _hit(1, 2, 0.5), _hit(1, 0, 0.5)]
        kw = [_hit(1, 0, 0.5), _hit(1, 2, 0.5), _hit(3, 1, 0.5)]
        ranked = fuse(sem, kw, 0.5, 0.5, top_k=10, rrf_k=60)
        keys = [(h.document_id.int, h.chunk_index) for h in ranked]
        assert len(keys) == 3
        assert keys == sorted(keys, key=lambda pair: (-ranked[keys.index(pair)].score, pair))

    def test_invalid_rrf_k_rejected(self) -> None:
        with pytest.raises(InvalidArgumentError, match="rrf_k"):
            fuse([_hit(1, 0, 0.5)], [], 1.0, 0.0, top_k=5, rrf_k=0)


class TestSnippetsAndXssSafety:
    def test_windowing_centers_around_matches_with_ellipsis_and_marks(self) -> None:
        prefix = "Header preamble metadata repeated billing terms " * 4
        middle = "Subtotal adjusted for kilowatt meter reading reconciliation"
        suffix = " Footer contractual notes and banking disclosures " * 4
        text = prefix + middle + suffix

        snippet = highlight_snippet(text, "kilowatt meter", max_chars=90)
        assert len(snippet) <= 130
        assert "<mark>kilowatt</mark>" in snippet
        assert "<mark>meter</mark>" in snippet
        assert snippet.startswith("... ")
        assert snippet.endswith(" ...")

    def test_html_injection_escaped_before_mark_tags(self) -> None:
        malicious = '<script>alert("xss")</script> kilowatt <img src=x onerror=alert(1)> fee'
        snippet = highlight_snippet(malicious, "kilowatt alert")
        assert "<script>" not in snippet
        assert "<img" not in snippet
        assert "&lt;script&gt;" in snippet
        assert "<mark>kilowatt</mark>" in snippet
        assert "<mark>alert</mark>" in snippet

        raw_headline = f"<script>bad()</script> {SENTINEL_START}meter{SENTINEL_STOP}"
        safe = finalize_headline(raw_headline)
        assert "<script>" not in safe
        assert "&lt;script&gt;bad()&lt;/script&gt;" in safe
        assert "<mark>meter</mark>" in safe


class TestRealLocalSentenceTransformerRelevance:
    @pytest.fixture(scope="class")
    def embedder(self) -> SentenceTransformerEmbedder:
        cache_dir = Path.home() / ".cache" / "huggingface"
        if not cache_dir.exists():
            pytest.skip("local HuggingFace model cache not present")
        settings = Settings(embedding_cache_dir=cache_dir, _env_file=None)
        return SentenceTransformerEmbedder(settings)

    def test_semantic_corpus_relevance_without_exact_keywords(
        self, embedder: SentenceTransformerEmbedder
    ) -> None:
        # Deliberately omit literal "electricity", "bill", "rent", "server", "hosting"
        corpus = [
            (
                1,
                "Metro Grid Power Distribution Statement — Monthly Kilowatt-Hour Metering: "
                "4,280 kWh peak grid tariff and voltage delivery charge, due Net 15.",
            ),
            (
                2,
                "Harborview Commercial Property Management LLC — Suite 400 Monthly Workspace "
                "Lease Installment & Building Maintenance Charge for October 2026.",
            ),
            (
                3,
                "Nimbus Compute Systems Inc. — Kubernetes Cluster Nodes, NVMe Block Volumes, "
                "and Managed Container Orchestration Usage Invoice.",
            ),
            (
                4,
                "Roastery Artisanal Coffee Suppliers — 20 kg Single-Origin Espresso Beans "
                "and Paper Filter Assortment for Breakroom Pantry.",
            ),
        ]
        doc_vecs = embedder.embed([text for _, text in corpus])

        def rank_for(query: str) -> list[tuple[int, float]]:
            q_vec = embedder.embed([query])[0]
            scored = [
                (doc_id, _cosine(q_vec, d_vec))
                for (doc_id, _), d_vec in zip(corpus, doc_vecs, strict=True)
            ]
            scored.sort(key=lambda item: item[1], reverse=True)
            return scored

        utility_ranked = rank_for("electricity bill")
        assert utility_ranked[0][0] == 1
        assert utility_ranked[0][1] > utility_ranked[1][1] + 0.10

        lease_ranked = rank_for("office rent")
        assert lease_ranked[0][0] == 2

        cloud_ranked = rank_for("cloud server hosting")
        assert cloud_ranked[0][0] == 3

        # End-to-end hybrid RRF check: even when keyword search finds 0 literal matches
        # for "electricity bill", semantic hits still surface the power-grid invoice #1.
        sem_hits = [
            _hit(doc_id, 0, score, text=dict(corpus)[doc_id])
            for doc_id, score in utility_ranked
        ]
        hybrid_hits = fuse(sem_hits, [], 0.7, 0.3, top_k=3, rrf_k=60, query="electricity bill")
        assert hybrid_hits[0].document_id.int == 1
        assert "Kilowatt-Hour" in hybrid_hits[0].snippet


class TestSearchOrchestrationAndSqlFilters:
    def test_search_modes_candidate_multiplier_and_filter_forwarding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: dict[str, Any] = {}
        doc1 = uuid.UUID(int=10)
        doc2 = uuid.UUID(int=20)
        filters = SearchFilters(supplier="Metro Grid", currency="eur")

        def fake_sem(
            _session: Any,
            _vec: Any,
            *,
            top_k: int,
            max_top_k: int,
            ef_search: int,
            expected_dimension: int,
            document_id: uuid.UUID | None = None,
            filters: SearchFilters | None = None,
            min_score: float = 0.0,
        ) -> list[SearchHit]:
            calls["sem"] = {
                "top_k": top_k,
                "max_top_k": max_top_k,
                "filters": filters,
                "min_score": min_score,
            }
            return [
                SearchHit(doc1, 0, 1, "Grid kWh supply statement", 0.88),
                SearchHit(doc2, 0, 1, "Coffee beans", 0.41),
            ]

        def fake_kw(
            _session: Any,
            query: str,
            *,
            top_k: int,
            max_top_k: int,
            fts_config: str,
            document_id: uuid.UUID | None = None,
            filters: SearchFilters | None = None,
            snippet_max_chars: int = 240,
            highlight_start: str = "<mark>",
            highlight_stop: str = "</mark>",
        ) -> list[SearchHit]:
            calls["kw"] = {
                "query": query,
                "top_k": top_k,
                "filters": filters,
                "snippet_max_chars": snippet_max_chars,
            }
            return [
                SearchHit(
                    doc1,
                    0,
                    1,
                    "Grid kWh supply statement",
                    0.72,
                    snippet="Grid <mark>kWh</mark> supply",
                )
            ]

        monkeypatch.setattr(emb_repo, "semantic_search", fake_sem)
        monkeypatch.setattr(emb_repo, "keyword_search", fake_kw)

        settings = Settings(_env_file=None)
        embedder = HashEmbedder(settings.embedding_dimension)

        hybrid = search(
            None,  # type: ignore[arg-type]
            "grid kWh",
            mode=SearchMode.HYBRID,
            top_k=3,
            settings=settings,
            embedder=embedder,
            filters=filters,
        )
        assert calls["sem"]["top_k"] == 3 * settings.search_candidate_multiplier
        assert calls["kw"]["top_k"] == 3 * settings.search_candidate_multiplier
        assert calls["sem"]["min_score"] == settings.search_min_semantic_score
        assert calls["sem"]["filters"] is filters
        assert calls["kw"]["filters"] is filters
        assert hybrid[0].document_id == doc1
        assert hybrid[0].snippet == "Grid <mark>kWh</mark> supply"
        assert hybrid[1].document_id == doc2
        assert hybrid[1].snippet == "Coffee beans"

        calls.clear()
        sem_only = search(
            None,  # type: ignore[arg-type]
            "grid kWh",
            mode=SearchMode.SEMANTIC,
            top_k=2,
            settings=settings,
            embedder=embedder,
        )
        assert "sem" in calls and "kw" not in calls
        assert sem_only[0].keyword_rank is None

        calls.clear()
        kw_only = search(
            None,  # type: ignore[arg-type]
            "grid kWh",
            mode=SearchMode.KEYWORD,
            top_k=2,
            settings=settings,
            embedder=embedder,
        )
        assert "kw" in calls and "sem" not in calls
        assert kw_only[0].semantic_rank is None

    def test_search_validation_rejects_bad_queries_and_top_k(self) -> None:
        settings = Settings(_env_file=None)
        embedder = HashEmbedder(settings.embedding_dimension)
        with pytest.raises(InvalidArgumentError, match="blank"):
            search(
                None,  # type: ignore[arg-type]
                "   ",
                mode=SearchMode.HYBRID,
                top_k=5,
                settings=settings,
                embedder=embedder,
            )
        with pytest.raises(InvalidArgumentError, match="SEARCH_MAX_QUERY_LENGTH"):
            search(
                None,  # type: ignore[arg-type]
                "x" * (settings.search_max_query_length + 1),
                mode=SearchMode.HYBRID,
                top_k=5,
                settings=settings,
                embedder=embedder,
            )
        with pytest.raises(InvalidArgumentError, match="top_k"):
            search(
                None,  # type: ignore[arg-type]
                "invoice",
                mode=SearchMode.HYBRID,
                top_k=settings.search_max_top_k + 1,
                settings=settings,
                embedder=embedder,
            )

    def test_search_filters_build_parameterized_joins_cleanly(self) -> None:
        blank_strings = SearchFilters(supplier="   ", invoice_number=" ")
        assert not blank_strings.needs_document_join
        assert not blank_strings.needs_extraction_join

        full_filters = SearchFilters(
            document_id=uuid.UUID(int=9),
            status=DocumentStatus.COMPLETED,
            supplier="Acme",
            invoice_number="INV-99",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            min_total=Decimal("10.00"),
            max_total=Decimal("900.00"),
            currency="eur",
        )
        assert full_filters.needs_document_join
        assert full_filters.needs_extraction_join

        stmt = _apply_search_filters(select(Embedding.document_id), None, full_filters)
        compiled = stmt.compile(dialect=postgresql.dialect())  # type: ignore[no-untyped-call]
        sql = str(compiled)
        assert "JOIN documents" in sql
        assert "JOIN (SELECT" in sql
        assert "latest_search_ext.supplier_name" in sql
        assert "latest_search_ext.invoice_number" in sql
        assert "latest_search_ext.invoice_date" in sql
        assert "latest_search_ext.total" in sql
        assert "latest_search_ext.currency" in sql
        assert "EUR" in compiled.params.values()
        assert "Acme" not in sql


class _NoopSession:
    def __enter__(self) -> _NoopSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def begin(self) -> _NoopSession:
        return self


class TestBackgroundEmbeddingDispatch:
    def _build_pipeline(self, monkeypatch: pytest.MonkeyPatch) -> DocumentPipeline:
        settings = Settings(_env_file=None)
        deps = PipelineDeps(
            settings=settings,
            session_factory=lambda: _NoopSession(),  # type: ignore[arg-type]
            redactor=build_redactor(settings),
            ocr=SimpleNamespace(),  # type: ignore[arg-type]
            embedder=HashEmbedder(settings.embedding_dimension),
            provider=SimpleNamespace(),
        )
        pipeline = DocumentPipeline(deps)
        monkeypatch.setattr(
            pipeline,
            "_claim",
            lambda _did: (Path("/tmp/fake.pdf"), "application/pdf"),
        )
        monkeypatch.setattr(pipeline, "_file_check", lambda _did, _p, _m: SimpleNamespace())
        monkeypatch.setattr(pipeline, "_extract_text", lambda _did, _p, _k: SimpleNamespace())
        monkeypatch.setattr(pipeline, "_llm_extract", lambda _did, _s: SimpleNamespace())
        monkeypatch.setattr(
            pipeline,
            "_validate_and_store",
            lambda _did, _r, _s: DocumentStatus.COMPLETED,
        )
        monkeypatch.setattr(pipeline, "_fail", lambda _did, _reason: DocumentStatus.FAILED)
        return pipeline

    def test_enqueue_embeddings_runs_after_extraction_and_skips_inline_embed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pipeline = self._build_pipeline(monkeypatch)
        order: list[str] = []

        def fake_extract(_did: uuid.UUID, _p: Any, _k: Any) -> SimpleNamespace:
            order.append("extract")
            return SimpleNamespace()

        def fake_inline_embed(_did: uuid.UUID) -> int:
            order.append("inline_embed")
            return 1

        def fake_llm(_did: uuid.UUID, _s: Any) -> SimpleNamespace:
            order.append("llm")
            return SimpleNamespace()

        def fake_validate(_did: uuid.UUID, _r: Any, _s: Any) -> DocumentStatus:
            order.append("validate")
            return DocumentStatus.COMPLETED

        monkeypatch.setattr(pipeline, "_extract_text", fake_extract)
        monkeypatch.setattr(pipeline, "_embed", fake_inline_embed)
        monkeypatch.setattr(pipeline, "_llm_extract", fake_llm)
        monkeypatch.setattr(pipeline, "_validate_and_store", fake_validate)

        doc_id = uuid.uuid4()
        enqueued: list[uuid.UUID] = []

        def fake_enqueue(did: uuid.UUID) -> None:
            order.append("enqueue_embed")
            enqueued.append(did)

        status = pipeline.run(doc_id, enqueue_embeddings=fake_enqueue)
        assert status is DocumentStatus.COMPLETED
        assert order == ["extract", "llm", "validate", "enqueue_embed"]
        assert enqueued == [doc_id]

    def test_extraction_failure_still_enqueues_embeddings_when_text_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pipeline = self._build_pipeline(monkeypatch)

        def fail_llm(_did: uuid.UUID, _s: Any) -> Any:
            raise ExtractionFailedError(ErrorCode.LLM_TIMEOUT, "upstream timeout", 3)

        monkeypatch.setattr(pipeline, "_llm_extract", fail_llm)
        doc_id = uuid.uuid4()
        enqueued: list[uuid.UUID] = []
        status = pipeline.run(doc_id, enqueue_embeddings=enqueued.append)
        assert status is DocumentStatus.FAILED
        assert enqueued == [doc_id]

    def test_embed_document_returns_zero_if_missing_or_chunk_count_if_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pipeline = self._build_pipeline(monkeypatch)
        doc_id = uuid.uuid4()

        monkeypatch.setattr(doc_repo, "get_document", lambda _s, _did: None)
        assert pipeline.embed_document(doc_id) == 0

        monkeypatch.setattr(doc_repo, "get_document", lambda _s, did: SimpleNamespace(id=did))
        monkeypatch.setattr(pipeline, "_embed", lambda _did: 4)
        assert pipeline.embed_document(doc_id) == 4

    def test_celery_generate_embeddings_task_and_dispatch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert worker_tasks.generate_embeddings.name == "documents.embed"
        assert worker_tasks.generate_embeddings.acks_late is True
        assert isinstance(worker_tasks.generate_embeddings, worker_tasks._EmbeddingTask)

        # Ensure _EmbeddingTask.on_failure only logs and does not call record_dead_letter.
        dlq_called = False

        def fail_if_called(*_a: Any, **_kw: Any) -> None:
            nonlocal dlq_called
            dlq_called = True

        monkeypatch.setattr(worker_tasks, "record_dead_letter", fail_if_called)
        worker_tasks.generate_embeddings.on_failure(
            RuntimeError("transient model err"),
            "tid-1",
            (str(uuid.uuid4()),),
            {},
            None,
        )
        assert dlq_called is False

        captured: dict[str, Any] = {}
        delayed: list[str] = []

        class _FakePipeline:
            def run(
                self,
                doc_id: uuid.UUID,
                *,
                enqueue_embeddings: Any = None,
            ) -> DocumentStatus:
                captured["doc_id"] = doc_id
                captured["enqueue"] = enqueue_embeddings
                if enqueue_embeddings is not None:
                    enqueue_embeddings(doc_id)
                return DocumentStatus.COMPLETED

        monkeypatch.setattr(worker_tasks, "_pipeline", lambda: _FakePipeline())
        monkeypatch.setattr(
            worker_tasks.generate_embeddings,
            "delay",
            lambda did: delayed.append(did),
        )
        monkeypatch.setattr(
            worker_tasks,
            "get_settings",
            lambda: Settings(embedding_async_after_extraction=True, _env_file=None),
        )

        target_id = str(uuid.uuid4())
        res = worker_tasks.process_document(target_id)
        assert res == "completed"
        assert delayed == [target_id]

        monkeypatch.setattr(
            worker_tasks,
            "get_settings",
            lambda: Settings(embedding_async_after_extraction=False, _env_file=None),
        )
        captured.clear()
        delayed.clear()
        worker_tasks.process_document(target_id)
        assert captured["enqueue"] is None
        assert delayed == []


class TestSearchApiFiltersAndValidation:
    @pytest.fixture
    def anyio_backend(self) -> str:
        return "asyncio"

    @pytest.fixture
    async def search_client(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> Any:
        settings = Settings(
            api_key=API_KEY,
            upload_dir=tmp_path / "uploads",
            rate_limit_requests_per_window=100,
            _env_file=None,
        )
        captured: dict[str, Any] = {}

        def fake_search(
            _db: Any,
            query: str,
            *,
            mode: SearchMode,
            top_k: int,
            settings: Settings,
            embedder: Any,
            document_id: uuid.UUID | None = None,
            filters: SearchFilters | None = None,
        ) -> list[RankedHit]:
            captured["query"] = query
            captured["mode"] = mode
            captured["top_k"] = top_k
            captured["document_id"] = document_id
            captured["filters"] = filters
            return [
                RankedHit(
                    document_id=uuid.UUID(int=1),
                    chunk_index=0,
                    page_number=1,
                    chunk_text="Grid Utility Statement Total 125.00 EUR",
                    score=round(0.7 / 61 + 0.3 / 62, 6),
                    semantic_score=0.89,
                    keyword_score=0.45,
                    snippet="<mark>Grid</mark> Utility Statement",
                    semantic_rank=1,
                    keyword_rank=2,
                )
            ]

        monkeypatch.setattr(search_api, "search", fake_search)

        app = create_app(settings)
        fake_redis = fakeredis.FakeRedis()
        app.state.rate_limiter = RateLimiter(fake_redis, settings.rate_limit_window_seconds)
        app.state.embedder = HashEmbedder(settings.embedding_dimension)

        def override_db() -> Iterator[_NoopSession]:
            yield _NoopSession()

        app.dependency_overrides[get_db] = override_db
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, captured
        fake_redis.close()

    @pytest.mark.anyio
    async def test_api_search_forwards_structured_filters_and_rrf_metadata(
        self, search_client: tuple[httpx.AsyncClient, dict[str, Any]]
    ) -> None:
        client, captured = search_client
        resp = await client.get(
            "/api/v1/search",
            headers={"X-API-Key": API_KEY},
            params={
                "q": "utility grid",
                "mode": "hybrid",
                "top_k": 5,
                "status": "completed",
                "supplier": "Metro Grid",
                "invoice_number": "INV-1",
                "date_from": "2026-01-01",
                "date_to": "2026-12-31",
                "min_total": "10.00",
                "max_total": "500.00",
                "currency": "EUR",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["rrf_k"] == 60
        assert body["top_k"] == 5
        hit = body["hits"][0]
        assert hit["snippet"] == "<mark>Grid</mark> Utility Statement"
        assert hit["semantic_rank"] == 1
        assert hit["keyword_rank"] == 2
        assert math.isclose(hit["score"], round(0.7 / 61 + 0.3 / 62, 6))

        flt = captured["filters"]
        assert isinstance(flt, SearchFilters)
        assert flt.status is DocumentStatus.COMPLETED
        assert flt.supplier == "Metro Grid"
        assert flt.invoice_number == "INV-1"
        assert flt.date_from == date(2026, 1, 1)
        assert flt.date_to == date(2026, 12, 31)
        assert flt.min_total == Decimal("10.00")
        assert flt.max_total == Decimal("500.00")
        assert flt.currency == "EUR"

    @pytest.mark.anyio
    async def test_api_search_rejects_invalid_ranges_with_422(
        self, search_client: tuple[httpx.AsyncClient, dict[str, Any]]
    ) -> None:
        client, _ = search_client
        headers = {"X-API-Key": API_KEY}

        bad_dates = await client.get(
            "/api/v1/search",
            headers=headers,
            params={"q": "grid", "date_from": "2026-12-31", "date_to": "2026-01-01"},
        )
        assert bad_dates.status_code == 422
        assert bad_dates.json()["code"] == "invalid_search"

        bad_totals = await client.get(
            "/api/v1/search",
            headers=headers,
            params={"q": "grid", "min_total": "500", "max_total": "10"},
        )
        assert bad_totals.status_code == 422
        assert bad_totals.json()["code"] == "invalid_search"

        bad_currency = await client.get(
            "/api/v1/search",
            headers=headers,
            params={"q": "grid", "currency": "EURO"},
        )
        assert bad_currency.status_code == 422

        bad_top_k = await client.get(
            "/api/v1/search",
            headers=headers,
            params={"q": "grid", "top_k": 0},
        )
        assert bad_top_k.status_code == 422
