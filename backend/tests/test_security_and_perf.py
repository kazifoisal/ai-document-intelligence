"""Security and performance hardening tests (Part 3)."""

from __future__ import annotations

import importlib.util
import io
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import fakeredis
import httpx
import openpyxl
import pytest
from sqlalchemy import Table, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from app.api import documents as legacy_documents
from app.api import v1_documents
from app.api.deps import get_db, get_embedder
from app.core.config import Settings
from app.db.models import Document, Embedding, Extraction
from app.db.session import check_database_health, create_db_engine
from app.domain.enums import DocumentStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.ingestion.storage import safe_unlink
from app.main import create_app
from app.pipelines.file_router import XLSX
from app.pipelines.spreadsheet_pipeline import iter_spreadsheet_pages
from app.repositories import documents as doc_repo
from app.repositories import embeddings as emb_repo
from app.repositories import processing_history as hist_repo
from app.repositories.inputs import Pagination
from app.security.rate_limit import RateLimiter
from app.worker.celery_app import create_celery_app
from tests.fakes import HashEmbedder

API_KEY = "unit-test-security-api-key-987654321"
OTHER_SECRET = "super-secret-jwt-value-for-testing-only-0123456789"
_MIN_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(exist_ok=True)
    return Settings(
        _env_file=None,
        api_key=API_KEY,
        jwt_secret_key=OTHER_SECRET,
        upload_dir=upload_dir,
        gemini_api_key="test-gemini-key-for-unit-tests",
        **overrides,
    )


