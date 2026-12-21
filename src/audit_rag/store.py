"""Хранение документов, фрагментов и прав. Текст читается отсюда, не из Qdrant."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Iterable, Protocol

import re

from audit_rag.cards import replace_card
from audit_rag.chunking import TextChunk, chunk_text
from audit_rag.embeddings import Embedder, cosine
from audit_rag.postings import Posting
from audit_rag.relations import Link, build_links
from audit_rag.textutil import is_card_file


@dataclass
class StoredChunk:
    chunk_id: int
    document_id: int
    file_name: str
    position: int
    content: str
    page: int | None
    department: str | None = None
    score: float = 0.0


@dataclass
class StoredDocument:
    document_id: int
    file_name: str
    body: str
    department: str | None
    subjects: set[str] = field(default_factory=set)


class DocumentStore(Protocol):
    def ingest_text(
        self,
        file_name: str,
        body: str,
        subject: str,
        department: str | None = None,
    ) -> int:
        ...

    def search(
        self,
        query: str,
        subject: str,
        embedder: Embedder,
        limit: int,
        exclude_document_ids: Iterable[int] | None = None,
    ) -> list[StoredChunk]:
        ...

    def documents_for(self, subject: str) -> list[StoredDocument]:
        ...

    def chunks_for_document(self, document_id: int, subject: str) -> list[StoredChunk]:
        ...

    def list_links(self, subject: str) -> list[Link]:
        ...


def content_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _token_overlap(query: str, text: str) -> float:
    q = {token for token in query.lower().split() if len(token) > 2}
    t = {token for token in text.lower().split() if len(token) > 2}
    if not q or not t:
        return 0.0
    return len(q & t) / len(q)


class MemoryStore:
    def __init__(self) -> None:
        self._docs: dict[int, StoredDocument] = {}
        self._chunks: list[StoredChunk] = []
        self._vectors: dict[int, list[float]] = {}
        self._postings: list[Posting] = []
        self._links: dict[str, list[Link]] = {}
        self._next_doc = 1
        self._next_chunk = 1
        self._embedder_name: str | None = None

    def list_postings(self, subject: str) -> list[Posting]:
        return [row for row in self._postings if row.subject == subject]

    def replace_postings(self, subject: str, source_name: str, rows: list[Posting]) -> int:
        self._postings = [
            row
            for row in self._postings
            if not (row.subject == subject and row.source_name == source_name)
        ]
        self._postings.extend(rows)
        return len(rows)

    def list_links(self, subject: str) -> list[Link]:
        if subject not in self._links:
            self._links[subject] = build_links(self.documents_for(subject), subject)
        return list(self._links[subject])

    def rebuild_links(self, subject: str) -> int:
        self._links[subject] = build_links(self.documents_for(subject), subject)
        return len(self._links[subject])

    def ingest_text(
        self,
        file_name: str,
        body: str,
        subject: str,
        department: str | None = None,
    ) -> int:
        if is_card_file(file_name):
            raise ValueError("карточка в поиск не входит")
        for doc in self._docs.values():
            if doc.file_name == file_name:
                doc.subjects.add(subject)
                self._links.pop(subject, None)
                return doc.document_id
        doc_id = self._next_doc
        self._next_doc += 1
        self._docs[doc_id] = StoredDocument(
            document_id=doc_id,
            file_name=file_name,
            body=body,
            department=department,
            subjects={subject},
        )
        for piece in chunk_text(body):
            chunk = StoredChunk(
                chunk_id=self._next_chunk,
                document_id=doc_id,
                file_name=file_name,
                position=piece.position,
                content=piece.content,
                page=piece.page,
                department=department,
            )
            self._chunks.append(chunk)
            self._next_chunk += 1
        self._links.pop(subject, None)
        return doc_id

    def index_vectors(self, embedder: Embedder) -> None:
        self._embedder_name = embedder.name
        vectors = embedder.embed([chunk.content for chunk in self._chunks])
        self._vectors = {
            chunk.chunk_id: vector for chunk, vector in zip(self._chunks, vectors)
        }

    def search(
        self,
        query: str,
        subject: str,
        embedder: Embedder,
        limit: int,
        exclude_document_ids: Iterable[int] | None = None,
    ) -> list[StoredChunk]:
        if self._embedder_name != embedder.name or not self._vectors:
            self.index_vectors(embedder)
        excluded = set(exclude_document_ids or [])
        query_vec = embedder.embed([query])[0]
        ranked: list[StoredChunk] = []
        for chunk in self._chunks:
            doc = self._docs[chunk.document_id]
            if subject not in doc.subjects:
                continue
            if chunk.document_id in excluded:
                continue
            semantic = cosine(query_vec, self._vectors.get(chunk.chunk_id, []))
            lexical = _token_overlap(query, chunk.content + " " + chunk.file_name)
            phrase = 0.35 if query.lower() in chunk.content.lower() else 0.0
            score = 0.55 * semantic + 0.45 * lexical + phrase
            ranked.append(
                StoredChunk(
                    chunk_id=chunk.chunk_id,
                    document_id=chunk.document_id,
                    file_name=chunk.file_name,
                    position=chunk.position,
                    content=chunk.content,
                    page=chunk.page,
                    department=chunk.department,
                    score=score,
                )
            )
        ranked.sort(key=lambda item: item.score, reverse=True)
        return ranked[:limit]

    def documents_for(self, subject: str) -> list[StoredDocument]:
        return [doc for doc in self._docs.values() if subject in doc.subjects]

    def chunks_for_document(self, document_id: int, subject: str) -> list[StoredChunk]:
        doc = self._docs.get(document_id)
        if not doc or subject not in doc.subjects:
            return []
        return [chunk for chunk in self._chunks if chunk.document_id == document_id]


class PostgresStore:
    def __init__(self, dsn: str, embedder: Embedder, qdrant_url: str | None = None) -> None:
        import psycopg

        self.dsn = dsn
        self.embedder = embedder
        self.qdrant_url = qdrant_url
        self._psycopg = psycopg
        self._qdrant = None
        self._collection = os.environ.get("QDRANT_COLLECTION", "audit_chunks")
        if qdrant_url:
            try:
                from qdrant_client import QdrantClient
                from qdrant_client.http.models import Distance, VectorParams

                client = QdrantClient(url=qdrant_url, timeout=10)
                names = [item.name for item in client.get_collections().collections]
                if self._collection not in names:
                    client.create_collection(
                        collection_name=self._collection,
                        vectors_config=VectorParams(
                            size=len(embedder.embed(["размер"])[0]),
                            distance=Distance.COSINE,
                        ),
                    )
                self._qdrant = client
            except Exception:
                self._qdrant = None

    def _connect(self):
        return self._psycopg.connect(self.dsn)

    def ingest_text(
        self,
        file_name: str,
        body: str,
        subject: str,
        department: str | None = None,
    ) -> int:
        if is_card_file(file_name):
            raise ValueError("карточка в поиск не входит")
        digest = content_hash(body)
        pieces = chunk_text(body)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, content_hash FROM documents WHERE file_name = %s",
                    (file_name,),
                )
                row = cur.fetchone()
                if row and row[1] == digest:
                    cur.execute(
                        """
                        INSERT INTO document_access (document_id, subject)
                        VALUES (%s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (row[0], subject),
                    )
                    cur.execute(
                        "SELECT 1 FROM entities WHERE document_id = %s LIMIT 1",
                        (row[0],),
                    )
                    if cur.fetchone() is None:
                        replace_card(cur, int(row[0]), file_name, body)
                    conn.commit()
                    return int(row[0])
                if row:
                    doc_id = int(row[0])
                    cur.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
                    cur.execute(
                        """
                        UPDATE documents
                        SET body = %s, content_hash = %s, status = 'ready', department = %s
                        WHERE id = %s
                        """,
                        (body, digest, department, doc_id),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO documents (file_name, department, status, content_hash, body)
                        VALUES (%s, %s, 'ready', %s, %s)
                        RETURNING id
                        """,
                        (file_name, department, digest, body),
                    )
                    doc_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO document_access (document_id, subject)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (doc_id, subject),
                )
                chunk_ids: list[int] = []
                for piece in pieces:
                    cur.execute(
                        """
                        INSERT INTO chunks (document_id, position, content)
                        VALUES (%s, %s, %s)
                        RETURNING id
                        """,
                        (doc_id, piece.position, piece.content),
                    )
                    chunk_ids.append(int(cur.fetchone()[0]))
                replace_card(cur, doc_id, file_name, body)
            conn.commit()
        self._upsert_vectors(doc_id, file_name, department, pieces, chunk_ids)
        self.rebuild_links(subject)
        return doc_id

    def list_links(self, subject: str) -> list[Link]:
        self._ensure_links()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM document_links WHERE subject = %s",
                    (subject,),
                )
                count = int(cur.fetchone()[0])
        if count == 0 and self.documents_for(subject):
            self.rebuild_links(subject)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT subject, relation, from_kind, from_id, to_kind, to_id, source_file, evidence
                    FROM document_links
                    WHERE subject = %s
                    ORDER BY relation, from_id, to_id
                    """,
                    (subject,),
                )
                return [
                    Link(
                        subject=row[0],
                        relation=row[1],
                        from_kind=row[2],
                        from_id=row[3],
                        to_kind=row[4],
                        to_id=row[5],
                        source_file=row[6],
                        evidence=row[7],
                    )
                    for row in cur.fetchall()
                ]

    def rebuild_links(self, subject: str) -> int:
        self._ensure_links()
        links = build_links(self.documents_for(subject), subject)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM document_links WHERE subject = %s", (subject,))
                for link in links:
                    cur.execute(
                        """
                        INSERT INTO document_links (
                            subject, relation, from_kind, from_id, to_kind, to_id, source_file, evidence
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            link.subject,
                            link.relation,
                            link.from_kind,
                            link.from_id,
                            link.to_kind,
                            link.to_id,
                            link.source_file,
                            link.evidence,
                        ),
                    )
            conn.commit()
        return len(links)

    def _ensure_links(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS document_links (
                        id bigserial PRIMARY KEY,
                        subject text NOT NULL,
                        relation text NOT NULL,
                        from_kind text NOT NULL,
                        from_id text NOT NULL,
                        to_kind text NOT NULL,
                        to_id text NOT NULL,
                        source_file text NOT NULL,
                        evidence text NOT NULL
                    )
                    """
                )
            conn.commit()

    def list_postings(self, subject: str) -> list[Posting]:
        self._ensure_postings()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT subject, COALESCE(posted_on, ''), COALESCE(counterparty, ''),
                           COALESCE(contract_number, ''), amount, currency,
                           COALESCE(note, ''), source_name
                    FROM postings
                    WHERE subject = %s
                    ORDER BY id
                    """,
                    (subject,),
                )
                return [
                    Posting(
                        subject=row[0],
                        posted_on=row[1],
                        counterparty=row[2],
                        contract_number=row[3],
                        amount=int(row[4]),
                        currency=row[5],
                        note=row[6],
                        source_name=row[7],
                    )
                    for row in cur.fetchall()
                ]

    def replace_postings(self, subject: str, source_name: str, rows: list[Posting]) -> int:
        self._ensure_postings()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM postings WHERE subject = %s AND source_name = %s",
                    (subject, source_name),
                )
                for row in rows:
                    cur.execute(
                        """
                        INSERT INTO postings (
                            subject, posted_on, counterparty, contract_number,
                            amount, currency, note, source_name
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            subject,
                            row.posted_on,
                            row.counterparty,
                            row.contract_number,
                            row.amount,
                            row.currency,
                            row.note,
                            source_name,
                        ),
                    )
            conn.commit()
        return len(rows)

    def _ensure_postings(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS postings (
                        id bigserial PRIMARY KEY,
                        subject text NOT NULL,
                        posted_on text,
                        counterparty text,
                        contract_number text,
                        amount bigint NOT NULL,
                        currency text NOT NULL DEFAULT 'руб.',
                        note text,
                        source_name text NOT NULL
                    )
                    """
                )
            conn.commit()

    def _upsert_vectors(
        self,
        doc_id: int,
        file_name: str,
        department: str | None,
        pieces: list[TextChunk],
        chunk_ids: list[int],
    ) -> None:
        if not self._qdrant or not pieces:
            return
        from qdrant_client.http.models import PointStruct

        vectors = self.embedder.embed([piece.content for piece in pieces])
        points = [
            PointStruct(
                id=chunk_id,
                vector=vector,
                payload={
                    "chunk_id": chunk_id,
                    "document_id": doc_id,
                    "file_name": file_name,
                    "department": department,
                    "position": piece.position,
                    "embedder": self.embedder.name,
                },
            )
            for chunk_id, piece, vector in zip(chunk_ids, pieces, vectors)
        ]
        self._qdrant.upsert(collection_name=self._collection, points=points)

    def search(
        self,
        query: str,
        subject: str,
        embedder: Embedder,
        limit: int,
        exclude_document_ids: Iterable[int] | None = None,
    ) -> list[StoredChunk]:
        excluded = set(exclude_document_ids or [])
        lexical = self._lexical_search(query, subject, limit * 2, excluded)
        semantic = self._semantic_search(query, subject, embedder, limit * 2, excluded)
        fused = _rrf(lexical, semantic)
        return fused[:limit]

    def _allowed_ids(self, cur, subject: str) -> set[int]:
        cur.execute(
            "SELECT document_id FROM document_access WHERE subject = %s",
            (subject,),
        )
        return {int(row[0]) for row in cur.fetchall()}

    def _lexical_search(
        self,
        query: str,
        subject: str,
        limit: int,
        excluded: set[int],
    ) -> list[StoredChunk]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                allowed = self._allowed_ids(cur, subject)
                if not allowed:
                    return []
                ts_query = _or_tsquery(query)
                cur.execute(
                    """
                    SELECT c.id, c.document_id, d.file_name, c.position, c.content, d.department,
                           ts_rank(c.search_vector, to_tsquery('russian', %s)) AS rank
                    FROM chunks c
                    JOIN documents d ON d.id = c.document_id
                    WHERE d.status = 'ready'
                      AND c.document_id = ANY(%s)
                      AND (
                        c.search_vector @@ to_tsquery('russian', %s)
                        OR c.content ILIKE %s
                        OR d.file_name ILIKE %s
                      )
                    ORDER BY rank DESC, c.id
                    LIMIT %s
                    """,
                    (ts_query, list(allowed), ts_query, f"%{query[:80]}%", f"%{query[:40]}%", limit),
                )
                rows = cur.fetchall()
        chunks = []
        for row in rows:
            if int(row[1]) in excluded:
                continue
            chunks.append(
                StoredChunk(
                    chunk_id=int(row[0]),
                    document_id=int(row[1]),
                    file_name=row[2],
                    position=int(row[3]),
                    content=row[4],
                    page=None,
                    department=row[5],
                    score=float(row[6] or 0.0),
                )
            )
        return chunks

    def _semantic_search(
        self,
        query: str,
        subject: str,
        embedder: Embedder,
        limit: int,
        excluded: set[int],
    ) -> list[StoredChunk]:
        if not self._qdrant:
            return []
        vector = embedder.embed([query])[0]
        hits = _qdrant_hits(self._qdrant, self._collection, vector, limit)
        ids = [int(hit.id) for hit in hits]
        if not ids:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                allowed = self._allowed_ids(cur, subject)
                cur.execute(
                    """
                    SELECT c.id, c.document_id, d.file_name, c.position, c.content, d.department
                    FROM chunks c
                    JOIN documents d ON d.id = c.document_id
                    WHERE c.id = ANY(%s) AND c.document_id = ANY(%s)
                    """,
                    (ids, list(allowed) or [0]),
                )
                by_id = {int(row[0]): row for row in cur.fetchall()}
        chunks = []
        for hit in hits:
            row = by_id.get(int(hit.id))
            if not row:
                continue
            if int(row[1]) in excluded:
                continue
            payload = hit.payload or {}
            if payload.get("embedder") and payload.get("embedder") != embedder.name:
                continue
            chunks.append(
                StoredChunk(
                    chunk_id=int(row[0]),
                    document_id=int(row[1]),
                    file_name=row[2],
                    position=int(row[3]),
                    content=row[4],
                    page=None,
                    department=row[5],
                    score=float(hit.score or 0.0),
                )
            )
        return chunks

    def documents_for(self, subject: str) -> list[StoredDocument]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT d.id, d.file_name, d.body, d.department
                    FROM documents d
                    JOIN document_access a ON a.document_id = d.id
                    WHERE a.subject = %s AND d.status = 'ready'
                    """,
                    (subject,),
                )
                rows = cur.fetchall()
        return [
            StoredDocument(
                document_id=int(row[0]),
                file_name=row[1],
                body=row[2] or "",
                department=row[3],
                subjects={subject},
            )
            for row in rows
        ]

    def chunks_for_document(self, document_id: int, subject: str) -> list[StoredChunk]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT c.id, c.document_id, d.file_name, c.position, c.content, d.department
                    FROM chunks c
                    JOIN documents d ON d.id = c.document_id
                    JOIN document_access a ON a.document_id = d.id
                    WHERE c.document_id = %s AND a.subject = %s
                    ORDER BY c.position
                    """,
                    (document_id, subject),
                )
                rows = cur.fetchall()
        return [
            StoredChunk(
                chunk_id=int(row[0]),
                document_id=int(row[1]),
                file_name=row[2],
                position=int(row[3]),
                content=row[4],
                page=None,
                department=row[5],
            )
            for row in rows
        ]


def _qdrant_hits(client, collection: str, vector: list[float], limit: int):
    if hasattr(client, "query_points"):
        result = client.query_points(
            collection_name=collection,
            query=vector,
            limit=limit,
        )
        return list(result.points)
    return client.search(
        collection_name=collection,
        query_vector=vector,
        limit=limit,
    )


def _or_tsquery(query: str) -> str:
    tokens = [token for token in re.findall(r"[0-9A-Za-zА-Яа-яЁё]+", query.lower()) if len(token) > 2]
    if not tokens:
        return "документ"
    return " | ".join(tokens[:24])


def _rrf(left: list[StoredChunk], right: list[StoredChunk], k: int = 60) -> list[StoredChunk]:
    scores: dict[int, float] = {}
    by_id: dict[int, StoredChunk] = {}
    for rank, chunk in enumerate(left, start=1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        by_id[chunk.chunk_id] = chunk
    for rank, chunk in enumerate(right, start=1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        by_id[chunk.chunk_id] = chunk
    ordered = sorted(scores, key=lambda chunk_id: scores[chunk_id], reverse=True)
    result = []
    for chunk_id in ordered:
        chunk = by_id[chunk_id]
        chunk.score = scores[chunk_id]
        result.append(chunk)
    return result
