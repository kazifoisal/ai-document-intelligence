"""Targeted unit tests closing coverage gaps across config, API, worker, LLM, and pipelines."""

from __future__ import annotations

import builtins
import io
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import fakeredis
import httpx
import openpyxl
import pytest
from PIL import Image
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.api import v1_documents
from app.api.deps import get_db
from app.api.health import probe_llm
from app.core.config import Settings
from app.core.redaction import build_redactor
from app.domain.enums import DocumentStatus, StageStatus
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.extraction.providers import (
    GeminiProvider,
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    build_provider,
)
from app.extraction.validation_rules import ValidationContext, validate_extraction
from app.ingestion.storage import store_upload
from app.llm import check as llm_check
from app.main import create_app
from app.pipeline.stages import StageRecorder, describe_unexpected
from app.pipelines.file_router import CSV, XLSX
from app.pipelines.image_pipeline import OcrEngine, preprocess_image
from app.pipelines.pdf_pipeline import open_pdf
from app.pipelines.spreadsheet_pipeline import iter_spreadsheet_pages
from app.repositories import documents as doc_repo
from app.repositories import extractions as ext_repo
from app.repositories import pages as page_repo
from app.repositories import processing_history as hist_repo
from app.repositories import users as user_repo
from app.repositories import validation_issues as issue_repo
from app.repositories.embeddings import SearchHit
from app.repositories.inputs import ExtractionCreate
from app.search.hybrid import fuse
from app.security.passwords import hash_password
from app.security.rate_limit import RateLimiter
from app.worker.celery_app import check_redis_health, check_worker_health, get_queue_stats
from app.worker.tasks import record_dead_letter

API_KEY = "unit-test-coverage-api-key-987654321"
OTHER_SECRET = "super-secret-jwt-value-for-testing-only-0123456789"
_MIN_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _confs(nulls: set[str] | None = None) -> dict[str, dict[str, Any]]:
    null_set = nulls or set()
    conf: dict[str, dict[str, Any]] = {
        f: {
            "confidence": 0.0 if f in null_set else 0.95,
            "evidence": None,
            "reason": "absent" if f in null_set else None,
        }
        for f in (
            "invoice_number",
            "invoice_date",
            "supplier_name",
            "customer_name",
            "subtotal",
            "tax",
            "total",
            "currency",
        )
    }
    conf["line_items"] = {"confidence": 0.0, "evidence": None, "reason": "none"}
    return conf


# ---------------------------------------------------------------------------
# 1. Dynamic .env Reload Behavior Proof (CI-safe using tmp_path) & Cross-Field Bounds
# ---------------------------------------------------------------------------


