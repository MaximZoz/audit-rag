"""Один вопрос: фильтр доступа, не больше двух заходов, ответ по фрагментам."""

from __future__ import annotations

from audit_rag.answer import compose_answer
from audit_rag.embeddings import Embedder
from audit_rag.intent import parse_intent
from audit_rag.search import retrieve
from audit_rag.settings import MAX_SEARCH_PASSES, TOKEN_BUDGET
from audit_rag.store import DocumentStore


def ask(
    store: DocumentStore,
    embedder: Embedder,
    question: str,
    subject: str,
) -> dict:
    intent = parse_intent(question)
    bag = retrieve(store, embedder, intent, subject)
    if bag.passes > MAX_SEARCH_PASSES:
        raise RuntimeError("поиск повторился больше одного раза")
    result = compose_answer(intent, bag, store, subject)
    if result["tokens"] > TOKEN_BUDGET:
        raise RuntimeError("ответ превысил потолок 8000 токенов")
    result["question"] = question
    result["subject"] = subject
    result["kind"] = intent.kind
    result["queries"] = bag.queries
    return result
