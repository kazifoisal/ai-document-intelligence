"""Fixtures for integration tests against a real PostgreSQL 16 + pgvector database.

Set ``TEST_DATABASE_URL`` to a *dedicated* database whose name contains "test".
The session fixture runs ``alembic downgrade base`` + ``upgrade head`` on it, so
the real migration (not ``metadata.create_all``) defines the schema under test.
Each test runs inside a transaction that is rolled back afterwards.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings, get_settings
from app.core.redaction import SecretRedactor, build_redactor

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; skipping database integration tests")
    database = make_url(url).database or ""
    if "test" not in database:
        pytest.fail(f"Refusing to run destructive tests against database {database!r}")
    return url


def alembic_config(url: str) -> Config:
    """Alembic config pointing at the test database."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def database_url() -> str:
    return _test_database_url()


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    cfg = alembic_config(database_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(database_url, pool_pre_ping=True)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    connection = engine.connect()
    transaction = connection.begin()
    db_session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db_session
    finally:
        db_session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="session")
def settings() -> Settings:
    """The same Settings the models/migration were built from (dimension, FTS config)."""
    return get_settings()


@pytest.fixture
def redactor() -> SecretRedactor:
    return build_redactor(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            gemini_api_key="gemini-key-under-test-0123456789",
        )
    )
