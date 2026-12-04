"""HTTP API tests against a real database (auth, upload validation, rate limits, inspection
endpoints, manual corrections, hybrid search). Redis is replaced by fakeredis and the
Celery enqueue is captured, so no broker is needed."""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from pathlib import Path

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api import documents as documents_api
from app.core.config import Settings
from app.core.redaction import build_redactor
from app.main import create_app
from app.pipeline.runner import DocumentPipeline, PipelineDeps
from app.processing.ocr import OcrEngine
from app.security.rate_limit import RateLimiter
from tests.fakes import HashEmbedder, ScriptedProvider, invoice_payload
from tests.files import digital_pdf

pytestmark = pytest.mark.integration

ADMIN = ("admin", "test-admin-password-123")


@pytest.fixture
def api_settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        app_env="test",
        database_url=database_url,
        upload_dir=tmp_path / "uploads",
        jwt_secret_key="x" * 48,
        auth_bootstrap_admin_username=ADMIN[0],
        auth_bootstrap_admin_password=ADMIN[1],
        bcrypt_rounds=4,
        max_upload_size_mb=2,
        rate_limit_upload_per_minute=3,
        rate_limit_login_per_minute=5,
        rate_limit_requests_per_minute=1000,
    )


@pytest.fixture
def client(
    engine: Engine, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))
        conn.execute(text("TRUNCATE users CASCADE"))
    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(documents_api, "_enqueue", enqueued.append)
    app = create_app(api_settings)
    with TestClient(app) as test_client:
        app.state.rate_limiter = RateLimiter(
            fakeredis.FakeRedis(), api_settings.rate_limit_window_seconds
        )
        app.state.embedder = HashEmbedder(api_settings.embedding_dimension)
        test_client.enqueued = enqueued  # type: ignore[attr-defined]
        yield test_client
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))
        conn.execute(text("TRUNCATE users CASCADE"))


def _token(client: TestClient) -> dict[str, str]:
    resp = client.post("/auth/token", data={"username": ADMIN[0], "password": ADMIN[1]})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _upload(client: TestClient, headers: dict[str, str], name: str, data: bytes) -> object:
    return client.post(
        "/documents", headers=headers, files={"file": (name, io.BytesIO(data), "application/pdf")}
    )


class TestAuth:
    def test_login_and_me(self, client: TestClient) -> None:
        headers = _token(client)
        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200 and me.json()["username"] == "admin"

    def test_wrong_password_and_unknown_user(self, client: TestClient) -> None:
        for creds in (
            {"username": "admin", "password": "nope"},
            {"username": "ghost", "password": "x"},
        ):
            resp = client.post("/auth/token", data=creds)
            assert resp.status_code == 401
            assert resp.json()["code"] == "invalid_credentials"
            assert resp.json()["request_id"] == resp.headers["x-request-id"]

    def test_protected_endpoints_require_token(self, client: TestClient) -> None:
        assert client.get("/documents").status_code == 401
        assert (
            client.get("/documents", headers={"Authorization": "Bearer garbage"}).status_code == 401
        )
        assert client.get("/search", params={"q": "x"}).status_code == 401
        assert client.get("/health/live").status_code == 200  # health stays public

    def test_login_rate_limited(self, client: TestClient) -> None:
        codes = [
            client.post("/auth/token", data={"username": "admin", "password": "bad"}).status_code
            for _ in range(6)
        ]
        assert codes[:5] == [401] * 5 and codes[5] == 429