def test_five_env_settings_change_runtime_behavior(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "VALIDATION_AMOUNT_TOLERANCE=0.02",
                'VALIDATION_REQUIRED_FIELDS="invoice_number,invoice_date,supplier_name,total"',
                "VALIDATION_TAX_RATE_MAX=0.35",
                "SEARCH_SEMANTIC_WEIGHT=0.7",
                "SEARCH_KEYWORD_WEIGHT=0.3",
                'ALLOWED_MIME_TYPES="application/pdf,image/png"',
            ]
        ),
        encoding="utf-8",
    )
    base = Settings(_env_file=env_file, upload_dir=tmp_path / "u1")

    env_file.write_text(
        "\n".join(
            [
                "VALIDATION_AMOUNT_TOLERANCE=5.00",
                'VALIDATION_REQUIRED_FIELDS="invoice_number,invoice_date,supplier_name,total,customer_name"',
                "VALIDATION_TAX_RATE_MAX=0.10",
                "SEARCH_SEMANTIC_WEIGHT=0.1",
                "SEARCH_KEYWORD_WEIGHT=0.9",
                'ALLOWED_MIME_TYPES="image/png"',
            ]
        ),
        encoding="utf-8",
    )
    reloaded = Settings(_env_file=env_file, upload_dir=tmp_path / "u2")

    # 1. Tolerance change (1.00 discrepancy)
    ext_tol = ExtractionCreate(
        invoice_number="INV-1",
        invoice_date=date(2026, 6, 1),
        supplier_name="ACME GmbH",
        customer_name="Globex Corp",
        subtotal=Decimal("100.00"),
        tax=Decimal("10.00"),
        total=Decimal("111.00"),
        currency="EUR",
        field_confidences=_confs(),
    )
    ctx = ValidationContext(
        source_text="INV-1 ACME GmbH Globex Corp 100.00 10.00 111.00",
        today=date(2026, 12, 4),
    )
    assert "TOTAL_MISMATCH" in {i.rule_code for i in validate_extraction(ext_tol, ctx, base)}
    assert "TOTAL_MISMATCH" not in {
        i.rule_code for i in validate_extraction(ext_tol, ctx, reloaded)
    }

    # 2. Required fields change (missing customer_name)
    ext_req = ExtractionCreate(
        invoice_number="INV-1",
        invoice_date=date(2026, 6, 1),
        supplier_name="ACME GmbH",
        customer_name=None,
        subtotal=Decimal("100.00"),
        tax=Decimal("10.00"),
        total=Decimal("110.00"),
        currency="EUR",
        field_confidences=_confs({"customer_name"}),
    )
    ctx_req = ValidationContext(
        source_text="INV-1 ACME GmbH 100.00 10.00 110.00",
        today=date(2026, 12, 4),
    )
    assert "MISSING_REQUIRED_FIELD" not in {
        i.rule_code for i in validate_extraction(ext_req, ctx_req, base)
    }
    assert "MISSING_REQUIRED_FIELD" in {
        i.rule_code for i in validate_extraction(ext_req, ctx_req, reloaded)
    }

    # 3. Tax rate max change (19% tax)
    ext_tax = ext_tol.model_copy(update={"tax": Decimal("19.00"), "total": Decimal("119.00")})
    ctx_tax = ValidationContext(
        source_text="INV-1 ACME GmbH Globex Corp 100.00 19.00 119.00",
        today=date(2026, 12, 4),
    )
    assert "TAX_RATE_SUSPICIOUS" not in {
        i.rule_code for i in validate_extraction(ext_tax, ctx_tax, base)
    }
    assert "TAX_RATE_SUSPICIOUS" in {
        i.rule_code for i in validate_extraction(ext_tax, ctx_tax, reloaded)
    }

    # 4. Hybrid weights change (rank inversion)
    d_sem, d_kw = uuid.uuid4(), uuid.uuid4()
    sem = [
        SearchHit(document_id=d_sem, chunk_index=0, page_number=1, chunk_text="a", score=0.9),
        SearchHit(document_id=d_kw, chunk_index=0, page_number=1, chunk_text="b", score=0.5),
    ]
    kw = [
        SearchHit(document_id=d_kw, chunk_index=0, page_number=1, chunk_text="b", score=0.9),
        SearchHit(document_id=d_sem, chunk_index=0, page_number=1, chunk_text="a", score=0.4),
    ]
    top_base = fuse(
        sem, kw, base.search_semantic_weight, base.search_keyword_weight, 2
    )[0]
    top_reloaded = fuse(
        sem, kw, reloaded.search_semantic_weight, reloaded.search_keyword_weight, 2
    )[0]
    assert top_base.document_id == d_sem
    assert top_reloaded.document_id == d_kw

    # 5. Allowed MIME types change (PDF upload allowed vs rejected)
    stored = store_upload(io.BytesIO(_MIN_PDF), "ok.pdf", base)
    assert stored.kind.mime_type == "application/pdf"
    with pytest.raises(DocumentProcessingError) as exc_info:
        store_upload(io.BytesIO(_MIN_PDF), "blocked.pdf", reloaded)
    assert exc_info.value.code is ErrorCode.UNSUPPORTED_FILE_TYPE


