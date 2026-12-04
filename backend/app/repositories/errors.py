"""Typed errors raised by the repository layer."""

from __future__ import annotations

import uuid


class RepositoryError(Exception):
    """Base class for repository-layer errors."""


class NotFoundError(RepositoryError):
    """The requested row does not exist."""

    def __init__(self, entity: str, entity_id: uuid.UUID | str) -> None:
        super().__init__(f"{entity} {entity_id} not found")
        self.entity = entity
        self.entity_id = entity_id


class InvalidStatusTransitionError(RepositoryError):
    """A document status change is not allowed by the lifecycle state machine."""

    def __init__(self, current: str, requested: str) -> None:
        super().__init__(f"invalid document status transition: {current} -> {requested}")
        self.current = current
        self.requested = requested


class StageStateError(RepositoryError):
    """A processing_history row is not in a state that allows the requested change."""


class EmbeddingDimensionError(RepositoryError):
    """A vector's length does not match the configured embedding dimension."""


class InvalidArgumentError(RepositoryError):
    """An argument is outside its allowed range or inconsistent with related data."""
