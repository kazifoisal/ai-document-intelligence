"""Unit tests for self-service signup, schema validation, and owner-scoping helpers."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.api.deps import AuthPrincipal
from app.api.schemas import RegisterRequest
from app.api.v1_documents import _owner_scope
from app.core.config import Settings
from app.repositories.embeddings import SearchFilters


def test_register_request_validation() -> None:
    req = RegisterRequest(
        username="jane_doe",
        email="jane@example.com",
        password="strongpassword123",
        full_name="Jane Doe",
    )
    assert req.username == "jane_doe"
    assert req.email == "jane@example.com"
    assert req.full_name == "Jane Doe"

    with pytest.raises(ValidationError):
        RegisterRequest(username="ab", email="jane@example.com", password="strongpassword123")

    with pytest.raises(ValidationError):
        RegisterRequest(username="jane_doe", email="not-an-email", password="strongpassword123")

    with pytest.raises(ValidationError):
        RegisterRequest(username="jane_doe", email="jane@example.com", password="short")


def test_owner_scope_isolates_regular_users_and_allows_admins() -> None:
    admin = AuthPrincipal(id=uuid.uuid4(), username="admin", role="admin")
    regular = AuthPrincipal(id=uuid.uuid4(), username="alice", role="user")

    assert admin.is_admin is True
    assert regular.is_admin is False
    assert _owner_scope(admin) is None
    assert _owner_scope(regular) == regular.id


def test_search_filters_join_documents_when_owner_id_set() -> None:
    uid = uuid.uuid4()
    f = SearchFilters(owner_id=uid)
    assert f.needs_document_join is True
    assert SearchFilters().needs_document_join is False


def test_signup_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.auth_allow_signup is True
    assert settings.auth_signup_min_password_length == 8
    assert settings.rate_limit_signup_per_minute == 10
