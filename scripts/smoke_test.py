"""Upload all /samples via POST /api/v1/documents, await completion, and print PASS/FAIL table."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import REPO_ROOT, api_client, load_env, upload_document_v1, wait_for_document  # noqa: E402


@dataclass(frozen=True)
class SampleCheckResult:
    file: str
    document_id: str | None
    expected_summary: str
    actual_summary: str
    passed: bool
    reason: str = ""


def _summarize_expectation(expect: dict[str, Any]) -> str:
    statuses = "/".join(expect.get("statuses", []))
    parts = [f"http={expect.get('upload_status', 202)}", f"status={statuses}"]
    if expect.get("rules"):
        parts.append(f"rules={','.join(expect['rules'])}")
    if expect.get("error_prefix"):
        parts.append(f"err={expect['error_prefix']}*")
    if expect.get("page_count") is not None:
        parts.append(f"pages={expect['page_count']}")
    return " ".join(parts)


def evaluate_sample(
    entry: dict[str, Any],
    *,
    upload_status: int,
    doc_payload: dict[str, Any] | None,
    result_payload: dict[str, Any] | None,
    error_note: str | None = None,
    duplicate_of: Sequence[str] = (),
) -> SampleCheckResult:
    """Compare actual API upload/worker results against manifest expectations."""
    filename = str(entry["file"])
    expect = entry.get("expect", {})
    expected_summary = _summarize_expectation(expect)
    doc_id = str(doc_payload["id"]) if doc_payload and "id" in doc_payload else None

    if error_note:
        return SampleCheckResult(
            file=filename,
            document_id=doc_id,
            expected_summary=expected_summary,
            actual_summary=f"http={upload_status} error={error_note}",
            passed=False,
            reason=error_note,
        )

    failures: list[str] = []
    expected_http = int(expect.get("upload_status", 202))
    if upload_status != expected_http:
        failures.append(f"upload HTTP {upload_status} != {expected_http}")

    actual_status = str((doc_payload or {}).get("status", "unknown"))
    actual_pages = (doc_payload or {}).get("page_count")
    actual_err = str((doc_payload or {}).get("error_message") or "")
    issues = (result_payload or {}).get("validation_issues", [])
    actual_rules = sorted({str(i["rule_code"]) for i in issues if i.get("rule_code")})

    expected_statuses = [str(s) for s in expect.get("statuses", [])]
    allowed_statuses = expected_statuses
    if allowed_statuses and actual_status not in allowed_statuses:
        if (
            duplicate_of
            and "completed" in expected_statuses
            and "DUPLICATE_INVOICE" in actual_rules
        ):
            failures.append(
                f"status {actual_status!r} != {allowed_statuses} "
                "(prior seeded copy in DB; run 'make reset-db' before 'make smoke-test')"
            )
        else:
            failures.append(f"status {actual_status!r} not in {allowed_statuses}")

    expected_prefix = expect.get("error_prefix")
    if expected_prefix and not actual_err.startswith(str(expected_prefix)):
        failures.append(f"error_message {actual_err!r} missing prefix {expected_prefix!r}")

    for rule in expect.get("rules", []):
        if str(rule) not in actual_rules:
            failures.append(f"missing expected rule {rule}")

    expected_pages = expect.get("page_count")
    if expected_pages is not None and actual_pages != expected_pages:
        failures.append(f"page_count {actual_pages} != {expected_pages}")

    actual_parts = [f"http={upload_status}", f"status={actual_status}"]
    if actual_rules:
        actual_parts.append(f"rules={','.join(actual_rules)}")
    if actual_err:
        actual_parts.append(f"err={actual_err.split(':', 1)[0]}:")
    if actual_pages is not None:
        actual_parts.append(f"pages={actual_pages}")

    return SampleCheckResult(
        file=filename,
        document_id=doc_id,
        expected_summary=expected_summary,
        actual_summary=" ".join(actual_parts),
        passed=not failures,
        reason="; ".join(failures),
    )


def format_results_table(rows: Sequence[SampleCheckResult]) -> str:
    """Format an aligned ASCII table showing File, Expected, Actual, and PASS/FAIL."""
    headers = ("File", "Expected", "Actual", "Result")
    table_rows = [
        (
            r.file,
            r.expected_summary,
            r.actual_summary,
            "PASS" if r.passed else f"FAIL ({r.reason})",
        )
        for r in rows
    ]
    widths = [
        max(len(headers[col]), *(len(row[col]) for row in table_rows))
        if table_rows
        else len(headers[col])
        for col in range(4)
    ]
    sep = "-+-".join("-" * w for w in widths)
    lines = [
        " | ".join(headers[i].ljust(widths[i]) for i in range(4)),
        sep,
    ]
    for row in table_rows:
        lines.append(" | ".join(row[i].ljust(widths[i]) for i in range(4)))
    passed_count = sum(1 for r in rows if r.passed)
    lines.append(sep)
    lines.append(f"Smoke Summary: {passed_count}/{len(rows)} PASSED")
    return "\n".join(lines)


def run_smoke_suite(
    client: httpx.Client,
    samples_dir: Path,
    *,
    timeout_s: float = 180.0,
    keep: bool = False,
) -> tuple[list[SampleCheckResult], bool]:
    """Upload every file in samples/manifest.json, wait for completion, and verify expectations."""
    manifest_path = samples_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"{manifest_path} missing; run `make samples` first")

    entries = json.loads(manifest_path.read_text(encoding="utf-8"))["documents"]
    uploaded: list[tuple[dict[str, Any], int, dict[str, Any] | None, str | None, list[str]]] = []
    created_ids: list[str] = []

    try:
        for entry in entries:
            file_path = samples_dir / entry["file"]
            resp = upload_document_v1(client, file_path)
            doc_id: str | None = None
            doc_payload: dict[str, Any] | None = None
            err_note: str | None = None
            dup_ids: list[str] = []

            if resp.status_code == 202:
                job = resp.json()["jobs"][0]
                doc_id = str(job["document"]["id"])
                dup_ids = [str(x) for x in job.get("duplicate_of") or []]
                created_ids.append(doc_id)
                if entry.get("wait_before_next"):
                    try:
                        doc_payload = wait_for_document(client, doc_id, timeout_s=timeout_s)
                    except Exception as exc:  # noqa: BLE001
                        err_note = str(exc)
            elif resp.status_code != int(entry.get("expect", {}).get("upload_status", 202)):
                err_note = f"unexpected HTTP {resp.status_code}: {resp.text[:200]}"

            uploaded.append(
                (entry, resp.status_code, doc_payload, doc_id if doc_id else err_note, dup_ids)
            )

        results: list[SampleCheckResult] = []
        for entry, up_status, already_doc, id_or_err, dup_ids in uploaded:
            if up_status != 202:
                results.append(
                    evaluate_sample(
                        entry,
                        upload_status=up_status,
                        doc_payload=None,
                        result_payload=None,
                        error_note=id_or_err,
                        duplicate_of=dup_ids,
                    )
                )
                continue

            doc_id = str(id_or_err)
            if already_doc is not None:
                doc_payload = already_doc
            else:
                try:
                    doc_payload = wait_for_document(client, doc_id, timeout_s=timeout_s)
                except Exception as exc:  # noqa: BLE001
                    results.append(
                        evaluate_sample(
                            entry,
                            upload_status=up_status,
                            doc_payload={"id": doc_id},
                            result_payload=None,
                            error_note=str(exc),
                            duplicate_of=dup_ids,
                        )
                    )
                    continue

            res_resp = client.get(f"/api/v1/documents/{doc_id}/result")
            res_payload = res_resp.json() if res_resp.status_code == 200 else None
            results.append(
                evaluate_sample(
                    entry,
                    upload_status=up_status,
                    doc_payload=doc_payload,
                    result_payload=res_payload,
                    duplicate_of=dup_ids,
                )
            )
    finally:
        if not keep:
            for doc_id in created_ids:
                with suppress(Exception):
                    client.delete(f"/api/v1/documents/{doc_id}")

    return results, all(r.passed for r in results)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=REPO_ROOT / "samples")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--keep", action="store_true", help="do not delete smoke-test uploads")
    args = parser.parse_args()

    with api_client(load_env()) as client:
        rows, ok = run_smoke_suite(client, args.samples, timeout_s=args.timeout, keep=args.keep)
    print(format_results_table(rows))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
