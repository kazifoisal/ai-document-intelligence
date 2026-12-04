"""Integration tests for the Alembic migration itself."""

from __future__ import annotations

import re

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateTable

import app.db.models  # noqa: F401
from alembic import command
from app.db.base import Base
from tests.integration.conftest import alembic_config

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "documents",
    "document_pages",
    "extractions",
    "validation_issues",
    "processing_history",
    "embeddings",
}


def _indexes(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        )
        return {r.indexname: r.indexdef for r in rows}


def test_all_tables_exist(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES


@pytest.mark.parametrize(
    ("index_name", "fragment"),
    [
        ("ix_documents_sha256", "btree (sha256)"),
        ("ix_documents_status", "btree (status)"),
        ("ix_documents_status_created_at", "btree (status, created_at)"),
        ("ix_extractions_invoice_number", "btree (invoice_number)"),
        ("ix_extractions_supplier_name", "btree (supplier_name)"),
        ("ix_extractions_invoice_date", "btree (invoice_date)"),
        ("ix_extractions_total", "btree (total)"),
        ("ix_document_pages_text_search", "gin (text_search)"),
        ("ix_embeddings_text_search", "gin (text_search)"),
        ("ix_embeddings_embedding_hnsw", "hnsw (embedding vector_cosine_ops)"),
    ],
)
def test_required_indexes_exist(engine: Engine, index_name: str, fragment: str) -> None:
    indexes = _indexes(engine)
    assert index_name in indexes
    assert fragment in indexes[index_name]


def test_money_columns_are_numeric_not_float(engine: Engine) -> None:
    columns = {c["name"]: c for c in inspect(engine).get_columns("extractions")}
    for name in ("subtotal", "tax", "total"):
        col_type = columns[name]["type"]
        assert col_type.__class__.__name__ == "NUMERIC", f"{name} is {col_type!r}"
        assert (col_type.precision, col_type.scale) == (18, 4)


def test_models_match_migrated_schema(engine: Engine) -> None:
    """Autogenerate diff between ORM models and the migrated DB must be empty."""
    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], f"Models and migration diverge: {diff}"


def test_constraint_names_match_models(engine: Engine) -> None:
    """compare_metadata ignores CHECK constraints, so compare every constraint name explicitly.

    Guards against the naming convention being applied twice in the migration.
    """
    expected: set[str] = set()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        expected |= set(re.findall(r"CONSTRAINT (\w+)", ddl))
    with engine.connect() as conn:
        actual = set(
            conn.scalars(
                text(
                    "SELECT c.conname FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid "
                    "JOIN pg_namespace n ON n.oid = t.relnamespace "
                    "WHERE n.nspname = 'public' AND t.relname <> 'alembic_version'"
                )
            )
        )
    assert actual == expected, f"missing={expected - actual} unexpected={actual - expected}"


def test_updated_at_trigger_installed(engine: Engine) -> None:
    with engine.connect() as conn:
        name = conn.scalar(
            text(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = 'documents'::regclass AND NOT tgisinternal"
            )
        )
    assert name == "trg_documents_set_updated_at"


def test_downgrade_then_upgrade_roundtrip(engine: Engine, database_url: str) -> None:
    cfg = alembic_config(database_url)
    command.downgrade(cfg, "base")
    assert not (EXPECTED_TABLES & set(inspect(engine).get_table_names()))
    command.upgrade(cfg, "head")
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
