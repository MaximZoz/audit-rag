import json
from pathlib import Path

import pytest

from audit_rag.pipeline import ask

GOLDEN = json.loads((Path(__file__).parents[1] / "eval" / "golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", GOLDEN["questions"], ids=[item["id"] for item in GOLDEN["questions"]])
def test_golden_answer(store, embedder, case) -> None:
    result = ask(store, embedder, case["question"], case["subject"])
    answer = result["answer"]
    lowered = answer.lower()
    assert result["passes"] <= 2
    assert result["tokens"] <= 8000
    for text in case["must_include"]:
        assert text.lower() in lowered, f"{case['id']}: нет «{text}» в ответе: {answer}"
    for text in case["must_not_include"]:
        assert text.lower() not in lowered, f"{case['id']}: лишнее «{text}» в ответе: {answer}"
    if case.get("source"):
        cited = " ".join(
            [answer] + [item.get("file_name", "") for item in result.get("citations") or []]
        )
        assert case["source"] in cited