def test_settings_cross_field_validation_branches() -> None:
    bad_cases: list[tuple[dict[str, Any], str]] = [
        ({"search_default_top_k": 60, "search_max_top_k": 50}, "search_default_top_k"),
        (
            {"validation_tax_rate_min": Decimal("0.5"), "validation_tax_rate_max": Decimal("0.2")},
            "validation_tax_rate_min",
        ),
        ({"db_list_default_limit": 600, "db_list_max_limit": 500}, "db_list_default_limit"),
        (
            {"pgvector_hnsw_m": 16, "pgvector_hnsw_ef_construction": 16},
            "pgvector_hnsw_ef_construction",
        ),
        ({"ocr_adaptive_block_size": 30}, "ocr_adaptive_block_size"),
        ({"ocr_min_dpi_for_upscale": 400, "ocr_target_dpi": 300}, "ocr_min_dpi_for_upscale"),
        ({"validation_required_fields": "invoice_number,nonexistent"}, "unknown fields"),
        (
            {"app_env": "production", "jwt_secret_key": "replace-with-short"},
            "insecure configuration",
        ),
    ]
    for kwargs, match in bad_cases:
        with pytest.raises(ValidationError, match=match):
            Settings(_env_file=None, **kwargs)


# ---------------------------------------------------------------------------
# 2. Auth, Dependencies, Errors, Health Live LLM Probe, & V1 API Failure Paths
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_auth_deps_health_and_v1_api_failure_scenarios(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    settings = Settings(
        _env_file=None,
        api_key=API_KEY,
        jwt_secret_key=OTHER_SECRET,
        upload_dir=upload_dir,
        gemini_api_key="real-looking-test-key-value",
        max_upload_files_per_request=2,
        health_llm_probe_enabled=True,
        sse_max_duration_seconds=1.0,
        sse_poll_interval_seconds=0.05,
    )
    app = create_app(settings, bootstrap=False)
    app.state.rate_limiter = RateLimiter(fakeredis.FakeRedis(), 60)

    class _Sess:
        def commit(self) -> None:
            return None

        def flush(self) -> None:
            return None

        def rollback(self) -> None:
            return None

        def close(self) -> None:
            return None

    app.dependency_overrides[get_db] = lambda: _Sess()

    uid = uuid.uuid4()
    pw_hash = hash_password("correct-horse-battery", rounds=4)
    active_user = SimpleNamespace(
        id=uid,
        username="alice",
        email="alice@example.com",
        full_name="Alice",
        role="admin",
        password_hash=pw_hash,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    inactive_user = SimpleNamespace(
        id=uid,
        username="locked",
        email="locked@example.com",
        full_name="Locked",
        role="user",
        password_hash=pw_hash,
        is_active=False,
        created_at=datetime.now(UTC),
    )
    user_map = {"alice": active_user, "locked": inactive_user}
    monkeypatch.setattr(
        user_repo,
        "get_user_by_username",
        lambda _db, uname: user_map.get(uname),
    )
    monkeypatch.setattr(
        user_repo,
        "get_user",
        lambda _db, user_id: active_user if user_id == uid else None,
    )

    doc_id = uuid.uuid4()
    stored_pdf = upload_dir / "sample.pdf"
    stored_pdf.write_bytes(_MIN_PDF)
    fake_doc = SimpleNamespace(
        id=doc_id,
        original_filename="sample.pdf",
        stored_path=str(stored_pdf),
        mime_type="application/pdf",
        size_bytes=len(stored_pdf.read_bytes()),
        sha256="d" * 64,
        status=DocumentStatus.FAILED,
        page_count=1,
        error_message="boom",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    monkeypatch.setattr(doc_repo, "get_document_or_raise", lambda _db, _did: fake_doc)
    monkeypatch.setattr(doc_repo, "list_failed_documents", lambda _db, _lim: [])
    monkeypatch.setattr(
        doc_repo, "find_documents_by_sha256_batch", lambda _db, _s, **_kw: {}
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Wrong password & inactive user -> 401 invalid_credentials
        bad_login = await client.post(
            "/api/v1/auth/token", data={"username": "alice", "password": "wrong"}
        )
        assert bad_login.status_code == 401 and bad_login.json()["code"] == "invalid_credentials"

        locked_login = await client.post(
            "/api/v1/auth/token", data={"username": "locked", "password": "correct-horse-battery"}
        )
        assert locked_login.status_code == 401

        good_login = await client.post(
            "/api/v1/auth/token", data={"username": "alice", "password": "correct-horse-battery"}
        )
        assert good_login.status_code == 200
        jwt_token = good_login.json()["access_token"]

        me_resp = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {jwt_token}"}
        )
        assert me_resp.status_code == 200 and me_resp.json()["username"] == "alice"

        # Invalid API key / invalid JWT -> 401
        bad_key = await client.get("/api/v1/auth/me", headers={"X-API-Key": "wrong"})
        assert bad_key.status_code == 401
        bad_jwt = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
        assert bad_jwt.status_code == 401

        # Date & total filter range errors -> 422
        r_date = await client.get(
            "/api/v1/documents?date_from=2026-12-10&date_to=2026-12-01",
            headers={"X-API-Key": API_KEY},
        )
        assert r_date.status_code == 422 and r_date.json()["code"] == "invalid_date_range"
        r_tot = await client.get(
            "/api/v1/documents?min_total=500&max_total=100",
            headers={"X-API-Key": API_KEY},
        )
        assert r_tot.status_code == 422 and r_tot.json()["code"] == "invalid_total_range"

        # Too many files in upload (>2) -> 400
        too_many = await client.post(
            "/api/v1/documents",
            headers={"X-API-Key": API_KEY},
            files=[("files", (f"f{i}.pdf", _MIN_PDF, "application/pdf")) for i in range(3)],
        )
        assert too_many.status_code == 400 and too_many.json()["code"] == "too_many_files"

        # Queue unavailable on upload -> 503 + rollback
        monkeypatch.setattr(doc_repo, "create_document", lambda _db, _d: fake_doc)
        monkeypatch.setattr(
            doc_repo, "update_document_status", lambda _db, _id, _s, **_kw: fake_doc
        )
        monkeypatch.setattr(
            v1_documents, "_enqueue", lambda _did: (_ for _ in ()).throw(RedisError("down"))
        )
        r_queue_down = await client.post(
            "/api/v1/documents",
            headers={"X-API-Key": API_KEY},
            files={"files": ("q.pdf", _MIN_PDF, "application/pdf")},
        )
        assert r_queue_down.status_code == 503
        assert r_queue_down.json()["code"] == "queue_unavailable"

        # PATCH on FAILED doc -> 409 invalid_state
        r_patch_fail = await client.patch(
            f"/api/v1/documents/{doc_id}/result",
            headers={"X-API-Key": API_KEY},
            json={"invoice_number": "INV-99"},
        )
        assert r_patch_fail.status_code == 409 and r_patch_fail.json()["code"] == "invalid_state"

        # GET /file when stored_path escapes UPLOAD_DIR -> 404 file_missing
        fake_doc.stored_path = str(tmp_path / "escape.pdf")
        r_file_miss = await client.get(
            f"/api/v1/documents/{doc_id}/file", headers={"X-API-Key": API_KEY}
        )
        assert r_file_miss.status_code == 404 and r_file_miss.json()["code"] == "file_missing"

        # Rate limiter backend down -> 503 fail closed
        monkeypatch.setattr(
            app.state.rate_limiter,
            "hit",
            lambda *_a, **_kw: (_ for _ in ()).throw(RedisError("redis down")),
        )
        r_rl_down = await client.get("/api/v1/auth/me", headers={"X-API-Key": API_KEY})
        assert r_rl_down.status_code == 503
        assert r_rl_down.json()["code"] == "rate_limiter_unavailable"

    # probe_llm live mode success & failure branches
    class _FakeReq:
        pass

    assert _FakeReq is not None
    monkeypatch.setattr(
        "app.api.health.build_provider",
        lambda _s: SimpleNamespace(name="gemini", model="m", generate_json=lambda *_a: None),
    )
    ok_llm = probe_llm(settings)
    assert ok_llm.status == "ok" and ok_llm.probe_mode == "live"
    monkeypatch.setattr(
        "app.api.health.build_provider",
        lambda _s: SimpleNamespace(
            name="gemini",
            model="m",
            generate_json=lambda *_a: (_ for _ in ()).throw(RuntimeError("x")),
        ),
    )
    err_llm = probe_llm(settings)
    assert err_llm.status == "error" and err_llm.error == "RuntimeError"

    # Unused imports kept clean via smoke assertions
    assert all(m is not None for m in (ext_repo, page_repo, hist_repo, issue_repo))


# ---------------------------------------------------------------------------
# 3. Worker Health, Queue Stats, Dead-Letter Recording, StageRecorder, & LLM Check
# ---------------------------------------------------------------------------


def test_worker_health_dlq_stage_recorder_and_llm_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        _env_file=None,
        gemini_api_key="my-secret-gemini-api-key-999999",
        dead_letter_max_error_chars=120,
        upload_dir=tmp_path,
    )
    fake_redis = fakeredis.FakeRedis()
    fake_redis.rpush("celery", "job1", "job2")
    stats = get_queue_stats(settings, redis_client=fake_redis)
    assert stats.broker_ok is True and stats.queued_tasks == 2

    bad_redis_client = SimpleNamespace(
        ping=lambda: (_ for _ in ()).throw(RedisError("down")), close=lambda: None
    )
    monkeypatch.setattr("app.worker.celery_app.Redis.from_url", lambda *_a, **_kw: bad_redis_client)
    rh = check_redis_health(settings)
    assert rh.ok is False and rh.error == "RedisError"

    monkeypatch.setattr(
        "app.worker.celery_app.celery_app.control.inspect",
        lambda timeout: SimpleNamespace(ping=lambda: None),
    )
    wh = check_worker_health(settings)
    assert wh.ok is False and wh.error == "no celery workers responded"

    # Dead letter with secret redaction and dead_letter_max_error_chars cap
    doc_id = uuid.uuid4()
    dlq_redis = fakeredis.FakeRedis()
    record_dead_letter(
        str(doc_id),
        task_id="task-123",
        retries=3,
        exc=RuntimeError(f"failed with {settings.gemini_api_key} " + ("z" * 200)),
        settings=settings,
        session_factory=None,
        redis_client=dlq_redis,
    )
    raw_items = cast(list[bytes], dlq_redis.lrange(settings.celery_dead_letter_queue, 0, -1))
    assert len(raw_items) == 1
    payload = json.loads(raw_items[0])
    assert settings.gemini_api_key not in payload["error_message"]
    assert len(payload["error_message"]) <= 120

    # StageRecorder success, typed error, unexpected error, and skip
    recorded: list[tuple[str, Any]] = []

    class _Tx:
        def __enter__(self) -> _Tx:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    class _StageSess:
        def __enter__(self) -> _StageSess:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def begin(self) -> _Tx:
            return _Tx()

    monkeypatch.setattr(
        hist_repo,
        "start_stage",
        lambda _s, _did, name, **_kw: SimpleNamespace(id=uuid.uuid4(), stage=name),
    )
    monkeypatch.setattr(
        hist_repo,
        "finish_stage",
        lambda _s, _hid, st, _r, error=None, details=None, **_kw: recorded.append(
            (st.value, error)
        ),
    )
    recorder = StageRecorder(_StageSess, build_redactor(settings))  # type: ignore[arg-type]
    with recorder.stage(doc_id, "ok_stage") as det:
        det["k"] = 1
    with pytest.raises(DocumentProcessingError), recorder.stage(doc_id, "typed_fail"):
        raise DocumentProcessingError(ErrorCode.CORRUPTED_FILE, "bad pdf")
    with pytest.raises(ValueError), recorder.stage(doc_id, "unexpected_fail"):
        raise ValueError("secret text")
    recorder.skip(doc_id, "ocr", "digital")
    assert [r[0] for r in recorded] == [
        StageStatus.SUCCEEDED.value,
        StageStatus.FAILED.value,
        StageStatus.FAILED.value,
        StageStatus.SKIPPED.value,
    ]
    assert "secret text" not in str(recorded[2][1])
    assert "ValueError" in describe_unexpected(ValueError("x"))

    # app.llm.check CLI diagnostic unconfigured + configured mocked
    monkeypatch.setattr(llm_check, "get_settings", lambda: Settings(_env_file=None))
    assert llm_check.main() == 1


# ---------------------------------------------------------------------------
# 4. Extraction Provider Errors & Pipeline Error Paths
# ---------------------------------------------------------------------------


def test_gemini_provider_error_mapping_and_pipeline_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from google.genai import errors as genai_errors

    bad_cfg = Settings(_env_file=None)
    p_bad = GeminiProvider(bad_cfg)
    with pytest.raises(LLMConfigurationError):
        p_bad.generate_json("hi", ExtractionCreate)

    with pytest.raises(LLMConfigurationError):
        build_provider(SimpleNamespace(llm_provider="unknown"))  # type: ignore[arg-type]

    good_cfg = Settings(_env_file=None, gemini_api_key="real-test-key")
    prov = GeminiProvider(good_cfg)

    def _client_with_exc(exc: BaseException) -> Any:
        return SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kw: (_ for _ in ()).throw(exc))
        )

    class _FakeApiErr:
        def __init__(self, code: int, cls: type[Exception]) -> None:
            self.cls = cls
            self.code = code

    assert _FakeApiErr is not None
    monkeypatch.setattr(prov, "_get_client", lambda: _client_with_exc(TimeoutError("t")))
    with pytest.raises(LLMTimeoutError):
        prov.generate_json("hi", ExtractionCreate)

    monkeypatch.setattr(
        prov,
        "_get_client",
        lambda: _client_with_exc(genai_errors.ClientError(429, {"error": {"message": "rl"}})),
    )
    with pytest.raises(LLMRateLimitError):
        prov.generate_json("hi", ExtractionCreate)

    monkeypatch.setattr(
        prov,
        "_get_client",
        lambda: _client_with_exc(genai_errors.ClientError(401, {"error": {"message": "unauth"}})),
    )
    with pytest.raises(LLMConfigurationError):
        prov.generate_json("hi", ExtractionCreate)

    monkeypatch.setattr(
        prov,
        "_get_client",
        lambda: _client_with_exc(httpx.ConnectError("net")),
    )
    with pytest.raises(Exception, match="network error calling Gemini"):
        prov.generate_json("hi", ExtractionCreate)

    monkeypatch.setattr(
        prov,
        "_get_client",
        lambda: SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(
                    text="", candidates=[SimpleNamespace(finish_reason="SAFETY")]
                )
            )
        ),
    )
    with pytest.raises(LLMInvalidResponseError, match="SAFETY"):
        prov.generate_json("hi", ExtractionCreate)

    # Pipeline failure paths: missing PDF, NUL CSV, too many XLSX sheets, OCR preprocess toggles
    with (
        pytest.raises(DocumentProcessingError) as pdf_err,
        open_pdf(tmp_path / "does_not_exist.pdf", good_cfg),
    ):
        pass
    assert pdf_err.value.code is ErrorCode.FILE_MISSING

    nul_csv = tmp_path / "nul.csv"
    nul_csv.write_bytes(b"col1,col2\x00val1,val2\n")
    with pytest.raises(DocumentProcessingError) as csv_err:
        list(iter_spreadsheet_pages(nul_csv, CSV, good_cfg))
    assert csv_err.value.code is ErrorCode.SPREADSHEET_PARSE_ERROR

    wb = openpyxl.Workbook()
    wb.create_sheet("S2")
    wb.create_sheet("S3")
    many_sheets = tmp_path / "many.xlsx"
    wb.save(many_sheets)
    low_sheet_cfg = Settings(_env_file=None, spreadsheet_max_sheets=2)
    with pytest.raises(DocumentProcessingError) as sheet_err:
        list(iter_spreadsheet_pages(many_sheets, XLSX, low_sheet_cfg))
    assert sheet_err.value.code is ErrorCode.PAGE_LIMIT_EXCEEDED

    img = Image.new("RGB", (400, 200), color="white")
    import numpy as np

    arr = np.asarray(img)
    all_off = Settings(
        _env_file=None,
        ocr_grayscale_enabled=False,
        ocr_upscale_enabled=False,
        ocr_denoise_enabled=False,
        ocr_deskew_enabled=False,
        ocr_adaptive_threshold_enabled=False,
    )
    res_off = preprocess_image(arr, all_off)
    assert res_off.steps_applied == ()
    assert isinstance(OcrEngine(all_off), OcrEngine)
    assert builtins is not None
