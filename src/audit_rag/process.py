"""Разбор уже принятого документа: чтение файла, нарезка, статус ready."""

from __future__ import annotations

import os

import psycopg
from psycopg.rows import dict_row

from audit_rag.cards import clear_card, replace_card
from audit_rag.chunking import chunk_text
from audit_rag.embeddings import Embedder
from audit_rag.extract import extract_document, parse_quality, readable
from audit_rag.store import content_hash


def process_document(
    document_id: int,
    embedder: Embedder,
    dsn: str | None = None,
    qdrant_url: str | None = None,
) -> dict[str, str | int | float]:
    dsn = dsn or os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("нет DATABASE_URL")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            _ensure_source_columns(cur)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, file_name, body, source_bytes, COALESCE(department, '') AS department
                FROM documents WHERE id = %s
                """,
                (document_id,),
            )
            row = cur.fetchone()
        conn.commit()
    if row is None:
        return {"status": "missing", "chunks": 0}
    extracted = extract_document(
        row["file_name"] or "",
        bytes(row["source_bytes"]) if row.get("source_bytes") else None,
        row["body"] or "",
    )
    body = extracted.text.strip()
    quality = parse_quality(body, extracted.mode)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            if not readable(body):
                cur.execute(
                    """
                    UPDATE documents
                    SET status = 'unreadable', body = NULLIF(%s, ''), extraction_mode = %s, parse_quality = %s
                    WHERE id = %s
                    """,
                    (body, extracted.mode, quality, document_id),
                )
                clear_card(cur, document_id)
                conn.commit()
                return {
                    "status": "unreadable",
                    "chunks": 0,
                    "extraction_mode": extracted.mode,
                    "parse_quality": quality,
                }
            pieces = chunk_text(body)
            cur.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
            chunk_ids: list[int] = []
            for piece in pieces:
                cur.execute(
                    """
                    INSERT INTO chunks (document_id, position, content)
                    VALUES (%s, %s, %s)
                    RETURNING id
                    """,
                    (document_id, piece.position, piece.content),
                )
                chunk_ids.append(int(cur.fetchone()["id"]))
            cur.execute(
                """
                UPDATE documents
                SET status = 'ready', content_hash = %s, body = %s, extraction_mode = %s, parse_quality = %s
                WHERE id = %s
                """,
                (content_hash(body), body, extracted.mode, quality, document_id),
            )
            replace_card(cur, document_id, row["file_name"] or "", body)
            cur.execute(
                "SELECT subject FROM document_access WHERE document_id = %s",
                (document_id,),
            )
            subjects = [item["subject"] for item in cur.fetchall()]
        conn.commit()
    _rebuild_links(dsn, subjects)
    _upsert_vectors(
        qdrant_url or os.environ.get("QDRANT_URL", "").strip() or None,
        embedder,
        document_id,
        row["file_name"],
        row["department"],
        pieces,
        chunk_ids,
    )
    return {
        "status": "ready",
        "chunks": len(chunk_ids),
        "extraction_mode": extracted.mode,
        "parse_quality": quality,
    }


def _rebuild_links(dsn: str, subjects: list[str]) -> None:
    if not subjects:
        return
    from audit_rag.embeddings import build_embedder
    from audit_rag.store import PostgresStore

    store = PostgresStore(dsn, build_embedder())
    for subject in subjects:
        store.rebuild_links(subject)


def _ensure_source_columns(cur) -> None:
    cur.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_bytes bytea")
    cur.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS extraction_mode text")
    cur.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS parse_quality double precision")


def _upsert_vectors(qdrant_url, embedder, document_id, file_name, department, pieces, chunk_ids) -> None:
    if not qdrant_url or not pieces:
        return
    try:
        from qdrant_client import QdrantClient
        from qdrant_client.http.models import PointStruct
    except Exception:
        return
    client = QdrantClient(url=qdrant_url, timeout=10)
    collection = os.environ.get("QDRANT_COLLECTION", "audit_chunks")
    vectors = embedder.embed([piece.content for piece in pieces])
    points = [
        PointStruct(
            id=chunk_id,
            vector=vector,
            payload={
                "chunk_id": chunk_id,
                "document_id": document_id,
                "file_name": file_name,
                "department": department,
                "position": piece.position,
                "embedder": embedder.name,
            },
        )
        for chunk_id, piece, vector in zip(chunk_ids, pieces, vectors)
    ]
    client.upsert(collection_name=collection, points=points)
