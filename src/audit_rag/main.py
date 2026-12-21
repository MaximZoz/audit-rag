"""Приём вопросов и проверка живости контура."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from audit_rag.embeddings import build_embedder
from audit_rag.ingest import ingest_directory
from audit_rag.pipeline import ask
from audit_rag.postings import PostingFileError, parse_postings
from audit_rag.process import process_document
from audit_rag.relations import links_for_file
from audit_rag.settings import TOKEN_BUDGET
from audit_rag.store import MemoryStore, PostgresStore

app = FastAPI(title="audit-rag", version="0.2.0")

_EMBEDDER = None
_STORE = None


class AskRequest(BaseModel):
    question: str = Field(min_length=1)
    subject: str = Field(min_length=1)


class AnswerIn(BaseModel):
    subject: str
    question: str
    backend: str = "openrouter"
    base_url: str = ""


class ProcessIn(BaseModel):
    document_id: int
    backend: str = "openrouter"
    base_url: str = ""


class IngestRequest(BaseModel):
    path: str
    subject: str = "irina"


class PostingIn(BaseModel):
    subject: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    text: str = Field(min_length=1)


def get_embedder():
    global _EMBEDDER
    if _EMBEDDER is None:
        _EMBEDDER = build_embedder()
    return _EMBEDDER


def get_store():
    global _STORE
    if _STORE is None:
        dsn = os.environ.get(
            "DATABASE_URL",
            "postgresql://audit:audit@127.0.0.1:54330/audit",
        ).strip()
        _STORE = PostgresStore(
            dsn,
            get_embedder(),
            qdrant_url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333").strip() or None,
        )
    return _STORE


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/relations")
def relations(subject: str, file_name: str = "") -> dict:
    if not subject.strip():
        raise HTTPException(status_code=400, detail="нужен subject")
    links = links_for_file(get_store().list_links(subject.strip()), file_name.strip())
    return {"links": [link.as_dict() for link in links]}


def _answer_payload(question: str, subject: str, backend: str = "local") -> dict:
    result = ask(get_store(), get_embedder(), question, subject)
    return {
        "answer": result["answer"],
        "backend": backend or "local",
        "rerank": "не вызывался",
        "passes": result["passes"],
        "tokens": result["tokens"],
        "budget": TOKEN_BUDGET,
        "truncated": bool(result.get("incomplete")),
        "citations": result.get("citations") or [],
    }


@app.post("/ask")
def ask_question(payload: AskRequest) -> dict:
    return ask(get_store(), get_embedder(), payload.question, payload.subject)


@app.post("/answer")
def answer(payload: AnswerIn) -> dict:
    if not payload.subject.strip() or not payload.question.strip():
        raise HTTPException(status_code=400, detail="нужны subject и question")
    return _answer_payload(payload.question, payload.subject, payload.backend)


@app.post("/process")
def process(payload: ProcessIn) -> dict[str, str | int | float]:
    try:
        result = process_document(
            payload.document_id,
            get_embedder(),
            dsn=os.environ.get("DATABASE_URL", "postgresql://audit:audit@127.0.0.1:54330/audit"),
            qdrant_url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
        )
        return result
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/postings")
def load_postings(payload: PostingIn) -> dict[str, int | str]:
    try:
        rows = parse_postings(payload.text, payload.subject.strip(), payload.source_name.strip())
    except PostingFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    saved = get_store().replace_postings(payload.subject.strip(), payload.source_name.strip(), rows)
    return {"saved": saved, "source_name": payload.source_name}


@app.post("/ingest")
def ingest(payload: IngestRequest) -> dict:
    root = Path(payload.path)
    if not root.exists():
        raise HTTPException(status_code=400, detail="каталог не найден")
    stats = ingest_directory(get_store(), root, payload.subject)
    store = get_store()
    if isinstance(store, MemoryStore):
        store.index_vectors(get_embedder())
    return stats


def main() -> None:
    import uvicorn

    uvicorn.run("audit_rag.main:app", host="127.0.0.1", port=8091)
