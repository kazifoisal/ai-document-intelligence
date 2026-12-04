"""Prove that changing 5 settings in `.env` alters live runtime behavior after restart.

Safely backs up `.env` in memory, runs a fresh Python probe process before editing `.env`,
modifies 5 configuration groups in `.env`, spawns a brand-new Python process ("restart") to
reload `Settings()` from `.env`, verifies behavioral differences on every setting, and always
restores `.env` byte-for-byte in a `finally` block.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = REPO_ROOT / ".env"
PYTHON_BIN = REPO_ROOT / "backend" / ".venv" / "bin" / "python"

_PROBE_SCRIPT = r"""
import io
import json
import sys
import tempfile
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "backend"))

from app.core.config import Settings
from app.domain.errors import DocumentProcessingError
from app.extraction.validation_rules import ValidationContext, validate_extraction
from app.ingestion.storage import store_upload
from app.repositories.embeddings import SearchHit
from app.repositories.inputs import ExtractionCreate
from app.search.hybrid import fuse

s = Settings()


def _confs(null_fields: set[str] | None = None) -> dict[str, dict[str, object]]:
    nulls = null_fields or set()
    base: dict[str, dict[str, object]] = {
        f: {
            "confidence": 0.0 if f in nulls else 0.95,
            "evidence": None,
            "reason": "absent in source" if f in nulls else None,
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
    base["line_items"] = {"confidence": 0.0, "evidence": None, "reason": "no line items"}
    return base


# 1. VALIDATION_AMOUNT_TOLERANCE (0.02 vs 5.00): 1.00 discrepancy on total
ext_tol = ExtractionCreate(
    invoice_number="INV-TOL-1",
    invoice_date=date(2026, 6, 1),
    supplier_name="ACME GmbH",
    customer_name="Globex Corp",
    subtotal=Decimal("100.00"),
    tax=Decimal("10.00"),
    total=Decimal("111.00"),
    currency="EUR",
    field_confidences=_confs(),
)
ctx_base = ValidationContext(
    source_text="INV-TOL-1 ACME GmbH Globex Corp 100.00 10.00 111.00",
    today=date(2026, 12, 4),
)
tol_rules = [i.rule_code for i in validate_extraction(ext_tol, ctx_base, s)]

# 2. VALIDATION_REQUIRED_FIELDS (adding customer_name makes missing customer_name fail)
ext_req = ExtractionCreate(
    invoice_number="INV-REQ-1",
    invoice_date=date(2026, 6, 1),
    supplier_name="ACME GmbH",
    customer_name=None,
    subtotal=Decimal("100.00"),
    tax=Decimal("10.00"),
    total=Decimal("110.00"),
    currency="EUR",
    field_confidences=_confs({"customer_name"}),
)
req_rules = [
    i.rule_code
    for i in validate_extraction(
        ext_req,
        ValidationContext(
            source_text="INV-REQ-1 ACME GmbH 100.00 10.00 110.00",
            today=date(2026, 12, 4),
        ),
        s,
    )
]

# 3. VALIDATION_TAX_RATE_MAX (0.35 vs 0.10): 19% VAT rate
ext_tax = ExtractionCreate(
    invoice_number="INV-TAX-1",
    invoice_date=date(2026, 6, 1),
    supplier_name="ACME GmbH",
    customer_name="Globex Corp",
    subtotal=Decimal("100.00"),
    tax=Decimal("19.00"),
    total=Decimal("119.00"),
    currency="EUR",
    field_confidences=_confs(),
)
tax_rules = [
    i.rule_code
    for i in validate_extraction(
        ext_tax,
        ValidationContext(
            source_text="INV-TAX-1 ACME GmbH Globex Corp 100.00 19.00 119.00",
            today=date(2026, 12, 4),
        ),
        s,
    )
]

# 4. SEARCH_SEMANTIC_WEIGHT / SEARCH_KEYWORD_WEIGHT (0.7/0.3 vs 0.1/0.9)
doc_sem = uuid.UUID("00000000-0000-0000-0000-000000000001")
doc_kw = uuid.UUID("00000000-0000-0000-0000-000000000002")
fused = fuse(
    [
        SearchHit(
            document_id=doc_sem, chunk_index=0, page_number=1, chunk_text="utility", score=0.9
        ),
        SearchHit(
            document_id=doc_kw, chunk_index=0, page_number=1, chunk_text="exact", score=0.5
        ),
    ],
    [
        SearchHit(
            document_id=doc_kw, chunk_index=0, page_number=1, chunk_text="exact", score=0.9
        ),
        SearchHit(
            document_id=doc_sem, chunk_index=0, page_number=1, chunk_text="utility", score=0.4
        ),
    ],
    s.search_semantic_weight,
    s.search_keyword_weight,
    2,
    rrf_k=s.search_rrf_k,
)
top_search_doc = str(fused[0].document_id) if fused else None

# 5. ALLOWED_MIME_TYPES (application/pdf allowed vs image/png only)
pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
with tempfile.TemporaryDirectory() as tmpdir:
    s_up = s.model_copy(update={"upload_dir": Path(tmpdir)})
    try:
        store_upload(io.BytesIO(pdf_bytes), "probe.pdf", s_up)
        pdf_upload_result = "accepted"
    except DocumentProcessingError as exc:
        pdf_upload_result = exc.code.value

print(json.dumps({
    "settings": {
        "validation_amount_tolerance": str(s.validation_amount_tolerance),
        "validation_required_fields": s.validation_required_fields,
        "validation_tax_rate_max": str(s.validation_tax_rate_max),
        "search_semantic_weight": s.search_semantic_weight,
        "search_keyword_weight": s.search_keyword_weight,
        "allowed_mime_types": s.allowed_mime_types,
    },
    "tol_rules": tol_rules,
    "req_rules": req_rules,
    "tax_rules": tax_rules,
    "top_search_doc": top_search_doc,
    "pdf_upload_result": pdf_upload_result,
}))
"""


def _upsert_env_vars(env_text: str, updates: dict[str, str]) -> str:
    lines = env_text.splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")
    return "\n".join(out) + ("\n" if env_text.endswith("\n") or out else "")


def _run_probe() -> dict[str, Any]:
    # Strip pre-set overrides in parent env so subprocess reads directly from .env
    clean_env = {k: v for k, v in os.environ.items() if k not in {
        "VALIDATION_AMOUNT_TOLERANCE",
        "VALIDATION_REQUIRED_FIELDS",
        "VALIDATION_TAX_RATE_MAX",
        "SEARCH_SEMANTIC_WEIGHT",
        "SEARCH_KEYWORD_WEIGHT",
        "ALLOWED_MIME_TYPES",
    }}
    proc = subprocess.run(
        [str(PYTHON_BIN), "-c", _PROBE_SCRIPT],
        cwd=REPO_ROOT,
        env=clean_env,
        capture_output=True,
        text=True,
        check=True,
    )
    payload: dict[str, Any] = json.loads(proc.stdout.strip().splitlines()[-1])
    return payload


def main() -> int:
    """Modify 5 .env settings, prove behavior changed after restart, and restore .env."""
    env_existed = ENV_PATH.exists()
    original_text = ENV_PATH.read_text(encoding="utf-8") if env_existed else None
    source_seed = (
        original_text
        if original_text is not None
        else (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    )

    # Strip any existing overrides for the 5 target keys to establish known baseline in .env first
    overrides = {
        "VALIDATION_AMOUNT_TOLERANCE": "5.00",
        "VALIDATION_REQUIRED_FIELDS": (
            '"invoice_number,invoice_date,supplier_name,total,customer_name"'
        ),
        "VALIDATION_TAX_RATE_MAX": "0.10",
        "SEARCH_SEMANTIC_WEIGHT": "0.1",
        "SEARCH_KEYWORD_WEIGHT": "0.9",
        "ALLOWED_MIME_TYPES": '"image/png"',
    }

    try:
        if not env_existed:
            ENV_PATH.write_text(source_seed, encoding="utf-8")
        before = _run_probe()

        # Verify line ending / content mutation on .env
        updated_text = _upsert_env_vars(source_seed, overrides)
        assert re.search(r"^VALIDATION_AMOUNT_TOLERANCE=5\.00$", updated_text, re.MULTILINE)
        ENV_PATH.write_text(updated_text, encoding="utf-8")

        after = _run_probe()
    finally:
        if env_existed and original_text is not None:
            ENV_PATH.write_text(original_text, encoding="utf-8")
        elif not env_existed and ENV_PATH.exists():
            ENV_PATH.unlink()

    bs = before["settings"]
    as_ = after["settings"]
    checks = [
        (
            "1. VALIDATION_AMOUNT_TOLERANCE",
            f"tol={bs['validation_amount_tolerance']} -> rules={before['tol_rules']}",
            f"tol={as_['validation_amount_tolerance']} -> rules={after['tol_rules']}",
            "TOTAL_MISMATCH" in before["tol_rules"] and "TOTAL_MISMATCH" not in after["tol_rules"],
        ),
        (
            "2. VALIDATION_REQUIRED_FIELDS",
            f"fields={bs['validation_required_fields']} -> rules={before['req_rules']}",
            f"fields={as_['validation_required_fields']} -> rules={after['req_rules']}",
            "MISSING_REQUIRED_FIELD" not in before["req_rules"]
            and "MISSING_REQUIRED_FIELD" in after["req_rules"],
        ),
        (
            "3. VALIDATION_TAX_RATE_MAX",
            f"max={bs['validation_tax_rate_max']} -> rules={before['tax_rules']}",
            f"max={as_['validation_tax_rate_max']} -> rules={after['tax_rules']}",
            "TAX_RATE_SUSPICIOUS" not in before["tax_rules"]
            and "TAX_RATE_SUSPICIOUS" in after["tax_rules"],
        ),
        (
            "4. SEARCH_SEMANTIC_WEIGHT / SEARCH_KEYWORD_WEIGHT",
            f"weights=({bs['search_semantic_weight']}, {bs['search_keyword_weight']}) "
            f"-> top={before['top_search_doc']}",
            f"weights=({as_['search_semantic_weight']}, {as_['search_keyword_weight']}) "
            f"-> top={after['top_search_doc']}",
            before["top_search_doc"] == "00000000-0000-0000-0000-000000000001"
            and after["top_search_doc"] == "00000000-0000-0000-0000-000000000002",
        ),
        (
            "5. ALLOWED_MIME_TYPES",
            f"mimes=... -> pdf_upload={before['pdf_upload_result']}",
            f"mimes={as_['allowed_mime_types']} -> pdf_upload={after['pdf_upload_result']}",
            before["pdf_upload_result"] == "accepted"
            and after["pdf_upload_result"] == "unsupported_file_type",
        ),
    ]

    all_ok = True
    for label, b_msg, a_msg, passed in checks:
        status_str = "PASS" if passed else "FAIL"
        print(f"[{status_str}] {label}")
        print(f"       before (.env baseline): {b_msg}")
        print(f"       after  (.env updated):  {a_msg}")
        all_ok = all_ok and passed

    if env_existed and original_text is not None:
        assert ENV_PATH.read_text(encoding="utf-8") == original_text, ".env restoration mismatch"
        print("[PASS] .env restored identically byte-for-byte.")

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
