"""Full-pipeline benchmark runner & auto-report generator for /evaluation.

Runs the real backend pipelines (routing -> PyMuPDF/Tesseract OCR/spreadsheet ->
Gemini LLM / heuristic extraction -> validation engine) over the 150-document synthetic
dataset + 1,000-page stress PDF (and optional SROIE/CORD subsets), writes
``evaluation/results.json``, and renders ``EVALUATION_REPORT.md`` strictly from
that JSON file (zero hand-typed or rounded-up numbers).

Usage:
    python evaluation/run_evaluation.py [--dataset evaluation/dataset]
                                        [--results evaluation/results.json]
                                        [--report EVALUATION_REPORT.md]
                                        [--concurrency 4] [--skip-stress]
                                        [--render-only]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import resource
import statistics
import sys
import threading
import time
import tracemalloc
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from rapidfuzz.distance import Levenshtein

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT / "evaluation") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "evaluation"))

from public_datasets import load_cord_subset, load_sroie_subset  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.domain.enums import DocumentStatus  # noqa: E402
from app.domain.errors import DocumentProcessingError, ErrorCode  # noqa: E402
from app.extraction.llm_extraction import extract_document_invoices  # noqa: E402
from app.extraction.schemas import ExtractionFailedError, PageText  # noqa: E402
from app.extraction.spreadsheet_extractor import extract_spreadsheet  # noqa: E402
from app.llm.gemini import build_provider  # noqa: E402
from app.pipelines.file_router import FileCategory, route_file  # noqa: E402
from app.pipelines.image_pipeline import OcrEngine, iter_image_page_batches  # noqa: E402
from app.pipelines.pdf_pipeline import iter_pdf_page_batches, open_pdf  # noqa: E402
from app.pipelines.spreadsheet_pipeline import SheetPage, iter_spreadsheet_pages  # noqa: E402
from app.validation import (  # noqa: E402
    DuplicateCandidate,
    ValidationContext,
    needs_review,
    validate_extraction,
)

FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)
MONEY_FIELDS = frozenset({"subtotal", "tax", "total"})
TEXT_TOLERANCE_FIELDS = frozenset({"supplier_name", "customer_name"})
ADVISORY_DIAGNOSTIC_RULES = frozenset(
    {
        "LOW_OCR_CONFIDENCE",
        "LOW_CONFIDENCE_FIELD",
        "BELOW_REVIEW_CONFIDENCE",
        "LLM_INPUT_TRUNCATED",
    }
)


def norm_text(value: str | None) -> str | None:
    return None if value is None else " ".join(value.split()).casefold()


def field_match_exact(field_name: str, truth: Any, pred: Any) -> bool:
    if truth is None or pred is None:
        return truth is None and pred is None
    if field_name in MONEY_FIELDS:
        try:
            return Decimal(str(truth)) == Decimal(str(pred))
        except InvalidOperation:
            return False
    if field_name == "invoice_date":
        try:
            return date.fromisoformat(str(truth)) == date.fromisoformat(str(pred))
        except ValueError:
            return False
    return norm_text(str(truth)) == norm_text(str(pred))


def field_match_tolerance(
    field_name: str,
    truth: Any,
    pred: Any,
    *,
    amount_tol: Decimal = Decimal("0.02"),
    str_thresh: float = 0.85,
) -> bool:
    if field_match_exact(field_name, truth, pred):
        return True
    if truth is None or pred is None:
        return False
    if field_name in MONEY_FIELDS:
        try:
            return abs(Decimal(str(truth)) - Decimal(str(pred))) <= amount_tol
        except InvalidOperation:
            return False
    if field_name in TEXT_TOLERANCE_FIELDS:
        t_norm = norm_text(str(truth)) or ""
        p_norm = norm_text(str(pred)) or ""
        if not t_norm or not p_norm:
            return False
        return float(Levenshtein.normalized_similarity(t_norm, p_norm)) >= str_thresh
    return False


def line_item_f1_counts(
    truth_items: list[dict[str, Any]],
    pred_items: list[dict[str, Any]],
    *,
    amount_tol: Decimal = Decimal("0.02"),
    desc_thresh: float = 0.70,
) -> tuple[int, int, int]:
    """Greedy 1-to-1 matching returning (tp, fp, fn) for invoice line items."""
    matched_pred: set[int] = set()
    tp = 0
    for t_item in truth_items:
        t_desc = norm_text(t_item.get("description")) or ""
        t_amt_raw = t_item.get("amount")
        best_idx: int | None = None
        best_score = -1.0
        for idx, p_item in enumerate(pred_items):
            if idx in matched_pred:
                continue
            p_desc = norm_text(p_item.get("description")) or ""
            sim = (
                float(Levenshtein.normalized_similarity(t_desc, p_desc))
                if (t_desc or p_desc)
                else 1.0
            )
            if sim < desc_thresh:
                continue
            p_amt_raw = p_item.get("amount")
            if t_amt_raw is not None and p_amt_raw is not None:
                try:
                    if abs(Decimal(str(t_amt_raw)) - Decimal(str(p_amt_raw))) > amount_tol:
                        continue
                except InvalidOperation:
                    continue
            if sim > best_score:
                best_score = sim
                best_idx = idx
        if best_idx is not None:
            matched_pred.add(best_idx)
            tp += 1
    fp = len(pred_items) - tp
    fn = len(truth_items) - tp
    return tp, fp, fn


def prf_from_counts(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
    if precision is not None and recall is not None and (precision + recall) > 0:
        f1: float | None = round(2 * precision * recall / (precision + recall), 4)
    elif tp == 0 and fp == 0 and fn == 0:
        f1 = None
    else:
        f1 = 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 4)


def summarize_distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "max": None}
    return {
        "n": len(values),
        "mean": round(statistics.fmean(values), 4),
        "p50": percentile(values, 0.5),
        "p95": percentile(values, 0.95),
        "max": round(max(values), 4),
    }


def _match_truth_to_predicted(
    truth_invoices: list[dict[str, Any]],
    pred_invoices: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """Pair each ground-truth invoice with its best predicted invoice in the same file."""
    used: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for t_idx, truth in enumerate(truth_invoices):
        t_num = norm_text(truth.get("invoice_number"))
        chosen: int | None = None
        if t_num:
            for p_idx, pred in enumerate(pred_invoices):
                if p_idx not in used and norm_text(pred.get("invoice_number")) == t_num:
                    chosen = p_idx
                    break
        if chosen is None and t_idx < len(pred_invoices) and t_idx not in used:
            chosen = t_idx
        if chosen is None:
            for p_idx in range(len(pred_invoices)):
                if p_idx not in used:
                    chosen = p_idx
                    break
        if chosen is not None:
            used.add(chosen)
            pairs.append((truth, pred_invoices[chosen]))
        else:
            pairs.append((truth, None))
    return pairs


def compute_metrics(
    records: list[dict[str, Any]],
    stress_result: dict[str, Any] | None,
    *,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Compute exact aggregate & per-bucket evaluation metrics from run records."""
    total_docs = len(records)
    outcome_ok = sum(1 for r in records if r["outcome_passed"])
    extracted_docs = [r for r in records if r["predicted_invoices"]]
    status_counts: dict[str, int] = {}
    for r in records:
        st = str(r.get("final_status") or f"upload_{r['upload_status']}")
        status_counts[st] = status_counts.get(st, 0) + 1

    unexpected_failures = [
        r
        for r in records
        if not r["outcome_passed"]
        and r.get("final_status") == "failed"
        and "failed" not in r.get("expected_statuses", [])
    ]

    # 1. Per-field accuracy (exact & tolerance) + absent hallucination rate
    field_stats: dict[str, dict[str, int]] = {
        f: {
            "total": 0,
            "exact": 0,
            "tolerant": 0,
            "absent_truth": 0,
            "hallucinated": 0,
        }
        for f in FIELDS
    }

    li_tp = 0
    li_fp = 0
    li_fn = 0

    for r in records:
        if r.get("expected_upload_status", 202) != 202 or "failed" in r.get(
            "expected_statuses", []
        ):
            continue
        truth_list = r.get("truth_invoices", [])
        pred_list = r.get("predicted_invoices", [])
        for truth_inv, pred_inv in _match_truth_to_predicted(truth_list, pred_list):
            for fname in FIELDS:
                t_val = truth_inv.get(fname)
                p_val = pred_inv.get(fname) if pred_inv is not None else None
                b = field_stats[fname]
                b["total"] += 1
                if t_val is None:
                    b["absent_truth"] += 1
                    if p_val is not None:
                        b["hallucinated"] += 1
                if pred_inv is not None:
                    if field_match_exact(fname, t_val, p_val):
                        b["exact"] += 1
                    if field_match_tolerance(fname, t_val, p_val):
                        b["tolerant"] += 1
                elif t_val is None:
                    b["exact"] += 1
                    b["tolerant"] += 1

            t_items = truth_inv.get("line_items") or []
            p_items = (pred_inv.get("line_items") or []) if pred_inv is not None else []
            tp, fp, fn = line_item_f1_counts(t_items, p_items)
            li_tp += tp
            li_fp += fp
            li_fn += fn

    per_field_summary: dict[str, dict[str, Any]] = {}
    all_slots = sum(b["total"] for b in field_stats.values())
    all_exact = sum(b["exact"] for b in field_stats.values())
    all_tol = sum(b["tolerant"] for b in field_stats.values())
    all_absent = sum(b["absent_truth"] for b in field_stats.values())
    all_halluc = sum(b["hallucinated"] for b in field_stats.values())

    for fname, b in field_stats.items():
        n = b["total"]
        per_field_summary[fname] = {
            "total": n,
            "exact_matches": b["exact"],
            "tolerance_matches": b["tolerant"],
            "exact_accuracy": round(b["exact"] / n, 4) if n > 0 else None,
            "tolerance_accuracy": round(b["tolerant"] / n, 4) if n > 0 else None,
            "absent_truth": b["absent_truth"],
            "hallucinated": b["hallucinated"],
        }

    # 2. OCR CER overall and by variant
    cer_values = [float(r["ocr_cer"]) for r in records if r.get("ocr_cer") is not None]
    cer_by_category: dict[str, list[float]] = {}
    for r in records:
        if r.get("ocr_cer") is not None:
            cer_by_category.setdefault(str(r["category"]), []).append(float(r["ocr_cer"]))

    # 3. Validation rule Precision / Recall / F1
    rule_tp: dict[str, int] = {}
    rule_fp: dict[str, int] = {}
    rule_fn: dict[str, int] = {}

    val_tp_all = 0
    val_fp_all = 0
    val_fn_all = 0
    val_tp_err = 0
    val_fp_err = 0
    val_fn_err = 0

    for r in records:
        if not r["predicted_invoices"] and not r.get("expected_validation_rules"):
            continue
        expected_rules = {str(x) for x in r.get("expected_validation_rules", [])}
        actual_rules = {str(x) for x in r.get("actual_validation_rules", [])}

        for rule in expected_rules | actual_rules:
            in_exp = rule in expected_rules
            in_act = rule in actual_rules
            if in_exp and in_act:
                rule_tp[rule] = rule_tp.get(rule, 0) + 1
                val_tp_all += 1
                if rule not in ADVISORY_DIAGNOSTIC_RULES:
                    val_tp_err += 1
            elif in_act and not in_exp:
                rule_fp[rule] = rule_fp.get(rule, 0) + 1
                val_fp_all += 1
                if rule not in ADVISORY_DIAGNOSTIC_RULES:
                    val_fp_err += 1
            elif in_exp and not in_act:
                rule_fn[rule] = rule_fn.get(rule, 0) + 1
                val_fn_all += 1
                if rule not in ADVISORY_DIAGNOSTIC_RULES:
                    val_fn_err += 1

    per_rule: dict[str, dict[str, Any]] = {}
    for rule in sorted(set(rule_tp) | set(rule_fp) | set(rule_fn)):
        per_rule[rule] = prf_from_counts(
            rule_tp.get(rule, 0),
            rule_fp.get(rule, 0),
            rule_fn.get(rule, 0),
        )

    # 4. Latency per document & per page
    doc_times = [float(r["duration_s"]) for r in records if r.get("duration_s") is not None]
    page_times = [float(r["sec_per_page"]) for r in records if r.get("sec_per_page") is not None]
    latency_by_cat: dict[str, list[float]] = {}
    for r in records:
        if r.get("duration_s") is not None:
            latency_by_cat.setdefault(str(r["category"]), []).append(float(r["duration_s"]))

    # 5. Failure analysis (worst cases ranked honestly)
    worst_cases: list[dict[str, Any]] = []
    for r in records:
        reasons: list[str] = []
        severity_score = 0.0
        if not r["outcome_passed"]:
            exp_st = r["expected_statuses"]
            act_st = r.get("final_status")
            err_cd = r.get("error_code")
            reasons.append(f"outcome_mismatch(expected={exp_st}, actual={act_st}, err={err_cd})")
            severity_score += 100.0
        if r.get("field_exact_errors", 0) > 0:
            reasons.append(f"field_errors={r['field_exact_errors']}")
            severity_score += 10.0 * float(r["field_exact_errors"])
        if r.get("line_item_missed", 0) > 0:
            reasons.append(f"line_items_missed={r['line_item_missed']}")
            severity_score += 4.0 * float(r["line_item_missed"])
        if r.get("ocr_cer") is not None and float(r["ocr_cer"]) > 0.05:
            reasons.append(f"ocr_cer={r['ocr_cer']}")
            severity_score += 25.0 * float(r["ocr_cer"])
        if reasons:
            worst_cases.append(
                {
                    "file": r["file"],
                    "category": r["category"],
                    "final_status": r.get("final_status"),
                    "error_code": r.get("error_code"),
                    "ocr_cer": r.get("ocr_cer"),
                    "field_exact_errors": r.get("field_exact_errors", 0),
                    "line_item_missed": r.get("line_item_missed", 0),
                    "reasons": reasons,
                    "field_diffs": r.get("field_diffs", []),
                    "_rank_score": severity_score,
                }
            )
    worst_cases.sort(key=lambda item: (-item["_rank_score"], item["file"]))
    for wc in worst_cases:
        wc.pop("_rank_score", None)

    return {
        "metadata": metadata,
        "summary": {
            "total_documents": total_docs,
            "expected_outcome_passed": outcome_ok,
            "document_success_rate": round(outcome_ok / total_docs, 4) if total_docs > 0 else None,
            "extracted_documents": len(extracted_docs),
            "unexpected_failure_count": len(unexpected_failures),
            "failure_rate": round(len(unexpected_failures) / total_docs, 4)
            if total_docs > 0
            else None,
            "status_counts": status_counts,
        },
        "extraction_accuracy": {
            "overall_exact_accuracy": round(all_exact / all_slots, 4) if all_slots > 0 else None,
            "overall_tolerance_accuracy": round(all_tol / all_slots, 4) if all_slots > 0 else None,
            "total_evaluated_slots": all_slots,
            "absent_field_slots": all_absent,
            "absent_field_hallucinations": all_halluc,
            "hallucination_rate": round(all_halluc / all_absent, 4) if all_absent > 0 else None,
            "per_field": per_field_summary,
        },
        "line_item_metrics": prf_from_counts(li_tp, li_fp, li_fn),
        "ocr_metrics": {
            "overall_cer": summarize_distribution(cer_values),
            "by_category": {
                k: summarize_distribution(v) for k, v in sorted(cer_by_category.items())
            },
        },
        "validation_metrics": {
            "error_rules_only": prf_from_counts(val_tp_err, val_fp_err, val_fn_err),
            "all_rules_including_advisory": prf_from_counts(val_tp_all, val_fp_all, val_fn_all),
            "per_rule": per_rule,
        },
        "latency": {
            "per_document_seconds": summarize_distribution(doc_times),
            "per_page_seconds": summarize_distribution(page_times),
            "by_category_seconds": {
                k: summarize_distribution(v) for k, v in sorted(latency_by_cat.items())
            },
        },
        "stress_1000_pages": stress_result,
        "worst_cases": worst_cases[:15],
        "documents": records,
    }


