"""Нарезка текста на фрагменты с перекрытием и номером страницы."""

from __future__ import annotations

from dataclasses import dataclass

from audit_rag.textutil import detect_page

CHUNK_SIZE = 700
CHUNK_OVERLAP = 120


@dataclass(frozen=True)
class TextChunk:
    position: int
    content: str
    page: int | None


def split_pages(text: str) -> list[tuple[int | None, str]]:
    lines = text.splitlines(keepends=True)
    pages: list[tuple[int | None, str]] = []
    current_page: int | None = None
    buf: list[str] = []
    for line in lines:
        page = detect_page(line)
        if page is not None and buf:
            pages.append((current_page, "".join(buf).strip()))
            buf = [line]
            current_page = page
            continue
        if page is not None:
            current_page = page
        buf.append(line)
    if buf:
        pages.append((current_page, "".join(buf).strip()))
    return [(page, body) for page, body in pages if body]


def chunk_text(text: str) -> list[TextChunk]:
    chunks: list[TextChunk] = []
    position = 0
    for page, body in split_pages(text) or [(None, text)]:
        start = 0
        while start < len(body):
            end = min(len(body), start + CHUNK_SIZE)
            piece = body[start:end].strip()
            if piece:
                chunks.append(TextChunk(position=position, content=piece, page=page))
                position += 1
            if end >= len(body):
                break
            start = max(end - CHUNK_OVERLAP, start + 1)
    if not chunks and text.strip():
        chunks.append(TextChunk(position=0, content=text.strip(), page=detect_page(text)))
    return chunks
