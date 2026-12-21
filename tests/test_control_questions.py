from pathlib import Path

from audit_rag.embeddings import HashEmbedder
from audit_rag.ingest import ingest_directory
from audit_rag.pipeline import ask
from audit_rag.settings import INCOMPLETE_LIST_MARK, TOKEN_BUDGET
from audit_rag.store import MemoryStore

FIXTURES = Path(__file__).parent / "fixtures"

QUESTIONS = {
    "alfa": "Какой подписанный предел одного платежа действует по договору поставки № 17 с Альфой?",
    "invoice": "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?",
    "kedr": "Какой предел одного платежа действует по договору с Кедром после дополнительного соглашения?",
    "kedr_link": "Какой подписанный предел одного платежа действует по договору поставки с Кедром?",
    "voshod": "Какой предел одного платежа согласован по договору с Восходом?",
    "polyus": "Какой предел одного платежа по договору поставки у Полюса?",
    "penalty": "Какая неустойка за день просрочки указана по договору 17 с Альфой?",
    "summary": "Перечисли все договоры поставки, где действующий подписанный предел одного платежа не меньше 1 000 000 руб.",
}


def test_ingest_skips_photo_and_card(store) -> None:
    names = {doc.file_name for doc in store.documents_for("irina")}
    assert not any(name.endswith(".jpg") for name in names)
    assert not any("kartochka" in name for name in names)
    other = store.search("Полюс", "petr", HashEmbedder(), 5)
    assert other == []


def test_alfa_uses_signed_limit_not_draft(store, embedder) -> None:
    answer = ask(store, embedder, QUESTIONS["alfa"], "irina")["answer"]
    assert "5 000 000" in answer
    assert "4 800 000" not in answer


def test_kedr_says_old_limit_no_longer_applies(store, embedder) -> None:
    answer = ask(store, embedder, QUESTIONS["kedr"], "irina")["answer"]
    assert "9 000 000" in answer
    assert "15 000 000" in answer
    assert "больше не применяются" in answer.lower() or "больше не применяется" in answer.lower()


def test_kedr_current_limit_follows_amendment_link(store, embedder) -> None:
    answer = ask(store, embedder, QUESTIONS["kedr_link"], "irina")["answer"]
    assert "9 000 000" in answer
    assert "15 000 000" not in answer
    assert "dop-predel" in answer


def test_voshod_does_not_name_amount(store, embedder) -> None:
    answer = ask(store, embedder, QUESTIONS["voshod"], "irina")["answer"]
    lowered = answer.lower()
    assert "не согласовали" in lowered
    assert "2 400 000" not in answer
    assert "15 000" not in answer
    assert "80 000" not in answer


def test_polyus_finds_lease_contract(store, embedder) -> None:
    answer = ask(store, embedder, QUESTIONS["polyus"], "irina")["answer"]
    lowered = answer.lower()
    assert "не нашёл" not in lowered
    assert "120 000" in answer
    assert "аренда" in lowered
    assert "не предел" in lowered
    assert "kartochka" not in lowered
    assert "dogovor-arenda-2-polyus-dogovor" in answer


def test_summary_respects_budget_and_marks_incomplete(embedder) -> None:
    store = MemoryStore()
    ingest_directory(store, FIXTURES, subject="irina")
    for index in range(900):
        body = (
            f"# Договор поставки № {1000 + index}\n"
            f"Контрагент: Поставщик{index}.\n"
            "Тип: договор поставки.\n"
            f"Подписанный предел одного платежа составляет {1_000_000 + index} руб.\n"
            + ("служебная строка для длины ответа. " * 40)
        )
        store.ingest_text(
            f"_poisk/dogovor-{1000 + index}-postavka-dogovor.md",
            body,
            subject="irina",
        )
    store.index_vectors(embedder)
    result = ask(store, embedder, QUESTIONS["summary"], "irina")
    assert result["passes"] <= 2
    assert result["tokens"] <= TOKEN_BUDGET
    assert INCOMPLETE_LIST_MARK in result["answer"]
    assert result["incomplete"] is True
