"""Hybrid retrieval: fuse pgvector (semantic) and PostgreSQL full-text (keyword) results.

Algorithm (Weighted Reciprocal Rank Fusion):
1. Fetch ``top_k * SEARCH_CANDIDATE_MULTIPLIER`` candidates from each retriever,
   applying optional structured document and extraction filters in SQL.
2. Assign 1-based ranks ``r_s`` (semantic) and ``r_k`` (keyword) per chunk.
3. Compute ``rrf = w_s / (k + r_s) + w_k / (k + r_k)`` where ``k = SEARCH_RRF_K``
   and weights come from ``Settings`` (absent components contribute 0).
4. Sort descending by ``rrf`` score; break ties by ``(document_id, chunk_index)``.

Raw component scores, ranks, and highlighted snippets are returned alongside the RRF score.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.processing.embeddings import Embedder
from app.repositories import embeddings as emb_repo
from app.repositories.embeddings import SearchFilters, SearchHit
from app.repositories.errors import InvalidArgumentError
from app.search.snippets import highlight_snippet


class SearchMode(StrEnum):
    """Which retriever(s) to use."""

    HYBRID = "hybrid"
    SEMANTIC = "semantic"
    KEYWORD = "keyword"


@dataclass(frozen=True, slots=True)
class RankedHit:
    """A fused search result with its component scores, ranks, and snippet."""

    document_id: uuid.UUID
    chunk_index: int
    page_number: int | None
    chunk_text: str
    score: float
    semantic_score: float | None
    keyword_score: float | None
    snippet: str = ""
    semantic_rank: int | None = None
    keyword_rank: int | None = None


def fuse(
    semantic: list[SearchHit],
    keyword: list[SearchHit],
    semantic_weight: float,
    keyword_weight: float,
    top_k: int,
    *,
    rrf_k: int = 60,
    query: str = "",
    snippet_max_chars: int = 240,
    highlight_start: str = "<mark>",
    highlight_stop: str = "</mark>",
) -> list[RankedHit]:
    """Weighted Reciprocal Rank Fusion (RRF) of two ranked lists."""
    if rrf_k < 1:
        raise InvalidArgumentError("rrf_k must be >= 1")

    by_key: dict[tuple[uuid.UUID, int], SearchHit] = {}
    kw_hits: dict[tuple[uuid.UUID, int], SearchHit] = {}
    raw_sem: dict[tuple[uuid.UUID, int], float] = {}
    raw_kw: dict[tuple[uuid.UUID, int], float] = {}
    sem_rank: dict[tuple[uuid.UUID, int], int] = {}
    kw_rank: dict[tuple[uuid.UUID, int], int] = {}

    for rank, hit in enumerate(semantic, start=1):
        key = (hit.document_id, hit.chunk_index)
        by_key.setdefault(key, hit)
        raw_sem.setdefault(key, hit.score)
        sem_rank.setdefault(key, rank)

    for rank, hit in enumerate(keyword, start=1):
        key = (hit.document_id, hit.chunk_index)
        by_key.setdefault(key, hit)
        kw_hits.setdefault(key, hit)
        raw_kw.setdefault(key, hit.score)
        kw_rank.setdefault(key, rank)

    ranked: list[RankedHit] = []
    for key, hit in by_key.items():
        r_sem = sem_rank.get(key)
        r_kw = kw_rank.get(key)
        rrf_score = 0.0
        if r_sem is not None:
            rrf_score += semantic_weight / (rrf_k + r_sem)
        if r_kw is not None:
            rrf_score += keyword_weight / (rrf_k + r_kw)

        kw_hit = kw_hits.get(key)
        if kw_hit is not None and kw_hit.snippet:
            snippet = kw_hit.snippet
        else:
            snippet = highlight_snippet(
                hit.chunk_text,
                query,
                max_chars=snippet_max_chars,
                start_tag=highlight_start,
                stop_tag=highlight_stop,
            )

        ranked.append(
            RankedHit(
                document_id=hit.document_id,
                chunk_index=hit.chunk_index,
                page_number=hit.page_number,
                chunk_text=hit.chunk_text,
                score=round(rrf_score, 6),
                semantic_score=raw_sem.get(key),
                keyword_score=raw_kw.get(key),
                snippet=snippet,
                semantic_rank=r_sem,
                keyword_rank=r_kw,
            )
        )

    ranked.sort(key=lambda r: (-r.score, str(r.document_id), r.chunk_index))
    return ranked[:top_k]


def search(
    session: Session,
    query: str,
    *,
    mode: SearchMode,
    top_k: int,
    settings: Settings,
    embedder: Embedder,
    document_id: uuid.UUID | None = None,
    filters: SearchFilters | None = None,
) -> list[RankedHit]:
    """Run semantic, keyword, or weighted-RRF hybrid search."""
    query = query.strip()
    if not query:
        raise InvalidArgumentError("query must not be blank")
    if len(query) > settings.search_max_query_length:
        raise InvalidArgumentError(
            f"query longer than SEARCH_MAX_QUERY_LENGTH={settings.search_max_query_length}"
        )
    if not 1 <= top_k <= settings.search_max_top_k:
        raise InvalidArgumentError(f"top_k must be between 1 and {settings.search_max_top_k}")

    candidates = (
        top_k if mode is not SearchMode.HYBRID else top_k * settings.search_candidate_multiplier
    )
    semantic: list[SearchHit] = []
    keyword: list[SearchHit] = []
    if mode in (SearchMode.SEMANTIC, SearchMode.HYBRID):
        vector = embedder.embed([query])[0]
        semantic = emb_repo.semantic_search(
            session,
            vector,
            top_k=candidates,
            max_top_k=candidates,
            ef_search=max(settings.pgvector_hnsw_ef_search, candidates),
            expected_dimension=settings.embedding_dimension,
            document_id=document_id,
            filters=filters,
            min_score=settings.search_min_semantic_score,
        )
    if mode in (SearchMode.KEYWORD, SearchMode.HYBRID):
        keyword = emb_repo.keyword_search(
            session,
            query,
            top_k=candidates,
            max_top_k=candidates,
            fts_config=settings.search_fts_config,
            document_id=document_id,
            filters=filters,
            snippet_max_chars=settings.search_snippet_max_chars,
            highlight_start=settings.search_highlight_start_tag,
            highlight_stop=settings.search_highlight_stop_tag,
        )
    sem_weight = 1.0 if mode is SearchMode.SEMANTIC else settings.search_semantic_weight
    kw_weight = 1.0 if mode is SearchMode.KEYWORD else settings.search_keyword_weight
    if mode is SearchMode.SEMANTIC:
        kw_weight = 0.0
    elif mode is SearchMode.KEYWORD:
        sem_weight = 0.0
    return fuse(
        semantic,
        keyword,
        sem_weight,
        kw_weight,
        top_k,
        rrf_k=settings.search_rrf_k,
        query=query,
        snippet_max_chars=settings.search_snippet_max_chars,
        highlight_start=settings.search_highlight_start_tag,
        highlight_stop=settings.search_highlight_stop_tag,
    )
