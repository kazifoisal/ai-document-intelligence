"""Comprehensive httpx/pytest API v1 tests (auth, errors, SSE, DLQ, OpenAPI, security)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fakeredis
import httpx
import pytest

from app.api import v1_documents
from app.api.deps import get_db
from app.api.health import LlmCheckSchema, probe_database, probe_llm, probe_redis, probe_worker
from app.api.system import probe_queue_stats
from app.core.config import Settings
from app.db.session import DatabaseHealth
from app.domain.enums import DocumentStatus, ExtractionMethod, IssueSeverity, StageStatus
from app.main import create_app
from app.repositories import documents as doc_repo
from app.repositories import extractions as ext_repo
from app.repositories import pages as page_repo
from app.repositories import processing_history as hist_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.metrics import RuleIssueSummary, StageMetricSummary, SystemMetricsSnapshot
from app.search.hybrid import RankedHit
from app.security.rate_limit import RateLimiter
from app.worker.celery_app import RedisHealth, WorkerHealth, get_queue_stats
from app.worker.tasks import process_document, record_dead_letter
from tests.fakes import HashEmbedder
from tests.files import digital_pdf

API_KEY = "unit-test-static-api-key-987654321"
OTHER_SECRET = "super-secret-jwt-value-for-testing-only-0123456789"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _FakeSession:
    def commit(self) -> None:
        return None

    def flush(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _make_doc(
    doc_id: uuid.UUID,
    *,
    filename: str = "invoice.pdf",
    stored_path: str = "/tmp/stored.pdf",
    status_val: DocumentStatus = DocumentStatus.QUEUED,
    error_message: str | None = None,
) -> SimpleNamespace:
    now = datetime(2026, 12, 4, tzinfo=UTC)
    return SimpleNamespace(
        id=doc_id,
        original_filename=filename,
        stored_path=stored_path,
        mime_type="application/pdf",
        size_bytes=1024,
        sha256="a" * 64,
        status=status_val,
        page_count=1,
        error_message=error_message,
        created_at=now,
        updated_at=now,
    )


def _make_extraction(doc_id: uuid.UUID, version: int = 1, **overrides: Any) -> SimpleNamespace:
    now = datetime(2026, 12, 4, tzinfo=UTC)
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "document_id": doc_id,
        "version": version,
        "invoice_number": "INV-2026-0042",
        "invoice_date": date(2026, 11, 15),
        "supplier_name": "ACME Industrial GmbH",
        "customer_name": "Globex Corporation",
        "subtotal": Decimal("100.00"),
        "tax": Decimal("19.00"),
        "total": Decimal("119.00"),
        "currency": "EUR",
        "line_items": [
            {
                "description": "Widget A",
                "quantity": "2",
                "unit_price": "50.00",
                "amount": "100.00",
            }
        ],
        "field_confidences": {
            f: {"confidence": 0.95, "evidence": None, "reason": None}
            for f in (
                "invoice_number",
                "invoice_date",
                "supplier_name",
                "customer_name",
                "subtotal",
                "tax",
                "total",
                "currency",
                "line_items",
            )
        },
        "raw_llm_prompt": "Prompt text",
        "raw_llm_output": "{}",
        "is_manual_correction": False,
        "corrected_by": None,
        "created_at": now,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        api_key=API_KEY,
        jwt_secret_key=OTHER_SECRET,
        gemini_api_key="AIzaFakeKeyThatMustNeverLeakInConfig12345",
        upload_dir=tmp_path / "uploads",
        max_upload_size_mb=1,
        max_upload_files_per_request=5,
        rate_limit_requests_per_minute=100,
        rate_limit_upload_per_minute=5,
        sse_poll_interval_seconds=0.05,
        sse_max_duration_seconds=2.0,
    )


@pytest.fixture
async def api_client(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, Any]]]:
    store: dict[str, Any] = {
        "docs": {},
        "history": {},
        "extractions": {},
        "issues": {},
        "pages": {},
        "enqueued": [],
        "last_filter": None,
        "fake_redis": fakeredis.FakeRedis(),
    }
    monkeypatch.setattr(
        v1_documents,
        "_enqueue",
        lambda did: store["enqueued"].append(did) or f"job-{did}",
    )

    def fake_create_doc(_db: Any, data: Any) -> SimpleNamespace:
        did = uuid.uuid4()
        doc = _make_doc(did, filename=data.original_filename, stored_path=data.stored_path)
        doc.mime_type = data.mime_type
        doc.size_bytes = data.size_bytes
        doc.sha256 = data.sha256
        store["docs"][did] = doc
        return doc

    def fake_get_doc_or_raise(_db: Any, doc_id: uuid.UUID) -> SimpleNamespace:
        if doc_id not in store["docs"]:
            from app.repositories.errors import NotFoundError

            raise NotFoundError("Document", doc_id)
        row: SimpleNamespace = store["docs"][doc_id]
        return row

    def fake_list_filtered(_db: Any, page: Any, **filters: Any) -> tuple[list[Any], int]:
        store["last_filter"] = filters
        items = list(store["docs"].values())
        return items[page.offset : page.offset + page.limit], len(items)

    def fake_update_status(
        _db: Any, doc_id: uuid.UUID, new_status: DocumentStatus, **_kw: Any
    ) -> Any:
        doc = fake_get_doc_or_raise(_db, doc_id)
        doc.status = new_status
        return doc

    def fake_store_and_validate(
        _db: Any, doc_id: uuid.UUID, extraction: Any, _ctx: Any, _s: Any, _r: Any
    ) -> tuple[DocumentStatus, dict[str, Any]]:
        versions = store["extractions"].setdefault(doc_id, [])
        next_v = len(versions) + 1
        row = _make_extraction(
            doc_id,
            version=next_v,
            invoice_number=extraction.invoice_number,
            invoice_date=extraction.invoice_date,
            supplier_name=extraction.supplier_name,
            customer_name=extraction.customer_name,
            subtotal=extraction.subtotal,
            tax=extraction.tax,
            total=extraction.total,
            currency=extraction.currency,
            is_manual_correction=extraction.is_manual_correction,
            corrected_by=extraction.corrected_by,
        )
        versions.append(row)
        store["docs"][doc_id].status = DocumentStatus.COMPLETED
        return DocumentStatus.COMPLETED, {"extraction_version": next_v}

    def fake_find_sha_batch(
        _db: Any, shas: list[str], *, owner_id: uuid.UUID | None = None
    ) -> dict[str, list[uuid.UUID]]:
        grouped: dict[str, list[uuid.UUID]] = {}
        for d in store["docs"].values():
            if d.sha256 in shas and (owner_id is None or getattr(d, "owner_id", None) == owner_id):
                grouped.setdefault(d.sha256, []).append(d.id)
        return grouped

    def fake_bulk_requeue(
        _db: Any, limit: int, *, owner_id: uuid.UUID | None = None
    ) -> list[SimpleNamespace]:
        requeued: list[SimpleNamespace] = []
        for d in store["docs"].values():
            if (
                d.status is DocumentStatus.FAILED
                and len(requeued) < limit
                and (owner_id is None or getattr(d, "owner_id", None) == owner_id)
            ):
                d.status = DocumentStatus.QUEUED
                d.error_message = None
                requeued.append(d)
        return requeued

    monkeypatch.setattr(doc_repo, "find_documents_by_sha256", lambda _db, _sha: [])
    monkeypatch.setattr(doc_repo, "find_documents_by_sha256_batch", fake_find_sha_batch)
    monkeypatch.setattr(doc_repo, "create_document", fake_create_doc)
    monkeypatch.setattr(doc_repo, "get_document", lambda _db, did: store["docs"].get(did))
    monkeypatch.setattr(doc_repo, "get_document_or_raise", fake_get_doc_or_raise)
    monkeypatch.setattr(doc_repo, "list_documents_filtered", fake_list_filtered)
    monkeypatch.setattr(doc_repo, "update_document_status", fake_update_status)
    monkeypatch.setattr(doc_repo, "bulk_requeue_failed_documents", fake_bulk_requeue)
    monkeypatch.setattr(
        doc_repo,
        "list_failed_documents",
        lambda _db, limit: [
            d for d in store["docs"].values() if d.status is DocumentStatus.FAILED
        ][:limit],
    )
    monkeypatch.setattr(
        hist_repo, "list_history", lambda _db, did: store["history"].get(did, [])
    )
    monkeypatch.setattr(
        ext_repo,
        "get_latest_extraction",
        lambda _db, did: (store["extractions"].get(did) or [None])[-1],
    )
    monkeypatch.setattr(
        issue_repo, "list_issues", lambda _db, did, **_kw: store["issues"].get(did, [])
    )
    monkeypatch.setattr(page_repo, "get_pages", lambda _db, did, _pg: store["pages"].get(did, []))
    monkeypatch.setattr(page_repo, "count_pages", lambda _db, did: len(store["pages"].get(did, [])))
    monkeypatch.setattr(page_repo, "low_confidence_ocr_pages", lambda _db, _did, _t: [])
    monkeypatch.setattr(v1_documents, "store_and_validate", fake_store_and_validate)
    monkeypatch.setattr(
        v1_documents,
        "build_prompt_input",
        lambda _sf, _did, _s: SimpleNamespace(
            text="Invoice INV-2026-0042 Total 119.00", truncated=False
        ),
    )

    from app.api import search as search_api
    from app.api import system as system_api

    monkeypatch.setattr(
        system_api,
        "collect_metrics",
        lambda _db: SystemMetricsSnapshot(
            documents_total=len(store["docs"]),
            documents_by_status={s.value: 0 for s in DocumentStatus},
            dead_letter_documents=1,
            total_pages=3,
            total_extractions=2,
            manual_corrections=1,
            stages=[StageMetricSummary("file_check", 2, 2, 0, 0, 1.5, 2.0)],
            validation_issues=[RuleIssueSummary("TOTAL_MISMATCH", 1, 0)],
        ),
    )
    monkeypatch.setattr(
        search_api,
        "search",
        lambda _db, q, *, mode, top_k, **_kw: [
            RankedHit(
                document_id=next(iter(store["docs"]), uuid.uuid4()),
                chunk_index=0,
                page_number=1,
                chunk_text=f"Matched {q} ({mode.value})",
                score=0.95,
                semantic_score=0.9 if mode.value != "keyword" else None,
                keyword_score=0.5 if mode.value != "semantic" else None,
            )
        ],
    )

    app = create_app(test_settings, bootstrap=False)
    app.state.session_factory = lambda: _FakeSession()
    app.state.rate_limiter = RateLimiter(
        store["fake_redis"], test_settings.rate_limit_window_seconds
    )
    app.state.embedder = HashEmbedder(test_settings.embedding_dimension)

    def override_db() -> Iterator[_FakeSession]:
        yield _FakeSession()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[probe_database] = lambda: DatabaseHealth(
        ok=True, latency_ms=1.1, pgvector_installed=True
    )
    app.dependency_overrides[probe_redis] = lambda: RedisHealth(ok=True, latency_ms=0.6)
    app.dependency_overrides[probe_worker] = lambda: WorkerHealth(
        ok=True, latency_ms=4.2, workers_online=1, workers=["celery@w1"]
    )
    app.dependency_overrides[probe_llm] = lambda: LlmCheckSchema(
        status="ok",
        provider="gemini",
        model="gemini-3.5-flash-lite",
        configured=True,
        probe_mode="config",
    )
    app.dependency_overrides[probe_queue_stats] = lambda: get_queue_stats(
        test_settings, redis_client=store["fake_redis"]
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, store


@pytest.mark.anyio
async def test_openapi_docs_swagger_auth_and_error_envelope(
    api_client: tuple[httpx.AsyncClient, dict[str, Any]],
) -> None:
    client, _ = api_client
    schema_resp = await client.get("/openapi.json")
    assert schema_resp.status_code == 200
    spec = schema_resp.json()
    schemes = spec["components"]["securitySchemes"]
    assert "ApiKeyAuth" in schemes and "BearerAuth" in schemes

    for path_key, path_item in spec["paths"].items():
        if path_key.startswith("/api/v1"):
            for method_name, op in path_item.items():
                if method_name in {"get", "post", "patch", "delete"}:
                    assert op.get("summary"), f"missing summary on {method_name} {path_key}"
                    assert op.get("description"), f"missing description on {method_name} {path_key}"

    docs_resp = await client.get("/docs")
    redoc_resp = await client.get("/redoc")
    assert docs_resp.status_code == 200 and redoc_resp.status_code == 200

    unauth = await client.get("/api/v1/documents", headers={"X-Request-ID": "trace-abc-123"})
    assert unauth.status_code == 401
    assert unauth.headers["x-request-id"] == "trace-abc-123"
    err = unauth.json()
    assert set(err.keys()) == {"code", "message", "details", "request_id"}
    assert err["code"] == "not_authenticated"
    assert err["request_id"] == "trace-abc-123"

    bad_key = await client.get("/api/v1/documents", headers={"X-API-Key": "wrong-key"})
    assert bad_key.status_code == 401 and bad_key.json()["code"] == "not_authenticated"


@pytest.mark.anyio
async def test_multifile_upload_filters_result_patch_search_and_reprocess(
    api_client: tuple[httpx.AsyncClient, dict[str, Any]], tmp_path: Path
) -> None:
    client, store = api_client
    headers = {"X-API-Key": API_KEY}
    pdf_bytes = digital_pdf(tmp_path / "inv.pdf").read_bytes()

    up = await client.post(
        "/api/v1/documents",
        headers=headers,
        files=[
            ("files", ("../../etc/inv_a.pdf", pdf_bytes, "application/pdf")),
            ("files", ("inv_b.pdf", pdf_bytes, "application/pdf")),
        ],
    )
    assert up.status_code == 202, up.text
    up_body = up.json()
    assert up_body["total_uploaded"] == 2
    assert len(up_body["jobs"]) == 2
    doc_id_str = up_body["jobs"][0]["document"]["id"]
    doc_id = uuid.UUID(doc_id_str)
    assert up_body["jobs"][0]["document"]["original_filename"] == "inv_a.pdf"
    stored = Path(store["docs"][doc_id].stored_path)
    assert stored.parent == tmp_path / "uploads"
    assert stored.suffix == ".pdf" and "inv_a" not in stored.name

    # Populate sample extraction, pages, issues, history for inspection endpoints
    ext_v1 = _make_extraction(doc_id, version=1)
    store["extractions"][doc_id] = [ext_v1]
    store["docs"][doc_id].status = DocumentStatus.NEEDS_REVIEW
    store["issues"][doc_id] = [
        SimpleNamespace(
            id=uuid.uuid4(),
            document_id=doc_id,
            extraction_id=ext_v1.id,
            rule_code="TOTAL_MISMATCH",
            severity=IssueSeverity.ERROR,
            field="total",
            message="mismatch",
            resolved=False,
            created_at=datetime(2026, 12, 4, tzinfo=UTC),
        )
    ]
    store["pages"][doc_id] = [
        SimpleNamespace(
            page_number=1,
            extraction_method=ExtractionMethod.DIGITAL,
            ocr_confidence=None,
            extracted_text="Invoice INV-2026-0042 Total 119.00 EUR",
        )
    ]
    store["history"][doc_id] = [
        SimpleNamespace(
            id=uuid.uuid4(),
            stage="file_check",
            status=StageStatus.SUCCEEDED,
            attempt=1,
            started_at=datetime(2026, 12, 4, tzinfo=UTC),
            finished_at=datetime(2026, 12, 4, tzinfo=UTC),
            duration_ms=2,
            error=None,
            details={},
        )
    ]

    listed = await client.get(
        "/api/v1/documents",
        headers=headers,
        params={
            "status": "needs_review",
            "supplier": "ACME",
            "date_from": "2026-01-01",
            "date_to": "2026-12-31",
            "invoice_number": "INV-2026",
            "min_total": "50.00",
            "max_total": "200.00",
        },
    )
    assert listed.status_code == 200 and listed.json()["total"] == 2
    assert store["last_filter"]["supplier"] == "ACME"
    assert store["last_filter"]["min_total"] == Decimal("50.00")

    detail = await client.get(f"/api/v1/documents/{doc_id_str}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["stages"][0]["stage"] == "file_check"
    assert detail.json()["stages"][0]["status"] == "succeeded"

    res = await client.get(f"/api/v1/documents/{doc_id_str}/result", headers=headers)
    assert res.status_code == 200
    assert res.json()["extraction"]["invoice_number"] == "INV-2026-0042"
    assert len(res.json()["pages"]) == 1 and res.json()["total_pages"] == 1

    preview = await client.get(f"/api/v1/documents/{doc_id_str}/file", headers=headers)
    assert preview.status_code == 200
    assert preview.content == pdf_bytes
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.headers["x-content-type-options"] == "nosniff"

    hist = await client.get(f"/api/v1/documents/{doc_id_str}/history", headers=headers)
    assert hist.status_code == 200 and hist.json()[0]["stage"] == "file_check"

    patched = await client.patch(
        f"/api/v1/documents/{doc_id_str}/result",
        headers=headers,
        json={"total": "119.50", "correction_note": "Verified rounded total"},
    )
    assert patched.status_code == 200
    assert patched.json()["extraction"]["version"] == 2
    assert patched.json()["corrected_by"] == "api_key"
    assert patched.json()["document_status"] == "completed"

    for mode in ("keyword", "semantic", "hybrid"):
        sr = await client.get("/api/v1/search", headers=headers, params={"q": "Acme", "mode": mode})
        assert sr.status_code == 200 and sr.json()["mode"] == mode

    rep = await client.post(f"/api/v1/documents/{doc_id_str}/reprocess", headers=headers)
    assert rep.status_code == 202 and rep.json()["job_id"].startswith("job-")

    # Failed document bulk reprocess & missing stored file preview -> 404 file_missing
    failed_doc = _make_doc(uuid.uuid4(), status_val=DocumentStatus.FAILED, error_message="boom")
    store["docs"][failed_doc.id] = failed_doc
    missing_preview = await client.get(f"/api/v1/documents/{failed_doc.id}/file", headers=headers)
    assert missing_preview.status_code == 404
    assert missing_preview.json()["code"] == "file_missing"
    bulk = await client.post("/api/v1/documents/reprocess-failed", headers=headers)
    assert bulk.status_code == 202 and bulk.json()["total_requeued"] == 1


@pytest.mark.anyio
async def test_failure_scenarios_wrong_type_oversized_empty_not_found_and_rate_limit(
    api_client: tuple[httpx.AsyncClient, dict[str, Any]], tmp_path: Path
) -> None:
    client, _ = api_client
    headers = {"X-API-Key": API_KEY}

    # Wrong magic bytes disguised as .pdf -> 415
    bad_type = await client.post(
        "/api/v1/documents",
        headers=headers,
        files=[("files", ("fake.pdf", b"MZ\x90\x00exe-bytes", "application/pdf"))],
    )
    assert bad_type.status_code == 415
    assert bad_type.json()["code"] == "unsupported_file_type"

    # Empty file -> 400
    empty = await client.post(
        "/api/v1/documents",
        headers=headers,
        files=[("files", ("empty.pdf", b"", "application/pdf"))],
    )
    assert empty.status_code == 400 and empty.json()["code"] == "empty_file"

    # Oversized body (> 1 MB + 1 MB multipart overhead) -> 413 with uniform error envelope
    huge = await client.post(
        "/api/v1/documents",
        headers=headers,
        files=[("files", ("huge.pdf", b"%PDF-" + b"0" * (3 * 1024 * 1024), "application/pdf"))],
    )
    assert huge.status_code == 413
    assert huge.json()["code"] == "file_too_large"
    assert "request_id" in huge.json() and huge.headers["x-request-id"] == huge.json()["request_id"]

    # Nonexistent ID -> 404
    missing = await client.get(f"/api/v1/documents/{uuid.uuid4()}", headers=headers)
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"

    # Invalid total range -> 422
    bad_range = await client.get(
        "/api/v1/documents",
        headers=headers,
        params={"min_total": "200.00", "max_total": "10.00"},
    )
    assert bad_range.status_code == 422 and bad_range.json()["code"] == "invalid_total_range"

    # Upload rate limit exceeded (5/min configured)
    pdf_bytes = digital_pdf(tmp_path / "r.pdf").read_bytes()
    statuses = [
        (
            await client.post(
                "/api/v1/documents",
                headers=headers,
                files=[("files", (f"r{i}.pdf", pdf_bytes, "application/pdf"))],
            )
        ).status_code
        for i in range(6)
    ]
    assert statuses[-1] == 429


@pytest.mark.anyio
async def test_health_metrics_config_queue_stats_sse_and_dead_letter(
    api_client: tuple[httpx.AsyncClient, dict[str, Any]], test_settings: Settings
) -> None:
    client, store = api_client
    headers = {"X-API-Key": API_KEY}

    h = await client.get("/api/v1/health")
    assert h.status_code == 200
    checks = h.json()["checks"]
    assert set(checks.keys()) == {"database", "redis", "worker", "llm"}
    assert all(checks[k]["status"] == "ok" for k in ("database", "redis", "worker", "llm"))

    cfg = await client.get("/api/v1/config", headers=headers)
    assert cfg.status_code == 200
    cfg_raw = json.dumps(cfg.json())
    assert API_KEY not in cfg_raw
    assert OTHER_SECRET not in cfg_raw
    assert "AIzaFakeKey" not in cfg_raw
    assert cfg.json()["gemini_model"] == "gemini-3.5-flash-lite"

    m = await client.get("/api/v1/metrics", headers=headers)
    assert m.status_code == 200 and m.json()["dead_letter_documents"] == 1

    # Simulate Celery task moving a failed job into dead-letter queue
    doc_id = uuid.uuid4()
    store["docs"][doc_id] = _make_doc(doc_id, status_val=DocumentStatus.COMPLETED)
    store["history"][doc_id] = [
        SimpleNamespace(
            id=uuid.uuid4(),
            stage="file_check",
            status=StageStatus.SUCCEEDED,
            attempt=1,
            started_at=datetime(2026, 12, 4, tzinfo=UTC),
            finished_at=datetime(2026, 12, 4, tzinfo=UTC),
            duration_ms=1,
            error=None,
            details={},
        )
    ]
    record_dead_letter(
        str(doc_id),
        task_id="celery-task-dlq-1",
        retries=3,
        exc=RuntimeError(f"failed with {API_KEY}"),
        settings=test_settings,
        redis_client=store["fake_redis"],
    )
    qstats = await client.get("/api/v1/queue/stats", headers=headers)
    assert qstats.status_code == 200 and qstats.json()["dead_letter_tasks"] == 1
    dlq_payload = json.loads(store["fake_redis"].lindex(test_settings.celery_dead_letter_queue, 0))
    assert API_KEY not in dlq_payload["error_message"]
    assert "[REDACTED]" in dlq_payload["error_message"]
    assert process_document.name == "documents.process"

    # SSE stream emits stage, progress, and complete events
    sse_resp = await client.get(f"/api/v1/documents/{doc_id}/events", headers=headers)
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "event: stage" in sse_resp.text
    assert "event: progress" in sse_resp.text
    assert "event: complete" in sse_resp.text


def test_postman_collection_is_valid_json_with_required_flow() -> None:
    path = Path(__file__).resolve().parents[2] / "docs" / "api-collection.json"
    collection = json.loads(path.read_text(encoding="utf-8"))
    var_keys = {v["key"] for v in collection["variable"]}
    assert {"base_url", "api_key", "document_id"} <= var_keys
    raw = json.dumps(collection)
    for snippet in (
        "/api/v1/documents",
        "/result",
        "/history",
        "/events",
        "/api/v1/search",
        "/reprocess",
        "/api/v1/metrics",
        "/api/v1/config",
        "/api/v1/queue/stats",
        "/api/v1/health",
    ):
        assert snippet in raw
