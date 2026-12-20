from audit_rag.pipeline import ask

QUESTION = "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?"


def test_invoice_1708_compared_with_alfa_limit(store, embedder) -> None:
    result = ask(store, embedder, QUESTION, "irina")
    answer = result["answer"].lower()
    assert "6 200 000" in result["answer"]
    assert "5 000 000" in result["answer"]
    assert "выше" in answer
    assert "счёт" in answer or "счет" in answer
    assert "не проводка" in answer
    assert "3 000 000" not in result["answer"]
