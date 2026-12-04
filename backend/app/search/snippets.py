"""Safe snippet extraction and query-term highlighting for search results."""

from __future__ import annotations

import html
import re

SENTINEL_START = "\x01"
SENTINEL_STOP = "\x02"
_TOKEN_RE = re.compile(r"[0-9A-Za-z_]{2,}")


def finalize_headline(
    raw_headline: str,
    *,
    start_tag: str = "<mark>",
    stop_tag: str = "</mark>",
) -> str:
    """Escape HTML in a sentinel-marked headline and swap in highlight tags.

    Escaping before substituting sentinels prevents raw HTML inside document
    text (such as ``<script>``) from surviving as unescaped markup.
    """
    escaped = html.escape(raw_headline, quote=False)
    return escaped.replace(SENTINEL_START, start_tag).replace(SENTINEL_STOP, stop_tag)


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _pick_window(text: str, spans: list[tuple[int, int]], max_chars: int) -> tuple[int, int]:
    """Choose a substring window of up to ``max_chars`` around the densest match cluster."""
    n = len(text)
    if n <= max_chars:
        return 0, n
    if not spans:
        cut = text.rfind(" ", 0, max_chars)
        return 0, cut if cut > max_chars // 2 else max_chars

    best_count = 0
    best_span_range = (spans[0][0], spans[0][1])
    for idx, (s_start, _) in enumerate(spans):
        count = 0
        last_end = s_start
        for _t_start, t_end in spans[idx:]:
            if t_end - s_start <= max_chars:
                count += 1
                last_end = t_end
            else:
                break
        if count > best_count:
            best_count = count
            best_span_range = (s_start, last_end)

    cluster_mid = (best_span_range[0] + best_span_range[1]) // 2
    win_start = max(0, cluster_mid - max_chars // 2)
    win_end = win_start + max_chars
    if win_end > n:
        win_end = n
        win_start = max(0, n - max_chars)

    if win_start > 0:
        next_space = text.find(" ", win_start)
        if next_space != -1 and next_space < best_span_range[0] and (next_space - win_start) < 24:
            win_start = next_space + 1
    if win_end < n:
        prev_space = text.rfind(" ", win_start, win_end)
        if prev_space != -1 and prev_space >= best_span_range[1] and (win_end - prev_space) < 24:
            win_end = prev_space
    return win_start, win_end


def highlight_snippet(
    text: str,
    query: str,
    *,
    max_chars: int = 240,
    start_tag: str = "<mark>",
    stop_tag: str = "</mark>",
) -> str:
    """Return a concise, HTML-safe highlighted excerpt from ``text`` for ``query``."""
    collapsed = " ".join(text.split())
    if not collapsed:
        return ""

    terms = sorted({m.group(0) for m in _TOKEN_RE.finditer(query)}, key=len, reverse=True)
    spans: list[tuple[int, int]] = []
    if terms:
        pattern = re.compile(
            r"\b(" + "|".join(re.escape(term) for term in terms) + r")\w*",
            re.IGNORECASE,
        )
        spans = [(m.start(), m.end()) for m in pattern.finditer(collapsed)]
    merged = _merge_spans(spans)

    win_start, win_end = _pick_window(collapsed, merged, max(max_chars, 20))
    window_spans = [
        (s - win_start, e - win_start)
        for s, e in merged
        if s >= win_start and e <= win_end
    ]

    window = collapsed[win_start:win_end]
    parts: list[str] = []
    cursor = 0
    for s, e in window_spans:
        if s > cursor:
            parts.append(window[cursor:s])
        parts.append(f"{SENTINEL_START}{window[s:e]}{SENTINEL_STOP}")
        cursor = e
    if cursor < len(window):
        parts.append(window[cursor:])

    prefix = "... " if win_start > 0 else ""
    suffix = " ..." if win_end < len(collapsed) else ""
    marked = f"{prefix}{''.join(parts)}{suffix}"
    return finalize_headline(marked, start_tag=start_tag, stop_tag=stop_tag)
