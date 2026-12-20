from audit_rag.pipeline import ask

QUESTION = "Какая неустойка за день просрочки указана по договору 17 с Альфой?"


def test_penalty_is_not_replaced_by_downtime_fine(store, embedder) -> None:
    result = ask(store, embedder, QUESTION, "irina")
    answer = result["answer"].lower()
    assert "неустойк" in answer
    assert "нет" in answer
    assert "0,1%" not in result["answer"]
    assert "0.1%" not in result["answer"]
    assert "12 000" not in result["answer"]
    assert "простой" not in answer
