"""Tests for evaluation/generate_dataset.py, public_datasets.py, and run_evaluation.py."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pymupdf
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO_ROOT / "evaluation"


def _load_eval_mod(filename: str) -> Any:
    path = EVAL_DIR / filename
    mod_name = f"eval_mod_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_generate_dataset_quick_builds_varied_layouts_bad_cases_and_stress_pdf(
    tmp_path: Path,
) -> None:
    gen = _load_eval_mod("generate_dataset.py")
    out = tmp_path / "ds"
    manifest = gen.generate_dataset(out, seed=99, stress_pages=5, quick=True)
    gt = json.loads((out / "ground_truth.json").read_text(encoding="utf-8"))

    cats = {d["category"] for d in gt["documents"]}
    assert {
        "digital_pdf",
        "multipage_pdf",
        "multi_invoice_pdf",
        "scanned_pdf",
        "noisy_jpg",
        "noisy_png",
        "tiff",
        "xlsx",
        "csv",
        "missing_fields",
        "math_error",
        "duplicate_baseline",
        "duplicate_copy",
        "corrupted_file",
        "stress_pdf",
    }.issubset(cats)

    assert manifest["stress_pages"] == 5
    with pymupdf.open(
        str(out / "stress_1000_pages.pdf")
    ) as stress_doc:  # type: ignore[no-untyped-call]
        assert stress_doc.page_count == 5

    multi_inv = next(d for d in gt["documents"] if d["category"] == "multi_invoice_pdf")
    assert len(multi_inv["invoices"]) >= 2

    missing = next(d for d in gt["documents"] if d["category"] == "missing_fields")
    assert missing["expected_validation_rules"] == ["MISSING_REQUIRED_FIELD"]
    assert missing["invoices"][0]["invoice_date"] is None


def test_evaluation_metric_helpers_and_report_rendering() -> None:
    ev = _load_eval_mod("run_evaluation.py")

    assert ev.field_match_exact("total", "119.00", "119.0000")
    assert not ev.field_match_exact("total", "119.00", "119.02")
    assert ev.field_match_tolerance("total", "119.00", "119.02")
    assert not ev.field_match_tolerance("total", "119.00", "119.05")
    assert ev.field_match_tolerance(
        "supplier_name",
        "Northwind Components GmbH",
        "Northwind Component GmbH",
    )

    tp, fp, fn = ev.line_item_f1_counts(
        [
            {"description": "Steel Bracket M8", "amount": "100.00"},
            {"description": "Copper Cable 5m", "amount": "50.00"},
        ],
        [
            {"description": "Steel Bracket M8", "amount": "100.00"},
            {"description": "Wrong Extra Item", "amount": "20.00"},
        ],
    )
    assert (tp, fp, fn) == (1, 1, 1)
    prf = ev.prf_from_counts(tp, fp, fn)
    assert prf["f1"] == 0.5

    records = [
        {
            "file": "a.pdf",
            "category": "digital_pdf",
            "expected_upload_status": 202,
            "expected_statuses": ["completed"],
            "expected_error_codes": [],
            "expected_validation_rules": [],
            "truth_invoices": [
                {
                    "invoice_number": "INV-1",
                    "invoice_date": "2026-10-01",
                    "supplier_name": "Acme Ltd",
                    "customer_name": "Globex",
                    "subtotal": "100.00",
                    "tax": "19.00",
                    "total": "119.00",
                    "currency": "EUR",
                    "line_items": [{"description": "Item 1", "amount": "100.00"}],
                }
            ],
            "upload_status": 202,
            "final_status": "completed",
            "error_code": None,
            "pages_count": 1,
            "duration_s": 1.25,
            "sec_per_page": 1.25,
            "ocr_cer": None,
            "predicted_invoices": [
                {
                    "invoice_number": "INV-1",
                    "invoice_date": "2026-10-01",
                    "supplier_name": "Acme Ltd",
                    "customer_name": "Globex",
                    "subtotal": "100.00",
                    "tax": "19.00",
                    "total": "119.00",
                    "currency": "EUR",
                    "line_items": [{"description": "Item 1", "amount": "100.00"}],
                }
            ],
            "actual_validation_rules": [],
            "field_exact_errors": 0,
            "line_item_missed": 0,
            "field_diffs": [],
            "outcome_passed": True,
        },
        {
            "file": "b_bad.pdf",
            "category": "math_error",
            "expected_upload_status": 202,
            "expected_statuses": ["needs_review"],
            "expected_error_codes": [],
            "expected_validation_rules": ["TOTAL_MISMATCH"],
            "truth_invoices": [],
            "upload_status": 202,
            "final_status": "needs_review",
            "error_code": None,
            "pages_count": 1,
            "duration_s": 0.9,
            "sec_per_page": 0.9,
            "ocr_cer": 0.04,
            "predicted_invoices": [
                {
                    "invoice_number": "INV-2",
                    "invoice_date": "2026-10-02",
                    "supplier_name": "Bad Co",
                    "customer_name": "Globex",
                    "subtotal": "10.00",
                    "tax": "1.00",
                    "total": "25.00",
                    "currency": "USD",
                    "line_items": [],
                }
            ],
            "actual_validation_rules": ["TOTAL_MISMATCH"],
            "field_exact_errors": 0,
            "line_item_missed": 0,
            "field_diffs": [],
            "outcome_passed": True,
        },
    ]
    stress = {
        "file": "stress_1000_pages.pdf",
        "pages": 1000,
        "elapsed_s": 4.2,
        "pages_per_second": 238.1,
        "peak_tracemalloc_mib": 14.5,
        "peak_rss_mib": 180.0,
        "final_status": "completed",
        "invoice_matched": True,
    }
    meta = {
        "generated_at": "2026-12-04T00:00:00Z",
        "mode": "direct",
        "dataset_dir": "evaluation/dataset",
        "llm_provider": "gemini",
        "llm_model": "gemini-3.5-flash-lite",
        "python_version": "3.11.5",
        "platform": "test",
        "total_wall_seconds": 5.2,
        "process_peak_rss_mib": 180.0,
    }
    metrics = ev.compute_metrics(records, stress, metadata=meta)
    assert metrics["summary"]["document_success_rate"] == 1.0
    assert metrics["validation_metrics"]["error_rules_only"]["recall"] == 1.0
    md = ev.render_report(metrics)
    assert "# Evaluation Report" in md
    assert "`238.1`" in md
    assert "`TOTAL_MISMATCH`" in md


def test_public_dataset_sroie_and_cord_loaders(tmp_path: Path) -> None:
    pub = _load_eval_mod("public_datasets.py")

    sroie_dir = tmp_path / "sroie"
    (sroie_dir / "img").mkdir(parents=True)
    (sroie_dir / "entities").mkdir(parents=True)
    (sroie_dir / "img" / "r01.jpg").write_bytes(b"\xff\xd8\xff\xe0")
    (sroie_dir / "entities" / "r01.txt").write_text(
        json.dumps({"company": "SROIE Mart", "date": "2020-01-05", "total": "RM 14.50"}),
        encoding="utf-8",
    )
    sroie_rows = pub.load_sroie_subset(sroie_dir, limit=10)
    assert len(sroie_rows) == 1
    assert sroie_rows[0]["invoices"][0]["supplier_name"] == "SROIE Mart"
    assert sroie_rows[0]["invoices"][0]["total"] == "14.50"

    cord_dir = tmp_path / "cord"
    (cord_dir / "img").mkdir(parents=True)
    (cord_dir / "json").mkdir(parents=True)
    (cord_dir / "img" / "c01.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (cord_dir / "json" / "c01.json").write_text(
        json.dumps(
            {
                "gt_parse": {
                    "menu": [{"nm": "Latte", "cnt": "2", "price": "8,50"}],
                    "sub_total": {"subtotal_price": "8,50", "tax_price": "0,85"},
                    "total": {"total_price": "9,35"},
                }
            }
        ),
        encoding="utf-8",
    )
    cord_rows = pub.load_cord_subset(cord_dir, limit=10)
    assert len(cord_rows) == 1
    assert cord_rows[0]["invoices"][0]["total"] == "9.35"
    assert cord_rows[0]["invoices"][0]["line_items"][0]["description"] == "Latte"

    with pytest.raises(FileNotFoundError, match="SROIE 2019"):
        pub.load_sroie_subset(tmp_path / "missing_sroie")


def test_saved_results_json_reproduces_evaluation_report_verbatim() -> None:
    results_path = EVAL_DIR / "results.json"
    report_path = REPO_ROOT / "EVALUATION_REPORT.md"
    if not results_path.is_file() or not report_path.is_file():
        pytest.skip("evaluation/results.json not yet generated")
    ev = _load_eval_mod("run_evaluation.py")
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    rendered = ev.render_report(payload)
    assert report_path.read_text(encoding="utf-8") == rendered
