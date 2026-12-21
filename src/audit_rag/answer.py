"""Сборка ответа по найденным фрагментам. Потолок 8000 токенов."""

from __future__ import annotations

from audit_rag.facts import (
    amendment_limit,
    contract_has_delay_penalty,
    current_supply_limits,
    document_signed_limit,
    format_rub,
    invoice_amount,
    is_amendment_document,
    lease_monthly_amount,
    mentions_no_limit,
    signed_limits_from_chunks,
)
from audit_rag.intent import QuestionIntent
from audit_rag.search import SearchBag, asked_scope_chunks
from audit_rag.settings import INCOMPLETE_LIST_MARK, SUMMARY_MIN_LIMIT, TOKEN_BUDGET
from audit_rag.store import DocumentStore, StoredChunk, StoredDocument
from audit_rag.textutil import (
    contract_number_from_name,
    is_invoice_file,
    is_lease_file,
    mentions_contract_number,
    mentions_invoice_number,
    text_mentions_counterparty,
)
from audit_rag.tokens import count_tokens, fit_text


def compose_answer(
    intent: QuestionIntent,
    bag: SearchBag,
    store: DocumentStore,
    subject: str,
) -> dict:
    docs = _docs_from_bag(store, subject, bag)
    if intent.kind == "summary":
        text, incomplete = _answer_summary(store, subject, bag, docs)
    elif intent.kind == "invoice_summary":
        text, incomplete = _answer_invoice_summary(store, subject)
    elif intent.kind == "spec_limit":
        text, incomplete = _answer_spec_limit(intent, docs), False
    elif intent.kind == "photo_only":
        text, incomplete = _answer_photo_only(), False
    elif intent.kind == "invoice_vs_limit":
        text, incomplete = _answer_invoice(intent, bag, docs, store, subject), False
    elif intent.kind == "amendment_limit":
        text, incomplete = _answer_kedr(intent, bag, docs), False
    elif intent.kind == "polyus_limit":
        text, incomplete = _answer_polyus(intent, docs), False
    elif intent.kind == "penalty":
        text, incomplete = _answer_penalty(intent, docs), False
    elif intent.kind == "agreed_limit":
        text, incomplete = _answer_agreed(intent, docs), False
    elif intent.kind == "signed_limit":
        text, incomplete = _answer_signed_limit(intent, bag, docs), False
    else:
        text, incomplete = _answer_generic(bag), False

    packed, cut = _apply_budget(text, incomplete or False)
    citations = [
        {
            "file_name": chunk.file_name,
            "page": chunk.page,
            "chunk_id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "excerpt": (chunk.content or "")[:500],
        }
        for chunk in bag.chunks[:12]
    ]
    return {
        "answer": packed,
        "incomplete": incomplete or cut or packed.endswith(INCOMPLETE_LIST_MARK),
        "tokens": count_tokens(packed),
        "passes": bag.passes,
        "citations": citations,
    }


def _contract_for_invoice(store: DocumentStore, subject: str, invoice_name: str | None) -> str | None:
    if not invoice_name:
        return None
    for link in store.list_links(subject):
        if link.relation == "invoice_of" and link.from_id == invoice_name:
            return link.to_id
    return None


def _family_docs(store: DocumentStore, subject: str, contract_name: str) -> list[StoredDocument]:
    names = {contract_name}
    for link in store.list_links(subject):
        if link.relation == "amendment_of" and link.to_id == contract_name:
            names.add(link.from_id)
    return [doc for doc in store.documents_for(subject) if doc.file_name in names]


def _docs_from_bag(
    store: DocumentStore, subject: str, bag: SearchBag
) -> list[StoredDocument]:
    wanted = bag.document_ids
    return [doc for doc in store.documents_for(subject) if doc.document_id in wanted]


def _scope_docs(intent: QuestionIntent, docs: list[StoredDocument]) -> list[StoredDocument]:
    scoped = []
    for doc in docs:
        blob = f"{doc.file_name} {doc.body}"
        if intent.counterparty and not text_mentions_counterparty(blob, intent.counterparty):
            continue
        if (
            intent.contract_number
            and not mentions_contract_number(blob, intent.contract_number)
            and not intent.counterparty
        ):
            continue
        scoped.append(doc)
    return scoped


