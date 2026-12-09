"""Search endpoint: semantic, keyword, or hybrid over document chunks."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.deps import (
    CurrentUser,
    DbDep,
    SettingsDep,
    enforce_rate_limit,
    error,
    get_embedder,
)
from app.api.errors import error_responses
from app.api.schemas import SearchHitResponse, SearchResponse
from app.domain.enums import DocumentStatus
from app.processing.embeddings import Embedder
from app.repositories.embeddings import SearchFilters
from app.repositories.errors import InvalidArgumentError
from app.search.hybrid import SearchMode, search

router = APIRouter(tags=["search"])


@router.get(
    "/search",
    response_model=SearchResponse,
    responses=error_responses(401, 422, 429, 503),
    summary="Search documents by keyword, semantic similarity, or hybrid score",
    description=(
        "Search document chunks using PostgreSQL FTS (`keyword`), pgvector cosine similarity "
        "(`semantic`), or weighted Reciprocal Rank Fusion (`hybrid`), with optional structured "
        "metadata/extraction filters and highlighted snippets."
    ),
)
def search_documents(
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbDep,
    settings: SettingsDep,
    embedder: Annotated[Embedder, Depends(get_embedder)],
    q: Annotated[str, Query(min_length=1, description="Natural-language or keyword query")],
    mode: SearchMode = SearchMode.HYBRID,
    top_k: Annotated[int | None, Query(ge=1)] = None,
    document_id: uuid.UUID | None = None,
    doc_status: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    supplier: str | None = None,
    invoice_number: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    min_total: Decimal | None = None,
    max_total: Decimal | None = None,
    currency: Annotated[str | None, Query(min_length=3, max_length=3)] = None,
) -> SearchResponse:
    """Search chunks; ``hybrid`` fuses vector + FTS ranks with weighted RRF."""
    enforce_rate_limit(
        request, response, "search", str(user.id), settings.rate_limit_search_per_minute
    )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_search",
            "date_from must be <= date_to",
        )
    if min_total is not None and max_total is not None and min_total > max_total:
        raise error(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid_search",
            "min_total must be <= max_total",
        )

    owner_scope = None if user.is_admin else user.id
    filters: SearchFilters | None = None
    if owner_scope is not None or any(
        v is not None
        for v in (
            doc_status,
            supplier,
            invoice_number,
            date_from,
            date_to,
            min_total,
            max_total,
            currency,
        )
    ):
        filters = SearchFilters(
            owner_id=owner_scope,
            status=doc_status,
            supplier=supplier,
            invoice_number=invoice_number,
            date_from=date_from,
            date_to=date_to,
            min_total=min_total,
            max_total=max_total,
            currency=currency,
        )

    k = top_k or settings.search_default_top_k
    try:
        hits = search(
            db,
            q,
            mode=mode,
            top_k=k,
            settings=settings,
            embedder=embedder,
            document_id=document_id,
            filters=filters,
        )
    except InvalidArgumentError as exc:
        raise error(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_search", str(exc)) from exc
    semantic_w = {SearchMode.HYBRID: settings.search_semantic_weight, SearchMode.SEMANTIC: 1.0}.get(
        mode, 0.0
    )
    keyword_w = {SearchMode.HYBRID: settings.search_keyword_weight, SearchMode.KEYWORD: 1.0}.get(
        mode, 0.0
    )
    return SearchResponse(
        query=q,
        mode=mode.value,
        top_k=k,
        semantic_weight=semantic_w,
        keyword_weight=keyword_w,
        rrf_k=settings.search_rrf_k,
        hits=[
            SearchHitResponse(
                document_id=h.document_id,
                chunk_index=h.chunk_index,
                page_number=h.page_number,
                score=h.score,
                semantic_score=h.semantic_score,
                keyword_score=h.keyword_score,
                semantic_rank=h.semantic_rank,
                keyword_rank=h.keyword_rank,
                snippet=h.snippet,
                chunk_text=h.chunk_text,
            )
            for h in hits
        ],
    )
