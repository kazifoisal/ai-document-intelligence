"""Seed the running system by uploading /samples strictly through the real /api/v1 HTTP API.

Never inserts directly into PostgreSQL. Usage:
    python scripts/seed.py [--samples samples] [--wait] [--include-large]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import REPO_ROOT, api_client, load_env, upload_document_v1, wait_for_document  # noqa: E402


def seed_samples(
    client: httpx.Client,
    samples_dir: Path,
    *,
    wait_all: bool = False,
    include_large: bool = False,
) -> list[dict[str, Any]]:
    """Upload every manifest entry through POST /api/v1/documents."""
    manifest_path = samples_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"{manifest_path} missing; run `make samples` first")

    documents = json.loads(manifest_path.read_text(encoding="utf-8"))["documents"]
    seeded: list[dict[str, Any]] = []

    for entry in documents:
        if entry.get("category") == "large_pdf" and not include_large:
            continue
        file_path = samples_dir / entry["file"]
        resp = upload_document_v1(client, file_path)
        body = resp.json()
        expected_http = int(entry.get("expect", {}).get("upload_status", 202))

        if resp.status_code == 202:
            job = body["jobs"][0]
            doc_id = str(job["document"]["id"])
            job_id = str(job["job_id"])
            print(f"{resp.status_code} {entry['file']:<32} -> doc={doc_id} job={job_id}")
            if wait_all or entry.get("wait_before_next"):
                final = wait_for_document(client, doc_id)
                print(f"    completed baseline status={final['status']}")
            seeded.append({"file": entry["file"], "document_id": doc_id, "job_id": job_id})
        else:
            code = body.get("code") or body.get("detail", {}).get("code", "error")
            marker = "expected" if resp.status_code == expected_http else "UNEXPECTED"
            print(f"{resp.status_code} {entry['file']:<32} -> {code} ({marker})")
            seeded.append({"file": entry["file"], "status_code": resp.status_code, "code": code})

    return seeded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=REPO_ROOT / "samples")
    parser.add_argument("--wait", action="store_true", help="wait for every uploaded job")
    parser.add_argument("--include-large", action="store_true", help="include large stress PDFs")
    args = parser.parse_args()

    with api_client(load_env()) as client:
        seed_samples(client, args.samples, wait_all=args.wait, include_large=args.include_large)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