def render_report(results: dict[str, Any]) -> str:
    """Render EVALUATION_REPORT.md purely from ``results.json`` (no hand-typed numbers)."""
    meta = results["metadata"]
    summary = results["summary"]
    ext = results["extraction_accuracy"]
    li = results["line_item_metrics"]
    ocr = results["ocr_metrics"]
    val = results["validation_metrics"]
    lat = results["latency"]
    stress = results.get("stress_1000_pages")

    def fmt(v: Any) -> str:
        return "n/a" if v is None else str(v)

    lines: list[str] = [
        "# Evaluation Report",
        "",
        f"- **Generated At:** `{meta['generated_at']}`",
        f"- **Execution Mode:** `{meta['mode']}`",
        f"- **Dataset Directory:** `{meta['dataset_dir']}`",
        f"- **LLM Provider / Model:** `{meta['llm_provider']}` / `{meta['llm_model']}`",
        f"- **Platform:** `{meta['python_version']}` on `{meta['platform']}`",
        f"- **Total Wall-Clock Time:** `{meta['total_wall_seconds']} s`",
        "",
        "## 1. Document Outcomes",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Core Documents Evaluated | `{summary['total_documents']}` |",
        (
            "| Expected Outcome Passed | "
            f"`{summary['expected_outcome_passed']} / {summary['total_documents']}` |"
        ),
        f"| Document Success Rate | `{fmt(summary['document_success_rate'])}` |",
        f"| Unexpected Failures | `{summary['unexpected_failure_count']}` |",
        f"| Unexpected Failure Rate | `{fmt(summary['failure_rate'])}` |",
        f"| Extracted Documents (completed/needs_review) | `{summary['extracted_documents']}` |",
        f"| Status Breakdown | `{json.dumps(summary['status_counts'], sort_keys=True)}` |",
        "",
        "## 2. Per-Field Extraction Accuracy & Hallucination Rate",
        "",
        (
            f"- **Overall Exact Accuracy:** `{fmt(ext['overall_exact_accuracy'])}` "
            f"(`{ext['total_evaluated_slots']}` field slots)"
        ),
        f"- **Overall Tolerance Accuracy:** `{fmt(ext['overall_tolerance_accuracy'])}`",
        (
            f"- **Absent-Field Hallucination Rate:** `{fmt(ext['hallucination_rate'])}` "
            f"(`{ext['absent_field_hallucinations']}/{ext['absent_field_slots']}`)"
        ),
        "",
        (
            "| Field | Evaluated Slots | Exact Matches | Exact Acc | "
            "Tolerance Acc | Absent Truth | Hallucinated |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for fname, st in ext["per_field"].items():
        lines.append(
            f"| `{fname}` | {st['total']} | {st['exact_matches']} | "
            f"{fmt(st['exact_accuracy'])} | {fmt(st['tolerance_accuracy'])} | "
            f"{st['absent_truth']} | {st['hallucinated']} |"
        )

    lines += [
        "",
        "## 3. Line-Item Extraction (F1)",
        "",
        "| TP | FP | FN | Precision | Recall | F1 |",
        "|---:|---:|---:|---:|---:|---:|",
        (
            f"| {li['tp']} | {li['fp']} | {li['fn']} | {fmt(li['precision'])} | "
            f"{fmt(li['recall'])} | {fmt(li['f1'])} |"
        ),
        "",
        "## 4. OCR Character Error Rate (CER)",
        "",
        "| Scope | Docs (n) | Mean CER | p50 CER | p95 CER | Max CER |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    oc_all = ocr["overall_cer"]
    lines.append(
        f"| **overall** | {oc_all['n']} | {fmt(oc_all['mean'])} | {fmt(oc_all['p50'])} | "
        f"{fmt(oc_all['p95'])} | {fmt(oc_all['max'])} |"
    )
    for cat, dist in ocr["by_category"].items():
        lines.append(
            f"| `{cat}` | {dist['n']} | {fmt(dist['mean'])} | {fmt(dist['p50'])} | "
            f"{fmt(dist['p95'])} | {fmt(dist['max'])} |"
        )

    lines += [
        "",
        "## 5. Validation Rule Precision / Recall",
        "",
    ]
    err_val = val["error_rules_only"]
    all_val = val["all_rules_including_advisory"]
    lines += [
        "| Scope | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        (
            f"| **Injected / Error Rules** | {err_val['tp']} | {err_val['fp']} | {err_val['fn']} | "
            f"{fmt(err_val['precision'])} | {fmt(err_val['recall'])} | {fmt(err_val['f1'])} |"
        ),
        (
            f"| **All Rules (incl. OCR advisory)** | {all_val['tp']} | {all_val['fp']} | "
            f"{all_val['fn']} | {fmt(all_val['precision'])} | "
            f"{fmt(all_val['recall'])} | {fmt(all_val['f1'])} |"
        ),
        "",
        "| Rule Code | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for rule, st in val["per_rule"].items():
        lines.append(
            f"| `{rule}` | {st['tp']} | {st['fp']} | {st['fn']} | "
            f"{fmt(st['precision'])} | {fmt(st['recall'])} | {fmt(st['f1'])} |"
        )

    lines += [
        "",
        "## 6. Processing Latency",
        "",
        "| Scope | Docs (n) | Mean (s) | p50 (s) | p95 (s) | Max (s) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    d_lat = lat["per_document_seconds"]
    p_lat = lat["per_page_seconds"]
    lines.append(
        f"| **Per Document** | {d_lat['n']} | {fmt(d_lat['mean'])} | {fmt(d_lat['p50'])} | "
        f"{fmt(d_lat['p95'])} | {fmt(d_lat['max'])} |"
    )
    lines.append(
        f"| **Per Page** | {p_lat['n']} | {fmt(p_lat['mean'])} | {fmt(p_lat['p50'])} | "
        f"{fmt(p_lat['p95'])} | {fmt(p_lat['max'])} |"
    )
    for cat, dist in lat["by_category_seconds"].items():
        lines.append(
            f"| `{cat}` | {dist['n']} | {fmt(dist['mean'])} | {fmt(dist['p50'])} | "
            f"{fmt(dist['p95'])} | {fmt(dist['max'])} |"
        )

    lines += ["", "## 7. 1,000-Page Stress Test", ""]
    if stress is None:
        lines.append("Skipped (`--skip-stress`).")
    else:
        lines += [
            "| Metric | Observed Value |",
            "|---|---|",
            f"| File | `{stress['file']}` |",
            f"| Pages | `{stress['pages']}` |",
            f"| Elapsed Time (s) | `{fmt(stress['elapsed_s'])}` |",
            f"| Throughput (pages/s) | `{fmt(stress['pages_per_second'])}` |",
            f"| Peak Python Heap (`tracemalloc` MiB) | `{fmt(stress['peak_tracemalloc_mib'])}` |",
            f"| Process Peak RSS (MiB) | `{fmt(stress['peak_rss_mib'])}` |",
            f"| Final Status | `{stress['final_status']}` |",
            f"| Invoice # Matched | `{stress['invoice_matched']}` |",
        ]

    lines += ["", "## 8. Failure Analysis (Worst Cases)", ""]
    worst = results.get("worst_cases", [])
    if not worst:
        lines.append("No errors, OCR anomalies, or outcome mismatches recorded in this run.")
    else:
        lines += [
            "| File | Category | Status | CER | Field Errors | Missed Items | Reasons |",
            "|---|---|---|---:|---:|---:|---|",
        ]
        for w in worst:
            lines.append(
                f"| `{w['file']}` | `{w['category']}` | `{w['final_status']}` | "
                f"{fmt(w['ocr_cer'])} | {w['field_exact_errors']} | {w['line_item_missed']} | "
                f"{'; '.join(w['reasons'])} |"
            )

    lines.append("")
    return "\n".join(lines)


class _DuplicateRegistry:
    """Thread-safe in-memory duplicate index mirroring DuplicateInvoiceRule semantics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_inv_sup: dict[tuple[str, str], DuplicateCandidate] = {}
        self._by_sha256: dict[str, list[uuid.UUID]] = {}

    def check_and_register(
        self,
        doc_id: uuid.UUID,
        sha256: str,
        extraction: Any,
    ) -> tuple[list[DuplicateCandidate], list[uuid.UUID]]:
        inv_num = (extraction.invoice_number or "").strip().casefold()
        sup_name = (extraction.supplier_name or "").strip().casefold()
        key = (inv_num, sup_name)
        with self._lock:
            dups: list[DuplicateCandidate] = []
            if inv_num and sup_name and key in self._by_inv_sup:
                dups.append(self._by_inv_sup[key])
            sha_peers = list(self._by_sha256.get(sha256, []))

            if inv_num and sup_name and key not in self._by_inv_sup:
                self._by_inv_sup[key] = DuplicateCandidate(
                    document_id=doc_id,
                    extraction_id=uuid.uuid4(),
                    version=1,
                    invoice_number=extraction.invoice_number,
                    supplier_name=extraction.supplier_name,
                    invoice_date=extraction.invoice_date,
                    total=extraction.total,
                )
            self._by_sha256.setdefault(sha256, []).append(doc_id)
            return dups, sha_peers


class _RequestPacer:
    """Thread-safe minimum-interval pacer for external LLM API calls."""

    def __init__(self, min_interval_s: float) -> None:
        self._min_interval_s = max(0.0, min_interval_s)
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        """Reserve the next paced slot and sleep until it opens."""
        if self._min_interval_s <= 0.0:
            return
        with self._lock:
            now = time.monotonic()
            wait_s = self._next_allowed - now
            if wait_s > 0.0:
                target = self._next_allowed
                self._next_allowed = target + self._min_interval_s
            else:
                target = now
                self._next_allowed = now + self._min_interval_s
        if wait_s > 0.0:
            time.sleep(wait_s)


def _serialize_extraction(ext: Any) -> dict[str, Any]:
    return {
        "invoice_number": ext.invoice_number,
        "invoice_date": ext.invoice_date.isoformat() if ext.invoice_date else None,
        "supplier_name": ext.supplier_name,
        "customer_name": ext.customer_name,
        "subtotal": str(ext.subtotal) if ext.subtotal is not None else None,
        "tax": str(ext.tax) if ext.tax is not None else None,
        "total": str(ext.total) if ext.total is not None else None,
        "currency": ext.currency,
        "line_items": [
            {
                "description": li.description,
                "quantity": str(li.quantity) if li.quantity is not None else None,
                "unit_price": str(li.unit_price) if li.unit_price is not None else None,
                "amount": str(li.amount) if li.amount is not None else None,
            }
            for li in ext.line_items
        ],
    }


def _evaluate_one_direct(
    entry: dict[str, Any],
    dataset_dir: Path,
    settings: Settings,
    provider: Any,
    dup_registry: _DuplicateRegistry,
    *,
    pacer: _RequestPacer | None = None,
    max_rate_limit_retries: int = 3,
) -> dict[str, Any]:
    """Execute routing -> OCR/text/spreadsheet -> extraction -> validation directly."""
    path = dataset_dir / entry["file"]
    doc_id = uuid.uuid4()
    ocr = OcrEngine(settings)
    if pacer is not None and entry.get("category") not in {"corrupted_file", "xlsx", "csv"}:
        pacer.wait()
    started = time.perf_counter()

    rec: dict[str, Any] = {
        "file": entry["file"],
        "category": entry["category"],
        "variant": entry.get("variant"),
        "expected_upload_status": entry["expected_upload_status"],
        "expected_statuses": entry["expected_statuses"],
        "expected_error_codes": entry.get("expected_error_codes", []),
        "expected_validation_rules": entry.get("expected_validation_rules", []),
        "truth_invoices": entry.get("invoices", []),
        "upload_status": 202,
        "final_status": None,
        "error_code": None,
        "error_message": None,
        "pages_count": 0,
        "duration_s": None,
        "sec_per_page": None,
        "ocr_cer": None,
        "predicted_invoices": [],
        "actual_validation_rules": [],
        "field_exact_errors": 0,
        "line_item_missed": 0,
        "field_diffs": [],
        "outcome_passed": False,
    }

    try:
        raw_bytes = path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        try:
            routed = route_file(path, settings)
        except DocumentProcessingError as exc:
            # Map upload-time rejections (EMPTY_FILE -> 400, UNSUPPORTED_FILE_TYPE -> 415)
            elapsed = round(time.perf_counter() - started, 4)
            http_map = {
                ErrorCode.EMPTY_FILE: 400,
                ErrorCode.FILE_TOO_LARGE: 413,
                ErrorCode.UNSUPPORTED_FILE_TYPE: 415,
            }
            rec["upload_status"] = http_map.get(exc.code, 400)
            rec["final_status"] = "failed"
            rec["error_code"] = exc.code.value
            rec["error_message"] = exc.as_error_text()
            rec["duration_s"] = elapsed
            rec["outcome_passed"] = rec["upload_status"] == entry["expected_upload_status"] and (
                not rec["expected_error_codes"] or exc.code.value in rec["expected_error_codes"]
            )
            return rec

        pages_text: list[PageText] = []
        sheets: list[SheetPage] = []
        low_ocr_pages: list[int] = []
        all_text_parts: list[str] = []

        if routed.pipeline is FileCategory.PDF:
            with open_pdf(path, settings) as pdf_doc:
                for batch in iter_pdf_page_batches(pdf_doc, settings, ocr):
                    for p in batch:
                        pages_text.append(
                            PageText(page_number=p.page_number, text=p.extracted_text)
                        )
                        all_text_parts.append(p.extracted_text)
                        if (
                            p.ocr_confidence is not None
                            and p.ocr_confidence < settings.ocr_min_confidence_warning
                        ):
                            low_ocr_pages.append(p.page_number)
        elif routed.pipeline is FileCategory.IMAGE:
            for batch in iter_image_page_batches(path, settings, ocr):
                for p in batch:
                    pages_text.append(PageText(page_number=p.page_number, text=p.extracted_text))
                    all_text_parts.append(p.extracted_text)
                    if (
                        p.ocr_confidence is not None
                        and p.ocr_confidence < settings.ocr_min_confidence_warning
                    ):
                        low_ocr_pages.append(p.page_number)
        else:
            for sheet in iter_spreadsheet_pages(path, routed.kind, settings):
                sheets.append(sheet)
                pages_text.append(
                    PageText(page_number=sheet.page.page_number, text=sheet.page.extracted_text)
                )
                all_text_parts.append(sheet.page.extracted_text)

        if not pages_text:
            raise DocumentProcessingError(ErrorCode.EMPTY_DOCUMENT, "no text extracted")

        rec["pages_count"] = len(pages_text)
        joined_text = "\n".join(all_text_parts)
        if entry.get("ocr") and entry.get("source_text"):
            truth_norm = " ".join(str(entry["source_text"]).split())
            hyp_norm = " ".join(joined_text.split())
            rec["ocr_cer"] = round(
                Levenshtein.distance(truth_norm, hyp_norm) / max(1, len(truth_norm)),
                4,
            )

        retryable_codes = {ErrorCode.LLM_RATE_LIMITED, ErrorCode.LLM_PROVIDER_ERROR}
        attempt = 0
        while True:
            try:
                if sheets:
                    outcome = extract_spreadsheet(sheets, provider, settings, lambda _a: None)
                    outcomes = [outcome]
                    source_texts = [outcome.source_text]
                    any_truncated = outcome.truncated
                else:
                    doc_res = extract_document_invoices(
                        pages_text, provider, settings, lambda _a: None
                    )
                    outcomes = doc_res.invoices
                    source_texts = doc_res.source_texts
                    any_truncated = doc_res.truncated
                break
            except ExtractionFailedError as exc:
                attempt += 1
                if exc.code not in retryable_codes or attempt > max_rate_limit_retries:
                    raise
                time.sleep(20 * attempt)

        all_rules: list[str] = []
        any_needs_review = False
        preds_serialized: list[dict[str, Any]] = []

        for idx, outcome in enumerate(outcomes):
            ext = outcome.extraction
            preds_serialized.append(_serialize_extraction(ext))
            dups, sha_peers = dup_registry.check_and_register(doc_id, sha256, ext)
            src = outcome.source_text or (
                source_texts[idx] if idx < len(source_texts) else joined_text
            )
            ctx = ValidationContext(
                source_text=src,
                today=date.today(),
                duplicates=dups,
                low_ocr_pages=low_ocr_pages,
                unparsable_fields=outcome.nulls_from_parsing,
                llm_input_truncated=outcome.truncated or any_truncated,
                document_id=doc_id,
                document_mime_type=routed.kind.mime_type,
                document_filename=path.name,
                sha256_duplicates=sha_peers,
            )
            issues = validate_extraction(ext, ctx, settings)
            all_rules.extend(i.rule_code for i in issues)
            if needs_review(issues, ext=ext, settings=settings):
                any_needs_review = True

        elapsed = round(time.perf_counter() - started, 4)
        rec["duration_s"] = elapsed
        rec["sec_per_page"] = round(elapsed / max(1, rec["pages_count"]), 4)
        rec["predicted_invoices"] = preds_serialized
        rec["actual_validation_rules"] = sorted(set(all_rules))
        rec["final_status"] = (
            DocumentStatus.NEEDS_REVIEW.value
            if any_needs_review
            else DocumentStatus.COMPLETED.value
        )

    except DocumentProcessingError as exc:
        elapsed = round(time.perf_counter() - started, 4)
        rec["duration_s"] = elapsed
        rec["final_status"] = DocumentStatus.FAILED.value
        rec["error_code"] = exc.code.value
        rec["error_message"] = exc.as_error_text()
    except ExtractionFailedError as exc:
        elapsed = round(time.perf_counter() - started, 4)
        rec["duration_s"] = elapsed
        rec["final_status"] = DocumentStatus.FAILED.value
        rec["error_code"] = exc.code.value
        rec["error_message"] = f"{exc.code.value}: {exc.message}"
    except Exception as exc:  # noqa: BLE001
        elapsed = round(time.perf_counter() - started, 4)
        rec["duration_s"] = elapsed
        rec["final_status"] = DocumentStatus.FAILED.value
        rec["error_code"] = ErrorCode.INTERNAL_ERROR.value
        rec["error_message"] = f"{type(exc).__name__}: {exc}"

    # Score field errors & expected outcome for diagnostics
    status_ok = rec["final_status"] in entry["expected_statuses"]
    err_codes_exp = entry.get("expected_error_codes", [])
    err_ok = True if not err_codes_exp else (rec["error_code"] in err_codes_exp)
    rules_exp = set(entry.get("expected_validation_rules", []))
    rules_ok = rules_exp.issubset(set(rec["actual_validation_rules"]))
    rec["outcome_passed"] = bool(
        rec["upload_status"] == entry["expected_upload_status"]
        and status_ok
        and err_ok
        and rules_ok
    )

    if rec["predicted_invoices"] and entry.get("invoices"):
        exact_errs = 0
        missed_items = 0
        diffs: list[dict[str, Any]] = []
        for t_inv, p_inv in _match_truth_to_predicted(entry["invoices"], rec["predicted_invoices"]):
            for fname in FIELDS:
                tv = t_inv.get(fname)
                pv = p_inv.get(fname) if p_inv is not None else None
                if not field_match_exact(fname, tv, pv):
                    exact_errs += 1
                    diffs.append({"field": fname, "truth": tv, "pred": pv})
            _, _, fn = line_item_f1_counts(
                t_inv.get("line_items") or [],
                (p_inv.get("line_items") or []) if p_inv is not None else [],
            )
            missed_items += fn
        rec["field_exact_errors"] = exact_errs
        rec["line_item_missed"] = missed_items
        rec["field_diffs"] = diffs[:8]

    return rec


def _run_stress_direct(
    stress_entry: dict[str, Any],
    dataset_dir: Path,
    settings: Settings,
    provider: Any,
    dup_registry: _DuplicateRegistry,
) -> dict[str, Any]:
    """Measure throughput and peak memory on the 1,000-page PDF."""
    tracemalloc.start()
    started = time.perf_counter()
    try:
        rec = _evaluate_one_direct(stress_entry, dataset_dir, settings, provider, dup_registry)
    finally:
        elapsed = round(time.perf_counter() - started, 4)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports ru_maxrss in bytes; Linux reports KiB
    rss_mib = rss_raw / (1024 * 1024) if sys.platform == "darwin" else rss_raw / 1024
    pages = int(rec.get("pages_count") or stress_entry.get("expected_pages") or 0)
    truth_num = None
    if stress_entry.get("invoices"):
        truth_num = stress_entry["invoices"][0].get("invoice_number")
    pred_num = None
    if rec.get("predicted_invoices"):
        pred_num = rec["predicted_invoices"][0].get("invoice_number")

    return {
        "file": stress_entry["file"],
        "pages": pages,
        "elapsed_s": elapsed,
        "pages_per_second": round(pages / elapsed, 2) if elapsed > 0 else None,
        "peak_tracemalloc_mib": round(peak_bytes / (1024 * 1024), 2),
        "peak_rss_mib": round(rss_mib, 2),
        "final_status": rec.get("final_status"),
        "error_message": rec.get("error_message"),
        "invoice_matched": bool(
            truth_num and pred_num and norm_text(truth_num) == norm_text(pred_num)
        ),
    }


def _rss_self_mb() -> float:
    rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss_raw / (1024 * 1024) if sys.platform == "darwin" else rss_raw / 1024


def run_evaluation_direct(
    entries: list[dict[str, Any]],
    stress_entry: dict[str, Any] | None,
    dataset_dir: Path,
    *,
    concurrency: int = 2,
    min_interval_s: float = 0.0,
    max_rate_limit_retries: int = 3,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Evaluate core documents and optional stress PDF cleanly, returning full results dict."""
    resolved = settings or Settings(_env_file=REPO_ROOT / ".env")
    provider = build_provider(resolved)
    dup_registry = _DuplicateRegistry()
    pacer = _RequestPacer(min_interval_s) if min_interval_s > 0.0 else None

    sequential_cats = {"duplicate_baseline", "duplicate_copy"}
    seq_entries = [
        e for e in entries if e.get("category") in sequential_cats or e.get("wait_before_next")
    ]
    parallel_entries = [e for e in entries if e not in seq_entries]

    wall_start = time.perf_counter()
    results_by_file: dict[str, dict[str, Any]] = {}

    if concurrency <= 1:
        for e in parallel_entries:
            rec = _evaluate_one_direct(
                e,
                dataset_dir,
                resolved,
                provider,
                dup_registry,
                pacer=pacer,
                max_rate_limit_retries=max_rate_limit_retries,
            )
            results_by_file[e["file"]] = rec
            print(f"[eval] {e['file']:<28} status={rec['final_status']} ok={rec['outcome_passed']}")
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futs = {
                pool.submit(
                    _evaluate_one_direct,
                    e,
                    dataset_dir,
                    resolved,
                    provider,
                    dup_registry,
                    pacer=pacer,
                    max_rate_limit_retries=max_rate_limit_retries,
                ): e
                for e in parallel_entries
            }
            for fut in as_completed(futs):
                e = futs[fut]
                rec = fut.result()
                results_by_file[e["file"]] = rec
                print(
                    f"[eval] {e['file']:<28} status={rec['final_status']} "
                    f"ok={rec['outcome_passed']}"
                )

    for e in seq_entries:
        rec = _evaluate_one_direct(
            e,
            dataset_dir,
            resolved,
            provider,
            dup_registry,
            pacer=pacer,
            max_rate_limit_retries=max_rate_limit_retries,
        )
        results_by_file[e["file"]] = rec
        print(f"[eval] {e['file']:<28} status={rec['final_status']} ok={rec['outcome_passed']}")

    ordered_records = [results_by_file[e["file"]] for e in entries]

    stress_res: dict[str, Any] | None = None
    if stress_entry is not None:
        print(f"[eval] running stress test on {stress_entry['file']}...")
        stress_res = _run_stress_direct(stress_entry, dataset_dir, resolved, provider, dup_registry)
        print(
            f"[eval] stress: {stress_res['pages']} pages in {stress_res['elapsed_s']}s "
            f"({stress_res['pages_per_second']} pages/s, "
            f"peak heap={stress_res['peak_tracemalloc_mib']} MiB)"
        )

    wall_s = round(time.perf_counter() - wall_start, 2)
    meta = {
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": "direct",
        "dataset_dir": str(dataset_dir.relative_to(REPO_ROOT))
        if dataset_dir.is_relative_to(REPO_ROOT)
        else str(dataset_dir),
        "llm_provider": resolved.llm_provider,
        "llm_model": resolved.gemini_model,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "total_wall_seconds": wall_s,
        "process_peak_rss_mib": round(_rss_self_mb(), 2),
    }
    return compute_metrics(ordered_records, stress_res, metadata=meta)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=REPO_ROOT / "evaluation" / "dataset")
    parser.add_argument("--results", type=Path, default=REPO_ROOT / "evaluation" / "results.json")
    parser.add_argument("--report", type=Path, default=REPO_ROOT / "EVALUATION_REPORT.md")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--min-interval", type=float, default=2.5)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--skip-stress", action="store_true")
    parser.add_argument("--public-dataset", choices=("sroie", "cord"), default=None)
    parser.add_argument("--public-dir", type=Path, default=None)
    parser.add_argument("--public-limit", type=int, default=20)
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Re-generate EVALUATION_REPORT.md purely from existing results.json",
    )
    args = parser.parse_args()

    if args.render_only:
        payload = json.loads(args.results.read_text(encoding="utf-8"))
        args.report.write_text(render_report(payload), encoding="utf-8")
        print(f"Rendered {args.report} from {args.results}")
        return 0

    if args.public_dataset:
        if args.public_dir is None:
            raise SystemExit("--public-dir is required with --public-dataset")
        loader = load_sroie_subset if args.public_dataset == "sroie" else load_cord_subset
        core_entries = loader(args.public_dir, limit=args.public_limit)
        stress_entry = None
        dataset_root = args.public_dir
    else:
        gt_path = args.dataset / "ground_truth.json"
        if not gt_path.is_file():
            raise SystemExit(
                f"{gt_path} missing; run `python evaluation/generate_dataset.py` first"
            )
        manifest = json.loads(gt_path.read_text(encoding="utf-8"))
        docs = manifest["documents"]
        stress_entry = next((d for d in docs if d["category"] == "stress_pdf"), None)
        core_entries = [d for d in docs if d["category"] != "stress_pdf"]
        if args.limit is not None:
            core_entries = core_entries[: args.limit]
        if args.skip_stress:
            stress_entry = None
        dataset_root = args.dataset

    results = run_evaluation_direct(
        core_entries,
        stress_entry,
        dataset_root,
        concurrency=max(1, args.concurrency),
        min_interval_s=max(0.0, args.min_interval),
    )
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    args.report.write_text(render_report(results), encoding="utf-8")
    print(f"Wrote {args.results} and {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