class _DummySession:
    def commit(self) -> None:
        return None

    def flush(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# 1. XLSX Zip-Bomb & Zip-Slip Protection
# ---------------------------------------------------------------------------


def test_xlsx_rejects_oversized_uncompressed_payload(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "bomb_size.xlsx"
    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/worksheets/sheet1.xml", "A" * (2 * 1024 * 1024))

    settings = _make_settings(
        tmp_path,
        spreadsheet_max_uncompressed_mb=1,
        spreadsheet_max_compression_ratio=1000.0,
    )
    with pytest.raises(DocumentProcessingError) as exc_info:
        list(iter_spreadsheet_pages(xlsx_path, XLSX, settings))
    assert exc_info.value.code is ErrorCode.FILE_TOO_LARGE


def test_xlsx_rejects_extreme_compression_ratio(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "bomb_ratio.xlsx"
    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        # 2 MiB of identical zeros compresses well over 200x
        zf.writestr("xl/worksheets/sheet1.xml", "0" * (2 * 1024 * 1024))

    settings = _make_settings(
        tmp_path,
        spreadsheet_max_uncompressed_mb=100,
        spreadsheet_max_compression_ratio=20.0,
    )
    with pytest.raises(DocumentProcessingError) as exc_info:
        list(iter_spreadsheet_pages(xlsx_path, XLSX, settings))
    assert exc_info.value.code is ErrorCode.FILE_TOO_LARGE


def test_xlsx_rejects_zip_slip_traversal_member(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Invoice", "Total"])
    ws.append(["INV-1", "10.00"])
    base_xlsx = tmp_path / "base.xlsx"
    wb.save(base_xlsx)

    slip_xlsx = tmp_path / "slip.xlsx"
    with (
        zipfile.ZipFile(base_xlsx, "r") as zin,
        zipfile.ZipFile(slip_xlsx, "w") as zout,
    ):
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("../../etc/passwd", "root:x:0:0")

    settings = _make_settings(tmp_path)
    with pytest.raises(DocumentProcessingError) as exc_info:
        list(iter_spreadsheet_pages(slip_xlsx, XLSX, settings))
    assert exc_info.value.code is ErrorCode.SPREADSHEET_PARSE_ERROR
    assert "unsafe archive member" in exc_info.value.message


# ---------------------------------------------------------------------------
# 2. Safe File Unlink Containment & Security Response Headers
# ---------------------------------------------------------------------------


def test_safe_unlink_blocks_escape_outside_upload_dir(tmp_path: Path) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    inside = upload_dir / "doc.pdf"
    inside.write_bytes(b"pdf")
    outside = tmp_path / "secret.txt"
    outside.write_text("keep me", encoding="utf-8")

    assert safe_unlink(outside, upload_dir) is False
    assert outside.exists()
    assert safe_unlink(upload_dir, upload_dir) is False
    assert safe_unlink(inside, upload_dir) is True
    assert not inside.exists()


@pytest.mark.anyio
async def test_security_headers_and_delete_containment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings, bootstrap=False)
    app.state.rate_limiter = RateLimiter(fakeredis.FakeRedis(), 60)
    app.dependency_overrides[get_db] = lambda: _DummySession()

    outside = tmp_path / "outside_important.pdf"
    outside.write_bytes(_MIN_PDF)
    doc_id = uuid.uuid4()
    fake_doc = SimpleNamespace(
        id=doc_id,
        original_filename="escape.pdf",
        stored_path=str(outside),
        mime_type="application/pdf",
        size_bytes=123,
        sha256="b" * 64,
        status=DocumentStatus.COMPLETED,
        page_count=1,
        error_message=None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    monkeypatch.setattr(doc_repo, "get_document_or_raise", lambda _db, _did: fake_doc)
    monkeypatch.setattr(doc_repo, "delete_document", lambda _db, _did: True)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        live = await client.get("/health/live")
        assert live.status_code == 200
        assert live.headers["x-content-type-options"] == "nosniff"
        assert live.headers["x-frame-options"] == "DENY"
        assert live.headers["referrer-policy"] == "no-referrer"
        assert live.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"

        del_resp = await client.delete(
            f"/api/v1/documents/{doc_id}",
            headers={"X-API-Key": API_KEY},
        )
        assert del_resp.status_code == 204
        assert outside.exists(), "delete endpoint must never unlink outside UPLOAD_DIR"

        del_legacy = await client.delete(
            f"/documents/{doc_id}",
            headers={"X-API-Key": API_KEY},
        )
        assert del_legacy.status_code == 204
        assert outside.exists()
    assert v1_documents.router is not None and legacy_documents.router is not None


# ---------------------------------------------------------------------------
# 3. SQL LIKE Wildcard Escaping & No-N+1 Batch Repository Helpers
# ---------------------------------------------------------------------------


def test_escape_like_and_compiled_sql_filters() -> None:
    assert doc_repo.escape_like(r"100%_test\co") == r"100\%\_test\\co"

    captured: list[Any] = []

    class _RecordingSession:
        def scalar(self, stmt: Any) -> int:
            captured.append(stmt)
            return 0

        def scalars(self, stmt: Any) -> Any:
            captured.append(stmt)
            return SimpleNamespace(all=lambda: [])

    doc_repo.list_documents_filtered(
        _RecordingSession(),  # type: ignore[arg-type]
        Pagination(limit=10, offset=0),
        supplier="100%_corp",
        invoice_number="INV_2026%",
    )
    compiled = captured[0].compile(dialect=postgresql.dialect())  # type: ignore[no-untyped-call]
    sql = str(compiled)
    assert "ESCAPE '\\'" in sql
    param_vals = " ".join(str(v) for v in compiled.params.values())
    assert r"%100\%\_corp%" in param_vals
    assert r"%INV\_2026\%%" in param_vals

    emb_compiled = emb_repo._apply_search_filters(
        select(Embedding),
        None,
        emb_repo.SearchFilters(supplier="50%_off", invoice_number="A_B%"),
    ).compile(dialect=postgresql.dialect())  # type: ignore[no-untyped-call]
    assert "ESCAPE '\\'" in str(emb_compiled)
    emb_vals = " ".join(str(v) for v in emb_compiled.params.values())
    assert r"%50\%\_off%" in emb_vals
    assert r"%A\_B\%%" in emb_vals


def test_batch_sha256_and_bulk_requeue_single_batch_queries() -> None:
    statements: list[str] = []
    d1, d2 = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    doc_rows = [
        SimpleNamespace(id=d1, status=DocumentStatus.QUEUED, error_message=None, updated_at=now),
        SimpleNamespace(id=d2, status=DocumentStatus.QUEUED, error_message=None, updated_at=now),
    ]

    class _BatchSession:
        def execute(self, stmt: Any) -> list[tuple[str, uuid.UUID]]:
            sql = str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
            statements.append(sql)
            return [("a" * 64, d1)]

        def scalars(self, stmt: Any) -> Any:
            sql = str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
            statements.append(sql)
            if "FOR UPDATE" in sql:
                return SimpleNamespace(all=lambda: [d1, d2])
            return SimpleNamespace(all=lambda: doc_rows)

        def flush(self) -> None:
            return None

    sess = _BatchSession()
    grouped = doc_repo.find_documents_by_sha256_batch(sess, ["a" * 64, "b" * 64])  # type: ignore[arg-type]
    assert grouped == {"a" * 64: [d1]}
    assert len(statements) == 1
    assert "IN (" in statements[0]

    statements.clear()
    requeued = doc_repo.bulk_requeue_failed_documents(sess, 50)  # type: ignore[arg-type]
    assert [d.id for d in requeued] == [d1, d2]
    assert any("UPDATE documents" in s for s in statements)
    assert len(statements) == 3  # 1 id select + 1 bulk UPDATE + 1 bulk fetch


# ---------------------------------------------------------------------------
# 4. Dedicated Search & SSE Rate Limiting
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_search_and_sse_rate_limits_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(
        tmp_path,
        rate_limit_requests_per_minute=100,
        rate_limit_search_per_minute=2,
        rate_limit_sse_per_minute=1,
    )
    app = create_app(settings, bootstrap=False)
    app.state.rate_limiter = RateLimiter(fakeredis.FakeRedis(), 60)
    app.dependency_overrides[get_db] = lambda: _DummySession()
    app.dependency_overrides[get_embedder] = lambda: HashEmbedder(384)

    monkeypatch.setattr("app.api.search.search", lambda *_a, **_kw: [])
    doc_id = uuid.uuid4()
    fake_doc = SimpleNamespace(
        id=doc_id,
        original_filename="inv.pdf",
        stored_path=str(tmp_path / "uploads" / "inv.pdf"),
        mime_type="application/pdf",
        size_bytes=10,
        sha256="c" * 64,
        status=DocumentStatus.COMPLETED,
        page_count=1,
        error_message=None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    monkeypatch.setattr(doc_repo, "get_document_or_raise", lambda _db, _did: fake_doc)

    class _SessCtx:
        def __enter__(self) -> _SessCtx:
            return self

        def __exit__(self, *_e: object) -> None:
            return None

    app.state.session_factory = _SessCtx
    monkeypatch.setattr(doc_repo, "get_document", lambda _s, _did: fake_doc)
    monkeypatch.setattr(hist_repo, "list_history", lambda _s, _did: [])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        headers = {"X-API-Key": API_KEY}
        assert (await client.get("/api/v1/search?q=invoice", headers=headers)).status_code == 200
        assert (await client.get("/api/v1/search?q=invoice", headers=headers)).status_code == 200
        limited_search = await client.get("/api/v1/search?q=invoice", headers=headers)
        assert limited_search.status_code == 429
        assert limited_search.json()["code"] == "rate_limited"
        assert "Retry-After" in limited_search.headers

        sse_ok = await client.get(f"/api/v1/documents/{doc_id}/events", headers=headers)
        assert sse_ok.status_code == 200
        assert sse_ok.headers.get("x-ratelimit-limit") == "1"
        sse_limited = await client.get(f"/api/v1/documents/{doc_id}/events", headers=headers)
        assert sse_limited.status_code == 429
        assert sse_limited.json()["code"] == "rate_limited"


# ---------------------------------------------------------------------------
# 5. DB Pool Config, Health Probe, Celery Worker Concurrency, Indexes & Migration
# ---------------------------------------------------------------------------


def test_db_engine_pooling_celery_worker_config_and_indexes(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path,
        db_pool_size=7,
        db_max_overflow=11,
        db_pool_timeout_seconds=12,
        db_pool_recycle_seconds=900,
        celery_worker_concurrency=4,
        celery_worker_prefetch_multiplier=2,
        celery_worker_max_tasks_per_child=25,
    )
    engine = create_db_engine(settings)
    try:
        pool_any = cast(Any, engine.pool)
        assert pool_any.size() == 7
        assert pool_any._max_overflow == 11
        assert pool_any._timeout == 12
        assert pool_any._recycle == 900
        assert pool_any._pre_ping is True
    finally:
        engine.dispose()

    class _FakeConn:
        def __init__(self, fail: bool = False) -> None:
            self._fail = fail

        def __enter__(self) -> _FakeConn:
            if self._fail:
                raise OperationalError("SELECT 1", {}, Exception("down"))
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, stmt: Any) -> Any:
            if "pg_extension" in str(stmt):
                return SimpleNamespace(first=lambda: ("vector",))
            return SimpleNamespace(first=lambda: (1,))

    healthy = check_database_health(SimpleNamespace(connect=lambda: _FakeConn(False)))  # type: ignore[arg-type]
    assert healthy.ok is True and healthy.pgvector_installed is True
    unhealthy = check_database_health(SimpleNamespace(connect=lambda: _FakeConn(True)))  # type: ignore[arg-type]
    assert unhealthy.ok is False and unhealthy.error == "OperationalError"

    celery_inst = create_celery_app(settings)
    assert celery_inst.conf.worker_concurrency == 4
    assert celery_inst.conf.worker_prefetch_multiplier == 2
    assert celery_inst.conf.worker_max_tasks_per_child == 25
    assert celery_inst.conf.task_reject_on_worker_lost is True

    doc_indexes = {idx.name for idx in cast(Table, Document.__table__).indexes}
    ext_indexes = {idx.name for idx in cast(Table, Extraction.__table__).indexes}
    assert "ix_documents_status_created_at" in doc_indexes
    assert "ix_extractions_total" in ext_indexes

    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20261204_0003_security_perf_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0003", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0003_security_perf_indexes"
    assert mod.down_revision == "0002_users_and_chunk_pages"
    assert callable(mod.upgrade) and callable(mod.downgrade)
    assert io.BytesIO is not None
