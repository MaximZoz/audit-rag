from audit_rag import search
from audit_rag.pipeline import ask
from audit_rag.relations import build_links
from audit_rag.search import SearchBag

KEDR_SIGNED = "Какой подписанный предел одного платежа действует по договору поставки с Кедром?"
KEDR_AMEND = "Какой предел одного платежа действует по договору с Кедром после дополнительного соглашения?"
ALFA_SIGNED = "Какой подписанный предел одного платежа действует по договору поставки № 17 с Альфой?"
INVOICE = "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?"
VOSHOD = "Какой предел одного платежа согласован по договору с Восходом?"


def test_kedr_contract_links_amendment_party_and_card(store) -> None:
    links = build_links(store.documents_for("irina"), "irina")
    pairs = {(link.relation, link.from_id, link.to_id) for link in links}
    assert (
        "amendment_of",
        "dogovor-73-kedr-dop-predel.md",
        "dogovor-73-kedr-dogovor.md",
    ) in pairs or (
        "amendment_of",
        "_poisk/dogovor-73-kedr-dop-predel.md",
        "_poisk/dogovor-73-kedr-dogovor.md",
    ) in pairs
    kedr_files = [link for link in links if "kedr" in link.from_id or "kedr" in link.to_id]
    assert any(link.relation == "party" for link in kedr_files)
    assert any(link.relation == "card" for link in kedr_files)


def test_invoice_1708_links_to_alfa_contract(store) -> None:
    links = build_links(store.documents_for("irina"), "irina")
    invoice_links = [
        link
        for link in links
        if link.relation == "invoice_of" and "1708" in link.from_id
    ]
    assert invoice_links
    assert all("alfa-dogovor" in link.to_id for link in invoice_links)


def test_current_kedr_limit_follows_amendment_link(store, embedder) -> None:
    answer = ask(store, embedder, KEDR_SIGNED, "irina")["answer"]
    assert "9 000 000" in answer
    assert "15 000 000" not in answer
    assert "dop-predel" in answer


def test_kedr_amendment_question_still_names_new_limit(store, embedder) -> None:
    answer = ask(store, embedder, KEDR_AMEND, "irina")["answer"]
    assert "9 000 000" in answer
    assert "15 000 000" in answer


def test_alfa_limit_and_invoice_stay_on_signed_amount(store, embedder) -> None:
    signed = ask(store, embedder, ALFA_SIGNED, "irina")["answer"]
    invoice = ask(store, embedder, INVOICE, "irina")["answer"]
    assert "5 000 000" in signed
    assert "4 800 000" not in signed
    assert "6 200 000" in invoice
    assert "5 000 000" in invoice
    assert "не проводка" in invoice.lower()


def test_graph_does_not_invent_voshod_amount(store, embedder) -> None:
    answer = ask(store, embedder, VOSHOD, "irina")["answer"]
    assert "не согласовали" in answer.lower()
    assert "2 400 000" not in answer


def _doc(store, needle: str):
    found = [doc for doc in store.documents_for("irina") if needle in doc.file_name]
    assert found, needle
    return found[0]


def test_link_adds_kedr_amendment_when_bag_has_only_contract(store) -> None:
    contract = _doc(store, "kedr-dogovor")
    bag = SearchBag()
    bag.merge(store.chunks_for_document(contract.document_id, "irina")[:1])
    search._ensure_linked_documents(store, "irina", bag)
    names = {chunk.file_name for chunk in bag.chunks}
    assert any("kedr-dop-predel" in name for name in names)


def test_without_amendment_link_contract_bag_does_not_gain_amendment(store) -> None:
    contract = _doc(store, "kedr-dogovor")
    bag = SearchBag()
    bag.merge(store.chunks_for_document(contract.document_id, "irina")[:1])
    real_links = store.list_links
    store.list_links = lambda subject: [
        link for link in real_links(subject) if link.relation != "amendment_of"
    ]
    search._ensure_linked_documents(store, "irina", bag)
    names = {chunk.file_name for chunk in bag.chunks}
    assert not any("kedr-dop-predel" in name for name in names)


def _search_only(store, needle: str):
    def search_only(query, subject, embedder, limit, exclude_document_ids=None):
        doc = _doc(store, needle)
        return store.chunks_for_document(doc.document_id, subject)[:limit]

    return search_only


def test_kedr_limit_follows_link_when_search_found_only_contract(store, embedder, monkeypatch) -> None:
    monkeypatch.setattr(store, "search", _search_only(store, "kedr-dogovor"))
    monkeypatch.setattr(search, "_ensure_scope_documents", lambda *args, **kwargs: None)
    answer = ask(store, embedder, KEDR_SIGNED, "irina")["answer"]
    assert "9 000 000" in answer
    assert "15 000 000" not in answer
    assert "dop-predel" in answer


def test_kedr_limit_stays_on_contract_without_amendment_link(store, embedder, monkeypatch) -> None:
    monkeypatch.setattr(store, "search", _search_only(store, "kedr-dogovor"))
    monkeypatch.setattr(search, "_ensure_scope_documents", lambda *args, **kwargs: None)
    real_links = store.list_links
    monkeypatch.setattr(
        store,
        "list_links",
        lambda subject: [link for link in real_links(subject) if link.relation != "amendment_of"],
    )
    answer = ask(store, embedder, KEDR_SIGNED, "irina")["answer"]
    assert "15 000 000" in answer
    assert "9 000 000" not in answer


def test_invoice_1708_follows_link_to_alfa_limit(store, embedder, monkeypatch) -> None:
    monkeypatch.setattr(store, "search", _search_only(store, "schet-1708"))
    monkeypatch.setattr(search, "_ensure_scope_documents", lambda *args, **kwargs: None)
    answer = ask(store, embedder, "Счёт 1708 выше подписанного предела?", "irina")["answer"]
    assert "6 200 000" in answer
    assert "5 000 000" in answer
    assert "5 490 000" not in answer
    assert "alfa-dogovor" in answer


def test_invoice_1708_without_link_does_not_borrow_another_limit(store, embedder, monkeypatch) -> None:
    monkeypatch.setattr(store, "search", _search_only(store, "schet-1708"))
    monkeypatch.setattr(search, "_ensure_scope_documents", lambda *args, **kwargs: None)
    real_links = store.list_links
    monkeypatch.setattr(
        store,
        "list_links",
        lambda subject: [link for link in real_links(subject) if link.relation != "invoice_of"],
    )
    answer = ask(store, embedder, "Счёт 1708 выше подписанного предела?", "irina")["answer"]
    assert "5 000 000" not in answer
    assert "одной из сумм нет" in answer
