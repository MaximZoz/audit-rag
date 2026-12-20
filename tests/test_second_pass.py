from audit_rag.intent import parse_intent
from audit_rag.pipeline import ask
from audit_rag.search import needs_second_pass, retrieve
from audit_rag.store import StoredChunk

INVOICE_QUESTION = (
    "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?"
)


def test_foreign_signed_limit_phrase_does_not_cancel_second_pass() -> None:
    intent = parse_intent(INVOICE_QUESTION)
    first_pass = [
        StoredChunk(
            chunk_id=1,
            document_id=1,
            file_name="_poisk/dogovor-17-alfa-schet-1708.md",
            position=0,
            content="Счёт 1708. Сумма счёта: 6 200 000 руб. Это счёт, не проводка.",
            page=None,
        ),
        StoredChunk(
            chunk_id=2,
            document_id=2,
            file_name="_poisk/dogovor-88-vektor-dogovor.md",
            position=0,
            content="Подписанный предел одного платежа составляет 3 000 000 руб.",
            page=None,
        ),
    ]
    assert needs_second_pass(intent, first_pass) is True


def test_second_pass_loads_alfa_contract_for_invoice(store, embedder) -> None:
    intent = parse_intent(INVOICE_QUESTION)
    bag = retrieve(store, embedder, intent, "irina")
    names = {chunk.file_name for chunk in bag.chunks}
    assert any("schet-1708" in name for name in names)
    assert any("dogovor-17-alfa-dogovor" in name for name in names)
    assert bag.passes <= 2
    result = ask(store, embedder, INVOICE_QUESTION, "irina")
    assert result["passes"] <= 2
    assert "5 000 000" in result["answer"]
