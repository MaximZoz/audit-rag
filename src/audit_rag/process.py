"""Разбор уже принятого документа: пустой текст, нарезка, статус ready."""

from __future__ import annotations

import os

import psycopg
from psycopg.rows import dict_row

from audit_rag.chunking import chunk_text
from audit_rag.embeddings import Embedder
from audit_rag.store import content_hash


def process_document(
    document_id: int,
    embedder: Embedder,
    dsn: str | None = None,
    qdrant_url: str | None = None,
) -> dict[str, str | int]:
    dsn = dsn or os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("нет DATABASE_URL")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, file_name, body, COALESCE(department, '') AS department
                FROM documents WHERE id = %s
                """,
                (document_id,),
            )
            row = cur.fetchone()
            if row is None:
                return {"status": "missing", "chunks": 0}
            body = (row["body"] or "").strip()
            name = (row["file_name"] or "").lower()
            if not body:
                if name.endswith(".pdf") or name.endswith(".docx"):
                    cur.execute(
                        "UPDATE documents SET status = 'processing' WHERE id = %s",
                        (document_id,),
                    )
                    conn.commit()
                    return {"status": "processing", "chunks": 0}
                cur.execute(
                    "UPDATE documents SET status = 'unreadable' WHERE id = %s",
                    (document_id,),
                )
                conn.commit()
                return {"status": "unreadable", "chunks": 0}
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
                SET status = 'ready', content_hash = %s
                WHERE id = %s
                """,
                (content_hash(body), document_id),
            )
        conn.commit()
    _upsert_vectors(
        qdrant_url or os.environ.get("QDRANT_URL", "").strip() or None,
        embedder,
        document_id,
        row["file_name"],
        row["department"],
        pieces,
        chunk_ids,
    )
    return {"status": "ready", "chunks": len(chunk_ids)}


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