class TestUpload:
    def test_valid_pdf_is_queued_and_duplicates_reported(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        headers = _token(client)
        data = digital_pdf(tmp_path / "i.pdf").read_bytes()
        first = _upload(client, headers, "../../evil/Invoice.pdf", data)
        assert first.status_code == 202, first.text  # type: ignore[attr-defined]
        body = first.json()  # type: ignore[attr-defined]
        assert body["document"]["status"] == "queued"
        assert body["document"]["original_filename"] == "Invoice.pdf"
        assert body["duplicate_of"] == []
        assert client.enqueued == [uuid.UUID(body["document"]["id"])]  # type: ignore[attr-defined]
        second = _upload(client, headers, "copy.pdf", data).json()  # type: ignore[attr-defined]
        assert second["duplicate_of"] == [body["document"]["id"]]

    @pytest.mark.parametrize(
        ("payload", "status_code", "code"),
        [
            (b"", 400, "empty_file"),
            (b"MZ\x90\x00 windows executable renamed to .pdf", 415, "unsupported_file_type"),
        ],
    )
    def test_rejections(
        self, client: TestClient, payload: bytes, status_code: int, code: str
    ) -> None:
        resp = _upload(client, _token(client), "x.pdf", payload)
        assert resp.status_code == status_code  # type: ignore[attr-defined]
        assert resp.json()["code"] == code  # type: ignore[attr-defined]
        assert resp.json()["request_id"] == resp.headers["x-request-id"]  # type: ignore[attr-defined]

    def test_oversized_body_rejected_early(self, client: TestClient) -> None:
        resp = _upload(client, _token(client), "big.pdf", b"%PDF-" + b"0" * (4 * 1024 * 1024))
        assert resp.status_code == 413  # type: ignore[attr-defined]

    def test_upload_rate_limit(self, client: TestClient, tmp_path: Path) -> None:
        headers = _token(client)
        data = digital_pdf(tmp_path / "i.pdf").read_bytes()
        codes = [_upload(client, headers, f"{i}.pdf", data).status_code for i in range(4)]  # type: ignore[attr-defined]
        assert codes == [202, 202, 202, 429]


class TestProcessedDocumentEndpoints:
    def _process(
        self, client: TestClient, engine: Engine, settings: Settings, tmp_path: Path
    ) -> tuple[str, dict[str, str]]:
        headers = _token(client)
        resp = _upload(client, headers, "inv.pdf", digital_pdf(tmp_path / "i.pdf").read_bytes())
        doc_id = resp.json()["document"]["id"]  # type: ignore[attr-defined]
        deps = PipelineDeps(
            settings=settings,
            session_factory=sessionmaker(bind=engine, expire_on_commit=False),
            redactor=build_redactor(settings),
            ocr=OcrEngine(settings),
            embedder=HashEmbedder(settings.embedding_dimension),
            provider=ScriptedProvider([invoice_payload()]),
            sleep=lambda _s: None,
        )
        DocumentPipeline(deps).run(uuid.UUID(doc_id))
        return doc_id, headers

    def test_inspection_endpoints(
        self, client: TestClient, engine: Engine, api_settings: Settings, tmp_path: Path
    ) -> None:
        doc_id, headers = self._process(client, engine, api_settings, tmp_path)
        doc = client.get(f"/documents/{doc_id}", headers=headers).json()
        assert doc["status"] == "completed" and doc["page_count"] == 1
        pages = client.get(f"/documents/{doc_id}/pages", headers=headers).json()
        assert pages[0]["extraction_method"] == "digital"
        latest = client.get(f"/documents/{doc_id}/extractions/latest", headers=headers).json()
        assert latest["total"] == "119.0000" and latest["raw_llm_prompt"]
        history = client.get(f"/documents/{doc_id}/history", headers=headers).json()
        assert [h["stage"] for h in history] == [
            "file_check",
            "text_extraction",
            "embedding",
            "llm_extraction",
            "validation",
        ]
        listing = client.get("/documents", params={"status": "completed"}, headers=headers).json()
        assert [d["id"] for d in listing["items"]] == [doc_id]
        assert client.get(f"/documents/{uuid.uuid4()}", headers=headers).status_code == 404

    def test_hybrid_search(
        self, client: TestClient, engine: Engine, api_settings: Settings, tmp_path: Path
    ) -> None:
        doc_id, headers = self._process(client, engine, api_settings, tmp_path)
        for mode in ("hybrid", "semantic", "keyword"):
            resp = client.get(
                "/search", params={"q": "Globex invoice total", "mode": mode}, headers=headers
            )
            assert resp.status_code == 200, resp.text
            hits = resp.json()["hits"]
            assert hits and hits[0]["document_id"] == doc_id and hits[0]["page_number"] == 1
        hybrid = client.get("/search", params={"q": "Globex"}, headers=headers).json()
        assert hybrid["semantic_weight"] == api_settings.search_semantic_weight
        assert hybrid["hits"][0]["keyword_score"] is not None
        too_many = client.get("/search", params={"q": "x", "top_k": 10_000}, headers=headers)
        assert too_many.status_code == 422

    def test_manual_correction_creates_version_and_revalidates(
        self, client: TestClient, engine: Engine, api_settings: Settings, tmp_path: Path
    ) -> None:
        doc_id, headers = self._process(client, engine, api_settings, tmp_path)
        conf = {
            f: {"confidence": 1.0, "reason": "verified by reviewer"}
            for f in [
                "invoice_number",
                "invoice_date",
                "supplier_name",
                "customer_name",
                "subtotal",
                "tax",
                "total",
                "currency",
                "line_items",
            ]
        }
        body = {
            "invoice_number": "INV-2026-0042",
            "invoice_date": "2026-11-15",
            "supplier_name": "ACME Industrial GmbH",
            "customer_name": "Globex Corporation",
            "subtotal": "100.00",
            "tax": "19.00",
            "total": "120.00",
            "currency": "EUR",
            "line_items": [],
            "field_confidences": conf,
        }
        resp = client.post(f"/documents/{doc_id}/extractions", json=body, headers=headers)
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["extraction"]["version"] == 2 and data["extraction"]["corrected_by"] == "admin"
        assert data["document_status"] == "needs_review"
        assert "TOTAL_MISMATCH" in {i["rule_code"] for i in data["issues"]}
        float_body = {**body, "total": 120.5}
        assert (
            client.post(
                f"/documents/{doc_id}/extractions", json=float_body, headers=headers
            ).status_code
            == 422
        )

        issue_id = data["issues"][0]["id"]
        patched = client.patch(
            f"/validation-issues/{issue_id}", json={"resolved": True}, headers=headers
        )
        assert patched.status_code == 200 and patched.json()["resolved"] is True

    def test_reprocess_and_delete(
        self, client: TestClient, engine: Engine, api_settings: Settings, tmp_path: Path
    ) -> None:
        doc_id, headers = self._process(client, engine, api_settings, tmp_path)
        resp = client.post(f"/documents/{doc_id}/reprocess", headers=headers)
        assert resp.status_code == 202 and resp.json()["status"] == "queued"
        assert client.post(f"/documents/{doc_id}/reprocess", headers=headers).status_code == 409
        stored = list((api_settings.upload_dir).glob("*.pdf"))
        assert client.delete(f"/documents/{doc_id}", headers=headers).status_code == 204
        assert client.get(f"/documents/{doc_id}", headers=headers).status_code == 404
        assert all(not p.exists() for p in stored)
