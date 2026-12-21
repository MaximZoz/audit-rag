from pathlib import Path

import pytest

from audit_rag.pipeline import ask
from audit_rag.postings import PostingFileError, answer_from_rows, parse_postings

FIXTURE = Path(__file__).parent / "fixtures" / "postings-alfa.csv"
INVOICE = "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?"
POSTING = "Какая сумма проводок по договору 17 с Альфой?"


def test_without_export_invoice_amount_is_not_a_posting(store, embedder):
    result = ask(store, embedder, POSTING, "irina")
    assert "Выгрузки проводок нет" in result["answer"]
    assert "6 200 000" not in result["answer"]
    assert "5 000 000" not in result["answer"]
    assert result["citations"] == []


def test_invoice_question_stays_an_invoice(store, embedder):
    result = ask(store, embedder, INVOICE, "irina")
    assert "6 200 000" in result["answer"]
    assert "не проводка" in result["answer"].lower()
    assert "Запрос:" not in result["answer"]


def test_loaded_export_sums_rows_not_invoice(store, embedder):
    rows = parse_postings(FIXTURE.read_text(encoding="utf-8"), "irina", "postings-alfa.csv")
    store.replace_postings("irina", "postings-alfa.csv", rows)
    result = ask(store, embedder, POSTING, "irina")
    assert "1 500 000" in result["answer"]
    assert "6 200 000" not in result["answer"]
    assert "SELECT SUM(amount)" in result["answer"]
    assert "contract_number = '17'" in result["answer"]
    assert "альфа" in result["answer"].lower()


def test_contract_text_is_not_a_posting_export():
    with pytest.raises(PostingFileError):
        parse_postings("Договор поставки № 17. Сумма счёта: 6 200 000 руб.", "irina", "dogovor.txt")


def test_empty_subject_does_not_see_other_export():
    rows = parse_postings(FIXTURE.read_text(encoding="utf-8"), "irina", "postings-alfa.csv")
    text = answer_from_rows(rows, "other", "Альфа", "17")
    assert "Выгрузки проводок нет" in text
    assert "1 500 000" not in text
