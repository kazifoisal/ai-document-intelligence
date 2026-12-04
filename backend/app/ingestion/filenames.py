"""Filename sanitization. The sanitized name is for display only; storage paths are UUIDs."""

from __future__ import annotations

import re
import unicodedata

_FALLBACK = "upload"
_UNSAFE = re.compile(r"[^\w.\- ()]+", re.UNICODE)
_REPEATS = re.compile(r"[_ ]{2,}")


def sanitize_filename(raw: str | None, max_length: int) -> str:
    """Return a safe, human-readable filename.

    - strips any directory component (``../../etc/passwd`` -> ``passwd``; both ``/`` and ``\\``),
    - NFKC-normalises and removes control/format characters (incl. RTL overrides),
    - replaces anything outside letters, digits, ``._-()`` and space with ``_``,
    - removes leading dots/spaces (no hidden files) and truncates, keeping the extension.
    """
    if not raw:
        return _FALLBACK
    name = raw.replace("\\", "/").split("/")[-1]
    name = unicodedata.normalize("NFKC", name)
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = _UNSAFE.sub("_", name)
    name = _REPEATS.sub("_", name).strip(" ._")
    if not name or set(name) <= {"."}:
        return _FALLBACK
    if len(name) > max_length:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 10 and stem:
            name = stem[: max_length - len(ext) - 1] + "." + ext
        else:
            name = name[:max_length]
    return name
