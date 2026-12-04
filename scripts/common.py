"""Shared helpers for host-side scripts (seed, eval, smoke): .env loading and /api/v1 login."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
_LINE = re.compile(r'^\s*([A-Z0-9_]+)\s*=\s*"?(.*?)"?\s*$')
TERMINAL_STATUSES = frozenset({"completed", "needs_review", "failed"})


def load_env(path: Path = REPO_ROOT / ".env") -> dict[str, str]:
    """Parse KEY=VALUE lines from .env (process environment wins)."""
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                continue
            match = _LINE.match(line)
            if match:
                values[match.group(1)] = match.group(2)
    values.update({k: v for k, v in os.environ.items() if k.isupper()})
    return values


@contextmanager
def api_client(
    env: dict[str, str],
    timeout: float = 120.0,
    *,
    api_key: str | None = None,
) -> Iterator[httpx.Client]:
    """Yield an authenticated httpx.Client pointing at the running FastAPI service."""
    port = env.get("API_PORT", "8000")
    base = env.get("DOCINTEL_API_URL", f"http://localhost:{port}")
    explicit_key = api_key or env.get("DOCINTEL_API_KEY", "").strip()
    with httpx.Client(base_url=base, timeout=timeout) as client:
        if explicit_key:
            client.headers["X-API-Key"] = explicit_key
            yield client
            return

        resp = client.post(
            "/api/v1/auth/token",
            data={
                "username": env.get("AUTH_BOOTSTRAP_ADMIN_USERNAME", "admin"),
                "password": env.get("AUTH_BOOTSTRAP_ADMIN_PASSWORD", ""),
            },
        )
        if resp.status_code != 200:
            raise SystemExit(f"login failed ({resp.status_code}): {resp.text}")
        client.headers["Authorization"] = f"Bearer {resp.json()['access_token']}"
        yield client


def upload_document_v1(client: httpx.Client, path: Path) -> httpx.Response:
    """Upload a single document via ``POST /api/v1/documents``, backing off on HTTP 429."""
    while True:
        with path.open("rb") as handle:
            resp = client.post("/api/v1/documents", files=[("files", (path.name, handle))])
        if resp.status_code == 429:
            wait_s = max(1, int(resp.headers.get("Retry-After", "5")))
            time.sleep(wait_s)
            continue
        return resp


def wait_for_document(
    client: httpx.Client,
    doc_id: str,
    *,
    timeout_s: float = 180.0,
    poll_s: float = 1.0,
) -> dict[str, Any]:
    """Poll ``GET /api/v1/documents/{doc_id}`` until a terminal status is reached."""
    deadline = time.monotonic() + timeout_s
    while True:
        resp = client.get(f"/api/v1/documents/{doc_id}")
        if resp.status_code == 429:
            time.sleep(max(1, int(resp.headers.get("Retry-After", "2"))))
            continue
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()
        if payload.get("status") in TERMINAL_STATUSES:
            return payload
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Document {doc_id} remained in status {payload.get('status')!r} after {timeout_s}s"
            )
        time.sleep(poll_s)