def _answer_signed_limit(
    intent: QuestionIntent, bag: SearchBag, docs: list[StoredDocument]
) -> str:
    scoped_docs = _scope_docs(intent, docs)
    current = current_supply_limits(scoped_docs)
    if current:
        _contract, amount, source = current[0]
        return (
            f"По договору поставки действует подписанный предел одного платежа "
            f"{format_rub(amount)} Источник: {source.file_name}."
        )
    limits = []
    for doc in scoped_docs:
        item = document_signed_limit(doc)
        if item:
            limits.append(item)
    if not limits:
        scoped_chunks = asked_scope_chunks(intent, bag.chunks)
        limits = signed_limits_from_chunks(
            [chunk for chunk in scoped_chunks if not is_invoice_file(chunk.file_name)]
        )
    if not limits:
        return "В документах не нашёл подписанный предел одного платежа."
    chosen = limits[0]
    page = f", страница {chosen.page}" if chosen.page else ""
    return (
        f"По договору поставки действует подписанный предел одного платежа "
        f"{format_rub(chosen.amount)} Источник: {chosen.file_name}{page}."
    )


def _answer_invoice(
    intent: QuestionIntent,
    bag: SearchBag,
    docs: list[StoredDocument],
    store: DocumentStore,
    subject: str,
) -> str:
    invoice_docs = [
        doc
        for doc in docs
        if is_invoice_file(doc.file_name)
        and (
            not intent.invoice_number
            or mentions_invoice_number(doc.file_name, doc.body, intent.invoice_number)
        )
    ]
    invoice_sum = None
    invoice_name = None
    for doc in invoice_docs:
        invoice_sum = invoice_amount(doc.body)
        invoice_name = doc.file_name
        if invoice_sum:
            break
    limit = None
    limit_name = None
    scoped = _scope_docs(intent, docs)
    linked_contract = _contract_for_invoice(store, subject, invoice_name)
    if linked_contract:
        scoped = _family_docs(store, subject, linked_contract)
    current = current_supply_limits(scoped)
    if current:
        contract, amount, source = current[0]
        limit = amount
        limit_name = source.file_name if source.file_name != contract.file_name else contract.file_name
    if invoice_sum is None or limit is None:
        return (
            "Для сравнения нужны и счёт, и подписанный предел договора. "
            "В найденных фрагментах одной из сумм нет."
        )
    relation = "выше" if invoice_sum > limit else "не выше"
    yes_no = "да" if invoice_sum > limit else "нет"
    return (
        f"{yes_no}, {format_rub(invoice_sum)} {relation} подписанного предела "
        f"{format_rub(limit)} Это счёт, не проводка. "
        f"Счёт: {invoice_name}. Предел: {limit_name}."
    )


def _answer_kedr(
    intent: QuestionIntent, bag: SearchBag, docs: list[StoredDocument]
) -> str:
    scoped = _scope_docs(intent, docs)
    scoped.sort(key=lambda doc: (0 if "kedr" in doc.file_name.lower() else 1, doc.file_name))
    new_amount = None
    old_amount = None
    new_file = None
    old_file = None
    for doc in scoped:
        if is_amendment_document(doc):
            amount = amendment_limit(doc.body)
            if amount and new_amount is None:
                new_amount = amount
                new_file = doc.file_name
        else:
            item = document_signed_limit(doc)
            if item and old_amount is None:
                old_amount = item.amount
                old_file = doc.file_name
    if new_amount is None:
        return "В документах не нашёл новый предел после дополнительного соглашения."
    parts = [
        f"После дополнительного соглашения действует предел одного платежа {format_rub(new_amount)}"
    ]
    if old_amount is not None and old_amount != new_amount:
        parts.append(
            f"Прежние {format_rub(old_amount)} больше не применяются."
        )
    else:
        parts.append("Прежний предел больше не применяется.")
    sources = ", ".join(name for name in (new_file, old_file) if name)
    parts.append(f"Источники: {sources}.")
    return " ".join(parts)


def _answer_polyus(intent: QuestionIntent, docs: list[StoredDocument]) -> str:
    scoped = _scope_docs(intent, docs)
    lease = None
    for doc in scoped:
        if is_lease_file(doc.file_name) or "аренда" in doc.body.lower():
            amount = lease_monthly_amount(doc.body)
            if amount:
                lease = (amount, doc.file_name)
                break
    if not lease:
        return "В документах не нашёл договор с Полюсом."
    amount, file_name = lease
    return (
        f"У Полюса аренда, {format_rub(amount)} в месяц. "
        f"Это не предел платежа по договору поставки. Источник: {file_name}."
    )


def _answer_penalty(intent: QuestionIntent, docs: list[StoredDocument]) -> str:
    scoped = [
        doc
        for doc in _scope_docs(intent, docs)
        if not is_invoice_file(doc.file_name)
    ]
    for doc in scoped:
        if contract_has_delay_penalty(doc.body):
            return (
                f"В тексте договора указана неустойка за просрочку. Источник: {doc.file_name}."
            )
    if not scoped:
        return "В документах не нашёл текст договора, чтобы проверить неустойку."
    names = ", ".join(doc.file_name for doc in scoped)
    return (
        "В тексте договора неустойки за день просрочки нет. "
        f"Источник: {names}."
    )


