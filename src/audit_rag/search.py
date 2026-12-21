"""Два захода поиска. Второй смотрит на нужный договор, а не на чужую фразу."""

from __future__ import annotations

from dataclasses import dataclass, field

from audit_rag.embeddings import Embedder
from audit_rag.facts import current_supply_limits, signed_limits_from_chunks
from audit_rag.intent import QuestionIntent
from audit_rag.relations import linked_files
from audit_rag.settings import FIRST_PASS_LIMIT, MAX_SEARCH_PASSES, SECOND_PASS_LIMIT
from audit_rag.store import DocumentStore, StoredChunk
from audit_rag.textutil import (
    chunk_belongs_to_scope,
    is_amendment_file,
    is_invoice_file,
    mentions_contract_number,
    text_mentions_counterparty,
)

SUMMARY_SECOND_QUERY = "подписанный предел одного платежа составляет"


@dataclass
class SearchBag:
    chunks: list[StoredChunk] = field(default_factory=list)
    passes: int = 0
    queries: list[str] = field(default_factory=list)

    @property
    def document_ids(self) -> set[int]:
        return {chunk.document_id for chunk in self.chunks}

    def merge(self, extra: list[StoredChunk]) -> None:
        seen = {chunk.chunk_id for chunk in self.chunks}
        for chunk in extra:
            if chunk.chunk_id in seen:
                continue
            self.chunks.append(chunk)
            seen.add(chunk.chunk_id)


def asked_scope_chunks(intent: QuestionIntent, chunks: list[StoredChunk]) -> list[StoredChunk]:
    return [
        chunk
        for chunk in chunks
        if chunk_belongs_to_scope(
            chunk.file_name,
            chunk.content,
            intent.counterparty,
            intent.contract_number,
        )
    ]


