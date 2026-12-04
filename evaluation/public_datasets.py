"""Optional adapters for loading small subsets of public receipt/invoice datasets (SROIE / CORD)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DOWNLOAD_INSTRUCTIONS = """\
Optional Public Dataset Subsets (SROIE / CORD)

1. SROIE 2019 (Scanned Receipts OCR and Information Extraction):
   - Download the ICDAR 2019 SROIE test/train archive (e.g., via Kaggle
     `urbikn/sroie-datasetv2` or ICDAR RRC portal).
   - Expected directory layout (either flat or split):
       <dir>/img/*.jpg  (or *.png)
       <dir>/entities/*.txt   # JSON: {"company": ..., "date": ..., "total": ...}
   - Run evaluation on the first 20 receipts:
       python evaluation/run_evaluation.py --public-dataset sroie --public-dir /path/to/sroie

2. CORD v2 (Consolidated Receipt Dataset for Post-OCR Parsing):
   - Export a small subset (e.g. 20 images + JSON annotations) via HuggingFace `datasets`:
       python -c "
       from datasets import load_dataset; from pathlib import Path; import json
       ds = load_dataset('naver-clova-ix/cord-v2', split='test[:20]')
       out = Path('evaluation/public/cord')
       (out / 'img').mkdir(parents=True, exist_ok=True)
       (out / 'json').mkdir(exist_ok=True)
       for i, row in enumerate(ds):
           row['image'].save(out/'img'/f'{i:03d}.png')
           (out/'json'/f'{i:03d}.json').write_text(row['ground_truth'])
       "
   - Run evaluation:
       python evaluation/run_evaluation.py --public-dataset cord --public-dir evaluation/public/cord
"""

_NUM_RE = re.compile(r"[-+]?\d[\d.,]*")


def _clean_money_str(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    match = _NUM_RE.search(text)
    if not match:
        return None
    token = match.group(0)
    return token.replace(",", ".") if "," in token and "." not in token else token.replace(",", "")


def _find_image(directory: Path, stem: str) -> Path | None:
    for folder in (directory / "img", directory / "images", directory):
        for ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
            candidate = folder / f"{stem}{ext}"
            if candidate.is_file():
                return candidate
    return None


def load_sroie_subset(directory: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Load up to ``limit`` SROIE entity files + paired images into evaluation manifest format."""
    if not directory.exists():
        raise FileNotFoundError(
            f"SROIE directory not found: {directory}\n\n{DOWNLOAD_INSTRUCTIONS}"
        )

    entity_dirs = [directory / "entities", directory / "key", directory]
    txt_files: list[Path] = []
    for folder in entity_dirs:
        if folder.is_dir():
            txt_files = sorted(folder.glob("*.txt")) or sorted(folder.glob("*.json"))
            if txt_files:
                break

    if not txt_files:
        raise FileNotFoundError(
            f"No SROIE .txt/.json annotations found under {directory}\n\n{DOWNLOAD_INSTRUCTIONS}"
        )

    entries: list[dict[str, Any]] = []
    for meta_path in txt_files:
        if len(entries) >= limit:
            break
        img_path = _find_image(directory, meta_path.stem)
        if img_path is None:
            continue
        raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        entries.append(
            {
                "file": str(img_path.relative_to(directory)),
                "category": "public_sroie",
                "variant": "sroie",
                "layout": None,
                "currency": None,
                "number_format": None,
                "date_format": None,
                "expected_upload_status": 202,
                "expected_statuses": ["completed", "needs_review"],
                "expected_error_codes": [],
                "expected_validation_rules": [],
                "is_bad_case": False,
                "bad_case_type": None,
                "wait_before_next": False,
                "expected_pages": 1,
                "ocr": True,
                "source_text": None,
                "invoices": [
                    {
                        "invoice_number": None,
                        "invoice_date": raw_meta.get("date"),
                        "supplier_name": raw_meta.get("company"),
                        "customer_name": None,
                        "subtotal": None,
                        "tax": None,
                        "total": _clean_money_str(raw_meta.get("total")),
                        "currency": None,
                        "line_items": [],
                    }
                ],
            }
        )
    return entries


def load_cord_subset(directory: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Load up to ``limit`` CORD v2 JSON annotations + paired images into manifest format."""
    if not directory.exists():
        raise FileNotFoundError(f"CORD directory not found: {directory}\n\n{DOWNLOAD_INSTRUCTIONS}")

    json_dirs = [directory / "json", directory / "annotations", directory]
    json_files: list[Path] = []
    for folder in json_dirs:
        if folder.is_dir():
            json_files = sorted(folder.glob("*.json"))
            if json_files:
                break

    if not json_files:
        raise FileNotFoundError(
            f"No CORD .json annotation files found under {directory}\n\n{DOWNLOAD_INSTRUCTIONS}"
        )

    entries: list[dict[str, Any]] = []
    for meta_path in json_files:
        if len(entries) >= limit:
            break
        img_path = _find_image(directory, meta_path.stem)
        if img_path is None:
            continue
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
        gt = payload.get("gt_parse", payload)
        menu = gt.get("menu", [])
        if isinstance(menu, dict):
            menu = [menu]
        line_items: list[dict[str, Any]] = []
        for item in menu if isinstance(menu, list) else []:
            if not isinstance(item, dict):
                continue
            line_items.append(
                {
                    "description": item.get("nm"),
                    "quantity": _clean_money_str(item.get("cnt")) or "1",
                    "unit_price": _clean_money_str(item.get("unitprice")),
                    "amount": _clean_money_str(item.get("price")),
                }
            )
        sub_block = gt.get("sub_total", {}) or {}
        total_block = gt.get("total", {}) or {}
        entries.append(
            {
                "file": str(img_path.relative_to(directory)),
                "category": "public_cord",
                "variant": "cord",
                "layout": None,
                "currency": None,
                "number_format": None,
                "date_format": None,
                "expected_upload_status": 202,
                "expected_statuses": ["completed", "needs_review"],
                "expected_error_codes": [],
                "expected_validation_rules": [],
                "is_bad_case": False,
                "bad_case_type": None,
                "wait_before_next": False,
                "expected_pages": 1,
                "ocr": True,
                "source_text": None,
                "invoices": [
                    {
                        "invoice_number": None,
                        "invoice_date": None,
                        "supplier_name": None,
                        "customer_name": None,
                        "subtotal": _clean_money_str(sub_block.get("subtotal_price")),
                        "tax": _clean_money_str(sub_block.get("tax_price")),
                        "total": _clean_money_str(total_block.get("total_price")),
                        "currency": None,
                        "line_items": line_items,
                    }
                ],
            }
        )
    return entries
