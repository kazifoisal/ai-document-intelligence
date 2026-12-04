"""Integration tests for the embeddings repository (pgvector HNSW + full-text GIN)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.repositories import documents as doc_repo
from app.repositories import embeddings as emb_repo
from app.repositories.errors import EmbeddingDimensionError, InvalidArgumentError
from app.repositories.inputs import EmbeddingCreate
from tests.builders import document_input

pytestmark = pytest.mark.integration

MODEL = "test-model"


def _unit_vector(dim: int, hot: int) -> list[float]:
    """Deterministic one-hot test vector (test data only)."""
    vec = [0.0] * dim
    vec[hot] = 1.0
    return vec


def _chunks(dim: int, texts: list[str]) -> list[EmbeddingCreate]:
    return [
        EmbeddingCreate(
            chunk_index=i, chunk_text=t, embedding=_unit_vector(dim, i), embedding_model=MODEL
        )
        for i, t in enumerate(texts)
    ]


TEXTS = [
    "Invoice from ACME GmbH for industrial widgets",
    "Payment terms: net 30 days, bank transfer",
    "Shipping address: Berlin warehouse",
]


def test_upsert_count_delete(session: Session, settings: Settings) -> None:
    doc = doc_repo.create_document(session, document_input())
    dim = settings.embedding_dimension
    assert (
        emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
        == 3
    )
    # idempotent re-index
    emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
    assert emb_repo.count_embeddings(session, doc.id) == 3
    assert emb_repo.delete_embeddings(session, doc.id) == 3


def test_dimension_mismatch_rejected(session: Session, settings: Settings) -> None:
    doc = doc_repo.create_document(session, document_input())
    bad = [
        EmbeddingCreate(chunk_index=0, chunk_text="x", embedding=[1.0, 0.0], embedding_model=MODEL)
    ]
    with pytest.raises(EmbeddingDimensionError):
        emb_repo.upsert_embeddings(
            session, doc.id, bad, expected_dimension=settings.embedding_dimension
        )


def test_semantic_search_orders_by_cosine_similarity(session: Session, settings: Settings) -> None:
    doc = doc_repo.create_document(session, document_input())
    dim = settings.embedding_dimension
    emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
    query = _unit_vector(dim, 1)
    query[0] = 0.5  # closest to chunk 1, then chunk 0
    hits = emb_repo.semantic_search(
        session,
        query,
        top_k=2,
        max_top_k=settings.search_max_top_k,
        ef_search=settings.pgvector_hnsw_ef_search,
        expected_dimension=dim,
        document_id=doc.id,
    )
    assert [h.chunk_index for h in hits] == [1, 0]
    assert hits[0].score > hits[1].score
    with pytest.raises(InvalidArgumentError):
        emb_repo.semantic_search(
            session, query, top_k=0, max_top_k=5, ef_search=10, expected_dimension=dim
        )


def test_keyword_search_uses_stemming_and_safe_query_parsing(
    session: Session, settings: Settings
) -> None:
    doc = doc_repo.create_document(session, document_input())
    dim = settings.embedding_dimension
    emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
    kwargs = {
        "top_k": 5,
        "max_top_k": settings.search_max_top_k,
        "fts_config": settings.search_fts_config,
        "document_id": doc.id,
    }
    hits = emb_repo.keyword_search(session, "invoices widget", **kwargs)  # type: ignore[arg-type]
    assert [h.chunk_index for h in hits] == [0]
    # tsquery metacharacters in user input must not raise
    assert emb_repo.keyword_search(session, "acme & | ! ( :*", **kwargs) is not None  # type: ignore[arg-type]
    assert emb_repo.keyword_search(session, "   ", **kwargs) == []  # type: ignore[arg-type]


def _plan(session: Session, sql: str, params: dict[str, object]) -> str:
    session.execute(text("SET LOCAL enable_seqscan = off"))
    rows = session.execute(text(f"EXPLAIN {sql}"), params)
    return "\n".join(r[0] for r in rows)


def test_hnsw_index_is_usable_for_vector_search(session: Session, settings: Settings) -> None:
    doc = doc_repo.create_document(session, document_input())
    dim = settings.embedding_dimension
    emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
    plan = _plan(
        session,
        "SELECT id FROM embeddings ORDER BY embedding <=> CAST(:q AS vector) LIMIT 2",
        {"q": str(_unit_vector(dim, 0))},
    )
    assert "ix_embeddings_embedding_hnsw" in plan


def test_gin_index_is_usable_for_keyword_search(session: Session, settings: Settings) -> None:
    doc = doc_repo.create_document(session, document_input())
    dim = settings.embedding_dimension
    emb_repo.upsert_embeddings(session, doc.id, _chunks(dim, TEXTS), expected_dimension=dim)
    plan = _plan(
        session,
        "SELECT id FROM embeddings WHERE text_search @@ websearch_to_tsquery("
        "CAST(:cfg AS regconfig), :q)",
        {"cfg": settings.search_fts_config, "q": "invoice"},
    )
    assert "ix_embeddings_text_search" in plan