def asked_contract_has_signed_limit(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    scoped = asked_scope_chunks(intent, chunks)
    contract_chunks = [chunk for chunk in scoped if not is_invoice_file(chunk.file_name)]
    return bool(signed_limits_from_chunks(contract_chunks))


def asked_invoice_present(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    if not intent.invoice_number:
        return any(is_invoice_file(chunk.file_name) for chunk in chunks)
    return any(
        intent.invoice_number in chunk.file_name or intent.invoice_number in chunk.content
        for chunk in chunks
        if is_invoice_file(chunk.file_name) or intent.invoice_number in chunk.content
    )


def asked_amendment_present(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    scoped = asked_scope_chunks(intent, chunks)
    return any(
        is_amendment_file(chunk.file_name) or "дополнительн" in chunk.content.lower()
        for chunk in scoped
    )


def asked_original_limit_present(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    scoped = [
        chunk
        for chunk in asked_scope_chunks(intent, chunks)
        if not is_amendment_file(chunk.file_name)
    ]
    return bool(signed_limits_from_chunks(scoped))


def counterparty_document_present(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    if not intent.counterparty:
        return bool(chunks)
    return any(
        text_mentions_counterparty(f"{chunk.file_name} {chunk.content}", intent.counterparty)
        for chunk in chunks
    )


def needs_second_pass(intent: QuestionIntent, chunks: list[StoredChunk]) -> bool:
    """Чужая фраза «подписанный предел» второй заход не отменяет."""
    if intent.kind in {"summary", "invoice_summary"}:
        return True
    if intent.kind == "invoice_vs_limit":
        return not (
            asked_invoice_present(intent, chunks)
            and asked_contract_has_signed_limit(intent, chunks)
        )
    if intent.kind == "amendment_limit":
        return not (
            asked_amendment_present(intent, chunks)
            and asked_original_limit_present(intent, chunks)
        )
    if intent.kind == "polyus_limit":
        return not counterparty_document_present(intent, chunks)
    if intent.kind in {"signed_limit", "agreed_limit", "penalty"}:
        if intent.kind == "agreed_limit":
            return not counterparty_document_present(intent, chunks)
        if intent.kind == "penalty":
            return not asked_scope_chunks(intent, chunks)
        return not asked_contract_has_signed_limit(intent, chunks)
    if intent.counterparty:
        return not counterparty_document_present(intent, chunks)
    return not chunks


def second_pass_query(intent: QuestionIntent) -> str:
    if intent.kind == "summary":
        return SUMMARY_SECOND_QUERY
    if intent.kind == "invoice_summary":
        return "счёт сумма договор подписанный предел"
    parts: list[str] = []
    if intent.counterparty:
        parts.append(intent.counterparty)
    if intent.contract_number:
        parts.append(f"договор {intent.contract_number}")
    if intent.kind == "invoice_vs_limit":
        parts.append("подписанный предел одного платежа")
    elif intent.kind == "amendment_limit":
        parts.append("предел одного платежа")
    elif intent.kind == "polyus_limit":
        parts.append("договор аренды")
    elif intent.kind == "penalty":
        parts.append("неустойка просрочка договор")
    elif intent.kind == "agreed_limit":
        parts.append("предел одного платежа")
    else:
        parts.append("подписанный предел одного платежа")
    return " ".join(parts)


def retrieve(
    store: DocumentStore,
    embedder: Embedder,
    intent: QuestionIntent,
    subject: str,
) -> SearchBag:
    bag = SearchBag()
    first = store.search(intent.raw, subject, embedder, FIRST_PASS_LIMIT)
    bag.merge(first)
    bag.passes = 1
    bag.queries.append(intent.raw)

    if bag.passes < MAX_SEARCH_PASSES and needs_second_pass(intent, bag.chunks):
        exclude = bag.document_ids if intent.kind in {"summary", "invoice_summary"} else None
        second = store.search(
            second_pass_query(intent),
            subject,
            embedder,
            SECOND_PASS_LIMIT,
            exclude_document_ids=exclude,
        )
        bag.merge(second)
        bag.passes = 2
        bag.queries.append(second_pass_query(intent))

    # Для сводки добираем договоры поставки по уже известной фразе предела.
    if intent.kind in {"summary", "invoice_summary"}:
        _ensure_summary_documents(store, subject, bag)
    elif intent.counterparty or intent.contract_number:
        _ensure_scope_documents(store, subject, intent, bag)
    _ensure_linked_documents(store, subject, bag)
    return bag


def _ensure_linked_documents(store: DocumentStore, subject: str, bag: SearchBag) -> None:
    """Добирает договор, допсоглашение и счёт по связи, а не только по похожему тексту."""
    found = {chunk.file_name for chunk in bag.chunks}
    if not found:
        return
    wanted = linked_files(store.list_links(subject), found)
    present = bag.document_ids
    for doc in store.documents_for(subject):
        if doc.file_name not in wanted or doc.document_id in present:
            continue
        bag.merge(store.chunks_for_document(doc.document_id, subject))
        present.add(doc.document_id)


def _ensure_scope_documents(
    store: DocumentStore,
    subject: str,
    intent: QuestionIntent,
    bag: SearchBag,
) -> None:
    """Если поиск не поднял нужный файл, берём его по имени и стороне из доступных документов."""
    present = bag.document_ids
    for doc in store.documents_for(subject):
        blob = f"{doc.file_name} {doc.body}"
        if intent.counterparty and not text_mentions_counterparty(blob, intent.counterparty):
            continue
        if intent.contract_number and not mentions_contract_number(blob, intent.contract_number):
            if intent.counterparty:
                pass
            else:
                continue
        if doc.document_id in present:
            continue
        if intent.kind == "polyus_limit" or intent.kind in {
            "invoice_vs_limit",
            "amendment_limit",
            "signed_limit",
            "agreed_limit",
            "penalty",
            "spec_limit",
        }:
            bag.merge(store.chunks_for_document(doc.document_id, subject))
            present.add(doc.document_id)


def _ensure_summary_documents(store: DocumentStore, subject: str, bag: SearchBag) -> None:
    present = bag.document_ids
    docs = store.documents_for(subject)
    wanted = {doc.document_id for doc, _amount, source in current_supply_limits(docs) for doc in (doc, source)}
    for doc in docs:
        if doc.document_id not in wanted and not is_invoice_file(doc.file_name):
            continue
        if doc.document_id in present:
            continue
        bag.merge(store.chunks_for_document(doc.document_id, subject)[:1])
        present.add(doc.document_id)
