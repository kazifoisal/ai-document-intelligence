"""Local sentence-transformers embeddings behind a small interface."""

from __future__ import annotations

import threading
from collections.abc import Sequence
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

    @property
    def model_name(self) -> str:
        return self._settings.embedding_model_name

    def _load(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    model = SentenceTransformer(
                        self._settings.embedding_model_name,
                        device=self._settings.embedding_device,
                        cache_folder=str(self._settings.embedding_cache_dir),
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

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed ``texts`` in batches of ``EMBEDDING_BATCH_SIZE``."""
        if not texts:
            return []
        model = self._load()
        vectors = model.encode(
            list(texts),
            batch_size=self._settings.embedding_batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return [[float(x) for x in row] for row in vectors]
