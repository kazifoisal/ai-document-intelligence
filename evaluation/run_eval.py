"""End-to-end evaluation against the RUNNING system (real API, queue, OCR, embeddings, LLM).

Usage: python evaluation/run_eval.py [--corpus samples/synthetic] [--skip-large]

Documents are uploaded one at a time and awaited, so per-document latency is not
distorted by queueing and duplicate detection is deterministic. Every number in the
report is computed from responses of this run; metrics with no data are reported as
"n/a" with the reason, never estimated.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from rapidfuzz.distance import Levenshtein

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import REPO_ROOT, api_client, load_env  # noqa: E402

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name",
          "subtotal", "tax", "total", "currency"]
MONEY_FIELDS = {"subtotal", "tax", "total"}
TERMINAL = {"completed", "needs_review", "failed"}


def norm_text(value: str | None) -> str | None:
    return None if value is None else " ".join(value.split()).casefold()


def field_equal(name: str, truth: Any, predicted: Any) -> bool:
    if truth is None or predicted is None:
        return truth is None and predicted is None
    if name in MONEY_FIELDS:
        try:
            return Decimal(str(truth)) == Decimal(str(predicted))
        except InvalidOperation:
            return False
    if name == "invoice_date":
        return date.fromisoformat(str(truth)) == date.fromisoformat(str(predicted))
    return norm_text(str(truth)) == norm_text(str(predicted))


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 1)


def summarize(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "max": None}
    return {"n": len(values), "mean": round(statistics.fmean(values), 1),
            "p50": percentile(values, 0.5), "p95": percentile(values, 0.95), "max": round(max(values), 1)}


def _get(client: Any, url: str, **kwargs: Any) -> Any:
    """GET with honest 429 Retry-After handling against the API's real rate limiter."""
    while True:
        resp = client.get(url, **kwargs)
        if resp.status_code == 429:
            wait_s = int(resp.headers.get("Retry-After", "5"))
            print(f"429 rate-limited on GET {url}; waiting {wait_s}s...")
            time.sleep(wait_s)
            continue
        return resp


def run_document(client: Any, corpus: Path, doc: dict[str, Any], poll: float, timeout: float) -> dict[str, Any]:
    expect = doc["expect"]
    result: dict[str, Any] = {"file": doc["file"], "category": doc["category"]}
    started = time.perf_counter()
    while True:
        with (corpus / doc["file"]).open("rb") as handle:
            resp = client.post("/documents", files={"file": (doc["file"], handle)})
        if resp.status_code == 429:
            wait_s = int(resp.headers.get("Retry-After", "5"))
            print(f"429 rate-limited; waiting {wait_s}s before uploading {doc['file']}...")
            time.sleep(wait_s)
            started = time.perf_counter()
            continue
        break
    result["upload_status"] = resp.status_code
    result["upload_ok"] = resp.status_code == expect["upload_status"]
    if resp.status_code != 202:
        err_body = resp.json()
        result["error_code"] = err_body.get("code") or err_body.get("detail", {}).get("code")
        result["error_code_ok"] = expect["error_code"] in (None, result["error_code"])
        return result

    doc_id = resp.json()["document"]["id"]
    result["document_id"] = doc_id
    status = "queued"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = _get(client, f"/documents/{doc_id}").json()["status"]
        if status in TERMINAL:
            break
        time.sleep(poll)
    result["end_to_end_s"] = round(time.perf_counter() - started, 2)
    document = _get(client, f"/documents/{doc_id}").json()
    result["final_status"] = status
    result["timed_out"] = status not in TERMINAL
    result["status_ok"] = status in expect["final_status"]
    result["error_message"] = document.get("error_message")
    code = (document.get("error_message") or "").split(":", 1)[0] or None
    result["error_code"] = code
    if expect["error_code"]:
        result["error_code_ok"] = code in expect["error_code"].split("|")

    history = _get(client, f"/documents/{doc_id}/history").json()
    result["stages"] = [
        {"stage": h["stage"], "attempt": h["attempt"], "status": h["status"], "duration_ms": h["duration_ms"],
         "details": {k: h["details"].get(k) for k in ("model", "ocr_pages", "pages", "input_tokens",
                                                      "output_tokens", "input_truncated") if k in h["details"]}}
        for h in history
    ]
    latest = _get(client, f"/documents/{doc_id}/extractions/latest")
    result["extraction"] = latest.json() if latest.status_code == 200 else None
    if result["extraction"]:
        result["extraction"].pop("raw_llm_prompt", None)
        result["extraction"].pop("raw_llm_output", None)
    issues = _get(client, f"/documents/{doc_id}/validation-issues").json()
    result["rule_codes"] = sorted({i["rule_code"] for i in issues})
    if expect["ocr"] and expect["source_text"]:
        pages = _get(client, f"/documents/{doc_id}/pages", params={"limit": 1}).json()
        if pages:
            truth = " ".join(expect["source_text"].split())
            hyp = " ".join(pages[0]["extracted_text"].split())
            result["ocr_cer"] = round(Levenshtein.distance(truth, hyp) / max(1, len(truth)), 4)
    return result


