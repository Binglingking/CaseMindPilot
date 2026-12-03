"""Text chunking with overlap."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Chunk:
    text: str
    source: str
    index: int
    start: int = 0
    end: int = 0


def chunk_text(text: str, source: str, size: int = 800, overlap: int = 120) -> list[Chunk]:
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("分片长度应大于重叠长度")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks: list[Chunk] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            pivot = text.rfind("\n", start + max(size // 2, overlap), end)
            if pivot >= 0:
                end = pivot + 1
        excerpt = text[start:end]
        if body := excerpt.strip():
            left = start + len(excerpt) - len(excerpt.lstrip())
            chunks.append(Chunk(body, source, len(chunks), left, left + len(body)))
        if end == len(text):
            break
        start = end - overlap
    return chunks
