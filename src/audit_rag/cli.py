"""Команды загрузки текстов `_poisk` и одного вопроса."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from audit_rag.embeddings import build_embedder
from audit_rag.ingest import ingest_directory
from audit_rag.pipeline import ask
from audit_rag.store import MemoryStore, PostgresStore


def _store():
    embedder = build_embedder()
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if dsn:
        store = PostgresStore(
            dsn,
            embedder,
            qdrant_url=os.environ.get("QDRANT_URL", "").strip() or None,
        )
    else:
        store = MemoryStore()
    return store, embedder


def ingest_main() -> None:
    parser = argparse.ArgumentParser(description="Загрузить тексты _poisk")
    parser.add_argument("path")
    parser.add_argument("--subject", default="irina")
    args = parser.parse_args()
    store, embedder = _store()
    stats = ingest_directory(store, Path(args.path), args.subject)
    if isinstance(store, MemoryStore):
        store.index_vectors(embedder)
    print(json.dumps(stats, ensure_ascii=False))


def ask_main() -> None:
    parser = argparse.ArgumentParser(description="Задать вопрос контуру")
    parser.add_argument("question")
    parser.add_argument("--subject", default="irina")
    args = parser.parse_args()
    store, embedder = _store()
    result = ask(store, embedder, args.question, args.subject)
    print(json.dumps(result, ensure_ascii=False, indent=2))