def compute_metrics(results: list[dict[str, Any]], manifest: dict[str, Any], cutoff: float) -> dict[str, Any]:
    expect_by_file = {d["file"]: d["expect"] for d in manifest["documents"]}
    metrics: dict[str, Any] = {}
    metrics["documents"] = len(results)
    metrics["upload_outcome_correct"] = sum(r["upload_ok"] for r in results)
    processed = [r for r in results if "final_status" in r]
    metrics["status_correct"] = f"{sum(r['status_ok'] for r in processed)}/{len(processed)}"
    with_code = [r for r in results if "error_code_ok" in r]
    metrics["failure_reason_correct"] = f"{sum(r['error_code_ok'] for r in with_code)}/{len(with_code)}"
    metrics["status_counts"] = {s: sum(1 for r in processed if r["final_status"] == s)
                                for s in sorted({r["final_status"] for r in processed})}

    # Field-level extraction quality (only where an extraction exists and truth is defined).
    per_field: dict[str, dict[str, int]] = {f: {"correct": 0, "wrong": 0, "missed": 0,
                                                 "hallucinated": 0, "correct_null": 0} for f in FIELDS}
    calib = {"high": [0, 0], "low": [0, 0]}  # [correct, total] for non-null predictions
    extracted = [r for r in processed if r.get("extraction") and expect_by_file[r["file"]]["fields"]]
    for r in extracted:
        truth = expect_by_file[r["file"]]["fields"]
        ext = r["extraction"]
        for f in FIELDS:
            t, p = truth.get(f), ext.get(f)
            ok = field_equal(f, t, p)
            bucket = per_field[f]
            if t is None and p is None:
                bucket["correct_null"] += 1
            elif t is None:
                bucket["hallucinated"] += 1
            elif p is None:
                bucket["missed"] += 1
            elif ok:
                bucket["correct"] += 1
            else:
                bucket["wrong"] += 1
            if p is not None:
                conf = float(ext["field_confidences"].get(f, {}).get("confidence", 0.0))
                key = "high" if conf >= cutoff else "low"
                calib[key][0] += int(ok)
                calib[key][1] += 1
    if extracted:
        field_acc = {}
        for f, b in per_field.items():
            total = sum(b.values())
            field_acc[f] = {**b, "accuracy": round((b["correct"] + b["correct_null"]) / total, 4) if total else None}
        null_slots = sum(b["hallucinated"] + b["correct_null"] for b in per_field.values())
        all_slots = sum(sum(b.values()) for b in per_field.values())
        metrics["extraction"] = {
            "documents_with_extraction": len(extracted),
            "field_accuracy": field_acc,
            "overall_field_accuracy": round(
                sum(b["correct"] + b["correct_null"] for b in per_field.values()) / all_slots, 4),
            "hallucination_rate_on_absent_fields": (
                round(sum(b["hallucinated"] for b in per_field.values()) / null_slots, 4)
                if null_slots else "n/a (no absent fields in extracted documents)"),
            "confidence_calibration": {
                f"conf>={cutoff}": f"{calib['high'][0]}/{calib['high'][1]} correct",
                f"conf<{cutoff}": f"{calib['low'][0]}/{calib['low'][1]} correct",
            },
        }
    else:
        reasons = sorted({(r.get("error_code") or "unknown") for r in processed if not r.get("extraction")})
        metrics["extraction"] = f"n/a: no document produced an extraction (failure codes: {reasons})"

    # Validation rule detection.
    expected_hits = [(r, rule) for r in processed for rule in expect_by_file[r["file"]]["expected_rules"]]
    metrics["expected_rules_detected"] = (
        f"{sum(rule in r['rule_codes'] for r, rule in expected_hits)}/{len(expected_hits)}"
        if expected_hits else "n/a")
    clean = [r for r in extracted if not expect_by_file[r["file"]]["expected_rules"]]
    metrics["clean_docs_flagged_needs_review"] = f"{sum(r['final_status'] == 'needs_review' for r in clean)}/{len(clean)}"
    metrics["rule_codes_on_clean_docs"] = sorted({c for r in clean for c in r["rule_codes"]})

    cers = [r["ocr_cer"] for r in processed if "ocr_cer" in r]
    metrics["ocr_cer"] = summarize(cers) if cers else "n/a"

    stage_ms: dict[str, list[float]] = {}
    for r in processed:
        if r["category"] == "large_pdf":
            continue
        for s in r.get("stages", []):
            if s["duration_ms"] is not None:
                stage_ms.setdefault(s["stage"], []).append(float(s["duration_ms"]))
    metrics["stage_duration_ms_excluding_large_pdf"] = {k: summarize(v) for k, v in sorted(stage_ms.items())}
    e2e = [r["end_to_end_s"] for r in processed if r["category"] != "large_pdf"]
    metrics["end_to_end_seconds_excluding_large_pdf"] = summarize(e2e)
    large = next((r for r in processed if r["category"] == "large_pdf"), None)
    if large:
        metrics["large_pdf"] = {"status": large["final_status"], "end_to_end_s": large["end_to_end_s"],
                                "stages": {s["stage"]: s["duration_ms"] for s in large["stages"]}}
    llm_models = sorted({s["details"].get("model") for r in processed for s in r.get("stages", [])
                         if s["stage"] == "llm_extraction" and s["details"].get("model")})
    metrics["llm_models_used"] = llm_models
    return metrics


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              cwd=REPO_ROOT, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "not a git repository"