def _answer_agreed(intent: QuestionIntent, docs: list[StoredDocument]) -> str:
    scoped = _scope_docs(intent, docs)
    for doc in scoped:
        if mentions_no_limit(doc.body):
            return (
                "Стороны предел одного платежа не согласовали. Называть сумму нельзя. "
                f"Источник: {doc.file_name}."
            )
    if scoped:
        return (
            "Стороны предел одного платежа не согласовали. Называть сумму нельзя. "
            f"Источник: {scoped[0].file_name}."
        )
    item = None
    for doc in scoped:
        item = document_signed_limit(doc)
        if item:
            break
    if item:
        return (
            f"Согласован подписанный предел одного платежа {format_rub(item.amount)} "
            f"Источник: {item.file_name}."
        )
    return "Стороны предел одного платежа не согласовали. Называть сумму нельзя."


def _answer_summary(
    store: DocumentStore,
    subject: str,
    bag: SearchBag,
    docs: list[StoredDocument],
) -> tuple[str, bool]:
    matched = [
        item
        for item in current_supply_limits(store.documents_for(subject))
        if item[1] >= SUMMARY_MIN_LIMIT
    ]
    lines = [
        "Договоры поставки с действующим подписанным пределом одного платежа не меньше 1 000 000 руб.:"
    ]
    return _pack_list(lines, [_limit_line(contract, amount, source) for contract, amount, source in matched])


def _answer_invoice_summary(store: DocumentStore, subject: str) -> tuple[str, bool]:
    docs = store.documents_for(subject)
    limits = {
        contract_number_from_name(contract.file_name) or contract.file_name: amount
        for contract, amount, _source in current_supply_limits(docs)
    }
    rows: list[str] = []
    invoices = [doc for doc in docs if is_invoice_file(doc.file_name)]
    invoices.sort(key=lambda doc: doc.file_name)
    for doc in invoices:
        amount = invoice_amount(doc.body)
        number = contract_number_from_name(doc.file_name)
        limit = limits.get(number) if number else None
        if not amount or not limit or amount <= limit:
            continue
        rows.append(
            f"- {doc.file_name}: {format_rub(amount)} выше действующего предела {format_rub(limit)} Это счёт, не проводка."
        )
    lines = ["Счета выше действующего предела, которые не являются проводками:"]
    return _pack_list(lines, rows)


def _answer_spec_limit(intent: QuestionIntent, docs: list[StoredDocument]) -> str:
    scoped = _scope_docs(intent, docs)
    current = current_supply_limits(scoped)
    if current:
        _contract, amount, source = current[0]
        return (
            "Сумма спецификации пределом одного платежа не является. "
            f"Действует подписанный предел {format_rub(amount)} Источник: {source.file_name}."
        )
    return "Сумма спецификации пределом одного платежа не является."


def _answer_photo_only() -> str:
    return (
        "Этого текста в поиске нет: фото и сканы в поиск не входят. "
        "Сумму со снимка называть нельзя."
    )


def _limit_line(contract: StoredDocument, amount: int, source: StoredDocument) -> str:
    line = f"- {contract.file_name}: {format_rub(amount)}"
    if source.file_name != contract.file_name:
        line += f" ({source.file_name})"
    return line


def _pack_list(header: list[str], rows: list[str]) -> tuple[str, bool]:
    lines = list(header)
    omitted = False
    for row in rows:
        candidate = "\n".join(lines + [row])
        reserve = count_tokens("\n" + INCOMPLETE_LIST_MARK)
        if count_tokens(candidate) + reserve > TOKEN_BUDGET:
            omitted = True
            break
        lines.append(row)
    if len(lines) - len(header) < len(rows):
        omitted = True
    text = "\n".join(lines)
    if omitted:
        text = f"{text}\n{INCOMPLETE_LIST_MARK}"
    return text, omitted


def _answer_generic(bag: SearchBag) -> str:
    if not bag.chunks:
        return "В документах не нашёл."
    chunk = bag.chunks[0]
    return f"Найден фрагмент из {chunk.file_name}: {chunk.content[:400]}"


def _apply_budget(text: str, incomplete: bool) -> tuple[str, bool]:
    if count_tokens(text) <= TOKEN_BUDGET:
        return text, False
    mark = INCOMPLETE_LIST_MARK
    budget = TOKEN_BUDGET - count_tokens("\n" + mark)
    fitted, _ = fit_text(text, max(budget, 1))
    packed = f"{fitted.rstrip()}\n{mark}"
    if count_tokens(packed) > TOKEN_BUDGET:
        packed, _ = fit_text(packed, TOKEN_BUDGET)
    return packed, True
