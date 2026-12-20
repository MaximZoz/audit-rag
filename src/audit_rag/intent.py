"""Разбор контрольного вопроса: договор, сторона, вид ответа."""

from __future__ import annotations

from dataclasses import dataclass

from audit_rag.textutil import (
    contract_number_from_question,
    counterparty_from_question,
    invoice_number_from_question,
)


@dataclass(frozen=True)
class QuestionIntent:
    raw: str
    kind: str
    counterparty: str | None
    contract_number: str | None
    invoice_number: str | None


def parse_intent(question: str) -> QuestionIntent:
    lowered = question.lower()
    counterparty = counterparty_from_question(question)
    contract_number = contract_number_from_question(question)
    invoice_number = invoice_number_from_question(question)
    kind = "other"
    if ("какие счет" in lowered or "какие счёт" in lowered) and "выше" in lowered and "предел" in lowered:
        kind = "invoice_summary"
    elif "перечисли" in lowered and "договор" in lowered:
        kind = "summary"
    elif "спецификац" in lowered:
        kind = "spec_limit"
    elif "снимк" in lowered or "скан" in lowered or "фото" in lowered:
        kind = "photo_only"
    elif invoice_number or ("счёт" in lowered or "счет" in lowered):
        kind = "invoice_vs_limit"
    elif "неустойк" in lowered:
        kind = "penalty"
    elif "дополнительн" in lowered:
        kind = "amendment_limit"
    elif "полюс" in lowered:
        kind = "polyus_limit"
    elif "согласован" in lowered:
        kind = "agreed_limit"
    elif "предел" in lowered:
        kind = "signed_limit"
    return QuestionIntent(
        raw=question,
        kind=kind,
        counterparty=counterparty,
        contract_number=contract_number,
        invoice_number=invoice_number,
    )