def to_markdown(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines = [
        "# Evaluation Report",
        "",
        f"- Run at: {report['run_at']}  ",
        f"- Corpus: `{report['corpus']}` — **SYNTHETIC** documents (generated, fictional data); "
        "numbers below describe this corpus only and are not a claim about real-world accuracy.  ",
        f"- Commit: `{report['commit']}`  ",
        f"- LLM model(s): {', '.join(m['llm_models_used']) or 'none reached'}  ",
        f"- Host: {report['host']}",
        "",
        "## Pipeline outcomes",
        "",
        f"- Upload outcome as expected: {m['upload_outcome_correct']}/{m['documents']}",
        f"- Final status as expected: {m['status_correct']}",
        f"- Failure reason as expected: {m['failure_reason_correct']}",
        f"- Status counts: {m['status_counts']}",
        "",
        "## Extraction quality",
        "",
    ]
    ext = m["extraction"]
    if isinstance(ext, str):
        lines.append(ext)
    else:
        lines += [
            f"- Documents with an extraction: {ext['documents_with_extraction']}",
            f"- Overall field accuracy (incl. correct nulls): {ext['overall_field_accuracy']}",
            f"- Hallucination rate on intentionally absent fields: {ext['hallucination_rate_on_absent_fields']}",
            f"- Confidence calibration: {ext['confidence_calibration']}",
            "",
            "| Field | Correct | Wrong | Missed | Hallucinated | Correct null | Accuracy |",
            "|---|---|---|---|---|---|---|",
        ]
        for f, b in ext["field_accuracy"].items():
            lines.append(f"| {f} | {b['correct']} | {b['wrong']} | {b['missed']} | {b['hallucinated']} | "
                         f"{b['correct_null']} | {b['accuracy']} |")
    lines += [
        "",
        "## Validation & OCR",
        "",
        f"- Expected rules detected: {m['expected_rules_detected']}",
        f"- Clean documents flagged needs_review: {m['clean_docs_flagged_needs_review']} "
        f"(rule codes seen: {m['rule_codes_on_clean_docs']})",
        f"- OCR character error rate (page 1 vs rendered text): {m['ocr_cer']}",
        "",
        "## Latency (this machine, documents processed one at a time)",
        "",
        f"- End-to-end seconds (excl. 1000-page PDF): {m['end_to_end_seconds_excluding_large_pdf']}",
        "",
        "| Stage | n | mean ms | p50 | p95 | max |",
        "|---|---|---|---|---|---|",
    ]
    for stage, s in m["stage_duration_ms_excluding_large_pdf"].items():
        lines.append(f"| {stage} | {s['n']} | {s['mean']} | {s['p50']} | {s['p95']} | {s['max']} |")
    if "large_pdf" in m:
        lines += ["", f"- 1000-page PDF: {m['large_pdf']}"]
    lines += ["", "## Per-document results", "", "| File | Upload | Status | Error code | Rules | e2e s |",
              "|---|---|---|---|---|---|"]
    for r in report["results"]:
        lines.append(f"| {r['file']} | {r['upload_status']} | {r.get('final_status', '-')} | "
                     f"{r.get('error_code') or '-'} | {', '.join(r.get('rule_codes', [])) or '-'} | "
                     f"{r.get('end_to_end_s', '-')} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=REPO_ROOT / "samples" / "synthetic")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "evaluation" / "reports")
    parser.add_argument("--skip-large", action="store_true")
    args = parser.parse_args()

    env = load_env()
    manifest = json.loads((args.corpus / "ground_truth.json").read_text())
    poll = float(env.get("EVAL_POLL_INTERVAL_SECONDS", "2"))
    timeout = float(env.get("EVAL_DOCUMENT_TIMEOUT_SECONDS", "900"))
    cutoff = float(env.get("EXTRACTION_CONFIDENCE_CUTOFF", "0.70"))

    results = []
    with api_client(env) as client:
        for doc in manifest["documents"]:
            if args.skip_large and doc["category"] == "large_pdf":
                continue
            result = run_document(client, args.corpus, doc, poll, timeout)
            print(f"{doc['file']:<34} upload={result['upload_status']} status={result.get('final_status', '-'):<13}"
                  f" e2e={result.get('end_to_end_s', '-')}s rules={result.get('rule_codes', [])}")
            results.append(result)

    report = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "corpus": str(args.corpus.relative_to(REPO_ROOT)),
        "commit": git_commit(),
        "host": f"{platform.system()} {platform.machine()}",
        "metrics": compute_metrics(results, manifest, cutoff),
        "results": results,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (args.out / f"eval_{stamp}.json").write_text(json.dumps(report, indent=2, default=str))
    (args.out / f"eval_{stamp}.md").write_text(to_markdown(report))
    print(f"\nreport: {args.out / f'eval_{stamp}.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
