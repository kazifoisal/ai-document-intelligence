"""Unit tests for the evaluation metrics module (no live server required)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_eval_module() -> Any:
    eval_path = REPO_ROOT / "evaluation" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("run_eval", eval_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_field_equal_handles_money_dates_text_and_nulls() -> None:
    mod = _load_eval_module()
    assert mod.field_equal("total", "119.00", "119.0000")
    assert not mod.field_equal("total", "119.00", "119.01")
    assert mod.field_equal("invoice_date", "2026-11-15", "2026-11-15")
    assert mod.field_equal("supplier_name", "ACME  GmbH", "acme gmbh")
    assert mod.field_equal("customer_name", None, None)
    assert not mod.field_equal("customer_name", None, "Hallucinated Ltd")


def test_compute_metrics_tracks_accuracy_and_hallucinations() -> None:
    mod = _load_eval_module()
    manifest = {
        "documents": [
            {
                "file": "a.pdf",
                "category": "digital_pdf",
                "expect": {
                    "upload_status": 202,
                    "final_status": ["completed"],
                    "error_code": None,
                    "fields": {
                        "invoice_number": "INV-1",
                        "invoice_date": "2026-01-01",
                        "supplier_name": "Acme",
                        "customer_name": None,
                        "subtotal": "10.00",
                        "tax": "2.00",
                        "total": "12.00",
                        "currency": "EUR",
                    },
                    "expected_rules": [],
                    "ocr": False,
                    "source_text": None,
                },
            }
        ]
    }
    results = [
        {
            "file": "a.pdf",
            "category": "digital_pdf",
            "upload_status": 202,
            "upload_ok": True,
            "final_status": "completed",
            "status_ok": True,
            "end_to_end_s": 1.5,
            "rule_codes": [],
            "stages": [{"stage": "llm_extraction", "duration_ms": 500, "details": {"model": "m"}}],
            "extraction": {
                "invoice_number": "INV-1",
                "invoice_date": "2026-01-01",
                "supplier_name": "Acme",
                "customer_name": None,
                "subtotal": "10.0000",
                "tax": "2.0000",
                "total": "12.0000",
                "currency": "EUR",
                "field_confidences": {
                    k: {"confidence": 0.95 if k != "customer_name" else 0.0, "reason": None}
                    for k in mod.FIELDS
                },
            },
        }
    ]
    metrics = mod.compute_metrics(results, manifest, cutoff=0.70)
    assert metrics["extraction"]["overall_field_accuracy"] == pytest.approx(1.0)
    assert metrics["extraction"]["hallucination_rate_on_absent_fields"] == pytest.approx(0.0)
    assert metrics["llm_models_used"] == ["m"]


def test_compute_metrics_reports_honest_na_when_llm_not_configured() -> None:
    mod = _load_eval_module()
    manifest = {
        "documents": [
            {
                "file": "a.pdf",
                "category": "digital_pdf",
                "expect": {
                    "upload_status": 202,
                    "final_status": ["completed"],
                    "error_code": None,
                    "fields": {"total": "12.00"},
                    "expected_rules": [],
                    "ocr": False,
                    "source_text": None,
                },
            }
        ]
    }
    results = [
        {
            "file": "a.pdf",
            "category": "digital_pdf",
            "upload_status": 202,
            "upload_ok": True,
            "final_status": "failed",
            "status_ok": False,
            "error_code": "llm_not_configured",
            "end_to_end_s": 0.4,
            "rule_codes": [],
            "stages": [],
            "extraction": None,
        }
    ]
    metrics = mod.compute_metrics(results, manifest, cutoff=0.70)
    assert isinstance(metrics["extraction"], str)
    assert "llm_not_configured" in metrics["extraction"]
