"""Local sentence-transformers embeddings behind a small interface."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.errors import DocumentProcessingError, ErrorCode

logger = get_logger(__name__)


class Embedder(Protocol):
    """Anything that turns texts into fixed-size vectors."""

    @property
    def model_name(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    """Lazily loads a sentence-transformers model once per process (thread-safe).

    Vectors are L2-normalised so cosine distance in pgvector is meaningful. The
    model's native dimension is checked against ``EMBEDDING_DIMENSION`` on load,
    so a model/schema mismatch fails loudly instead of corrupting the index.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any = None
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._query_cache: OrderedDict[str, list[float]] = OrderedDict()

    @property
    def model_name(self) -> str:
        return self._settings.embedding_model_name

    def _cache_has_files(self) -> bool:
        cache_dir = Path(self._settings.embedding_cache_dir)
        return cache_dir.is_dir() and any(cache_dir.iterdir())

    def _load(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    cache_folder = str(self._settings.embedding_cache_dir)
                    model: Any
                    if self._cache_has_files():
                        try:
                            model = SentenceTransformer(
                                self._settings.embedding_model_name,
                                device=self._settings.embedding_device,
                                cache_folder=cache_folder,
                                local_files_only=True,
                            )
                        except OSError:
                            model = SentenceTransformer(
                                self._settings.embedding_model_name,
                                device=self._settings.embedding_device,
                                cache_folder=cache_folder,
                            )
                    else:
                        model = SentenceTransformer(
                            self._settings.embedding_model_name,
                            device=self._settings.embedding_device,
                            cache_folder=cache_folder,
                        )
                    dim = model.get_sentence_embedding_dimension()
                    if dim != self._settings.embedding_dimension:
                        raise DocumentProcessingError(
                            ErrorCode.EMBEDDING_FAILED,
                            f"model {self.model_name} has dimension {dim}, but "
                            f"EMBEDDING_DIMENSION={self._settings.embedding_dimension}",
                        )
                    logger.info("embedding_model_loaded", model=self.model_name, dimension=dim)
                    self._model = model
        return self._model

    def warmup(self) -> None:
        """Best-effort background model preload so first search/upload avoids cold-load latency."""
        try:
            self._load()
        except Exception as exc:  # noqa: BLE001 - never crash startup on background warmup
            logger.warning("embedding_warmup_failed", error=type(exc).__name__)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed ``texts`` in batches of ``EMBEDDING_BATCH_SIZE`` (with single-query LRU cache)."""
        if not texts:
            return []
        cache_cap = self._settings.embedding_query_cache_size
        if len(texts) == 1 and cache_cap > 0:
            key = texts[0]
            with self._cache_lock:
                cached = self._query_cache.get(key)
                if cached is not None:
                    self._query_cache.move_to_end(key)
                    return [list(cached)]

        model = self._load()
        vectors = model.encode(
            list(texts),
            batch_size=self._settings.embedding_batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        result = [[float(x) for x in row] for row in vectors]

        if len(texts) == 1 and cache_cap > 0:
            key = texts[0]
            with self._cache_lock:
                self._query_cache[key] = list(result[0])
                self._query_cache.move_to_end(key)
                while len(self._query_cache) > cache_cap:
                    self._query_cache.popitem(last=False)
        return result
