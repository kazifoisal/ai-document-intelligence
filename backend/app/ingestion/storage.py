"""Streamed, size-capped, hashed storage of uploads under ``UPLOAD_DIR``."""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import Settings
from app.domain.errors import DocumentProcessingError, ErrorCode
from app.ingestion.filenames import sanitize_filename
from app.pipelines.file_router import FileKind, detect_file_kind

_INCOMING_DIR = ".incoming"


@dataclass(frozen=True, slots=True)
class StoredUpload:
    """A validated upload persisted on disk."""

    path: Path
    original_filename: str
    size_bytes: int
    sha256: str
    kind: FileKind


def safe_child(base: Path, name: str) -> Path:
    """Join ``name`` under ``base`` and guarantee the result cannot escape ``base``."""
    base_resolved = base.resolve()
    candidate = (base_resolved / name).resolve()
    if candidate.parent != base_resolved:
        raise ValueError(f"path escapes upload directory: {name!r}")
    return candidate


def safe_unlink(stored_path: str | Path, upload_dir: Path) -> bool:
    """Delete ``stored_path`` only if it resolves strictly inside ``upload_dir``."""
    base_resolved = upload_dir.resolve()
    target = Path(stored_path).resolve()
    if target == base_resolved or not target.is_relative_to(base_resolved):
        return False
    target.unlink(missing_ok=True)
    return True


def store_upload(source: BinaryIO, raw_filename: str | None, settings: Settings) -> StoredUpload:
    """Copy ``source`` to disk in chunks, enforcing size limits and content-type validation.

    Memory use is bounded by ``UPLOAD_CHUNK_SIZE_BYTES``. The file is written to a
    temporary name first and only moved to its final UUID path once it passed every
    check, so rejected uploads never become visible.

    Raises:
        DocumentProcessingError: ``empty_file``, ``file_too_large`` or ``unsupported_file_type``.
    """
    upload_dir = settings.upload_dir
    incoming = upload_dir / _INCOMING_DIR
    incoming.mkdir(parents=True, exist_ok=True)
    tmp_path = safe_child(incoming, f"{uuid.uuid4().hex}.part")

    hasher = hashlib.sha256()
    size = 0
    try:
        with tmp_path.open("wb") as out:
            while chunk := source.read(settings.upload_chunk_size_bytes):
                size += len(chunk)
                if size > settings.max_upload_size_bytes:
                    raise DocumentProcessingError(
                        ErrorCode.FILE_TOO_LARGE,
                        f"file exceeds MAX_UPLOAD_SIZE_MB={settings.max_upload_size_mb}",
                    )
                hasher.update(chunk)
                out.write(chunk)
        if size == 0:
            raise DocumentProcessingError(ErrorCode.EMPTY_FILE, "uploaded file is empty")

        kind = detect_file_kind(tmp_path, settings.upload_sniff_bytes, settings=settings)
        if kind is None or kind.mime_type not in settings.allowed_mime_types_list:
            raise DocumentProcessingError(
                ErrorCode.UNSUPPORTED_FILE_TYPE,
                "file content is not a supported PDF, image (PNG/JPEG/TIFF) or spreadsheet "
                "(XLSX/XLS/CSV)",
            )

        final_path = safe_child(upload_dir, f"{uuid.uuid4().hex}.{kind.extension}")
        os.replace(tmp_path, final_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return StoredUpload(
        path=final_path,
        original_filename=sanitize_filename(raw_filename, settings.max_filename_length),
        size_bytes=size,
        sha256=hasher.hexdigest(),
        kind=kind,
    )
