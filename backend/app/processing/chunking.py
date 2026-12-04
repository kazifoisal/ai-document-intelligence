"""Split page text into overlapping chunks that never cross page boundaries."""

from __future__ import annotations


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """Split ``text`` into chunks of at most ``size`` characters with ``overlap`` overlap.

    Chunk ends are moved back to the nearest whitespace (within the second half of
    the window) so words are not cut. Whitespace-only chunks are dropped.
    """
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("require size > 0 and 0 <= overlap < size")
    normalized = text.strip()
    if not normalized:
        return []
    chunks: list[str] = []
    start = 0
    length = len(normalized)
    while start < length:
        end = min(start + size, length)
        if end < length:
            split = normalized.rfind(" ", start + size // 2, end)
            newline = normalized.rfind("\n", start + size // 2, end)
            boundary = max(split, newline)
            if boundary > start:
                end = boundary
        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks
