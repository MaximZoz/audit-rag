"""Приём текстовых файлов `_poisk`. Фото, сканы, PDF и карточки пропускаются."""

from __future__ import annotations

from pathlib import Path

from audit_rag.store import DocumentStore
from audit_rag.textutil import is_card_file, is_search_text_file


def ingest_directory(store: DocumentStore, root: Path, subject: str) -> dict[str, int]:
    accepted = 0
    skipped = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if is_card_file(str(path)) or not is_search_text_file(path):
            skipped += 1
            continue
        body = path.read_text(encoding="utf-8")
        if not body.strip():
            skipped += 1
            continue
        relative = _relative_name(root, path)
        store.ingest_text(relative, body, subject=subject)
        accepted += 1
    return {"accepted": accepted, "skipped": skipped}


def _relative_name(root: Path, path: Path) -> str:
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = path
    text = relative.as_posix()
    if "_poisk/" not in text and not text.startswith("_poisk"):
        return f"_poisk/{path.name}"
    return text
