"""Извлечение фактов из найденного текста. Сумму берём из фрагмента, не из вопроса."""

from __future__ import annotations

import re
from dataclasses import dataclass

from audit_rag.store import StoredChunk, StoredDocument
from audit_rag.textutil import (
    contract_number_from_name,
    extract_amounts,
    format_amount,
    is_amendment_file,
    is_invoice_file,
    is_lease_file,
    is_spec_file,
    is_supply_contract_file,
)

DRAFT_MARKERS = ("неподписан", "черновик", "черновике")
SIGNED_MARKERS = ("подписанный предел", "подписанн")
LIMIT_MARKERS = ("предел одного платежа", "предел платежа")
NO_LIMIT_MARKERS = (
    "предел не согласовали",
    "предел одного платежа не согласован",
    "стороны предел не согласовали",
    "не согласовали предел",
)
PENALTY_MARKERS = ("неустойк",)
DELAY_MARKERS = ("просрочк",)
DOWNTIME_MARKERS = ("простой", "простое", "транспорта")


@dataclass
class SignedLimit:
    amount: int
    file_name: str
    page: int | None
    snippet: str


def window(text: str, index: int, radius: int = 180) -> str:
    start = max(0, index - radius)
    end = min(len(text), index + radius)
    return text[start:end]


def is_draft_context(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in DRAFT_MARKERS)


def signed_limit_from_text(text: str, file_name: str, page: int | None) -> SignedLimit | None:
    lowered = text.lower()
    if is_draft_context(text) and "подписанный предел" not in lowered:
        return None
    for marker in ("подписанный предел одного платежа составляет", "подписанный предел"):
        idx = lowered.find(marker)
        if idx < 0:
            continue
        piece = text[idx : idx + 220]
        if is_draft_context(piece) and "подписанный предел" not in piece.lower():
            continue
        amounts = extract_amounts(piece)
        if amounts:
            return SignedLimit(amounts[0], file_name, page, piece.strip())
    if any(marker in lowered for marker in LIMIT_MARKERS) and "подписан" in lowered:
        amounts = extract_amounts(text)
        if amounts and not is_draft_context(text):
            return SignedLimit(amounts[0], file_name, page, text[:240])
    return None


def signed_limits_from_chunks(chunks: list[StoredChunk]) -> list[SignedLimit]:
    found: list[SignedLimit] = []
    seen: set[tuple[str, int]] = set()
    for chunk in chunks:
        if is_invoice_file(chunk.file_name):
            continue
        item = signed_limit_from_text(chunk.content, chunk.file_name, chunk.page)
        if not item:
            continue
        key = (item.file_name, item.amount)
        if key in seen:
            continue
        seen.add(key)
        found.append(item)
    return found


def document_signed_limit(doc: StoredDocument) -> SignedLimit | None:
    if (
        is_invoice_file(doc.file_name)
        or is_lease_file(doc.file_name)
        or is_spec_file(doc.file_name)
    ):
        return None
    # Черновик на ранней странице не должен перебить подписанную сумму ниже.
    pages = re.split(r"(?=<!--\s*страница\s+\d+\s*-->)", doc.body, flags=re.IGNORECASE)
    signed: list[SignedLimit] = []
    for page_text in pages or [doc.body]:
        item = signed_limit_from_text(page_text, doc.file_name, None)
        if item:
            signed.append(item)
    if signed:
        return signed[-1]
    return signed_limit_from_text(doc.body, doc.file_name, None)


def _amount_after(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    amounts = extract_amounts(match.group(0))
    return amounts[0] if amounts else None


def invoice_amount(text: str) -> int | None:
    found = _amount_after(
        text,
        r"(?:на сумму|сумма сч[её]та)\s*[:\s]*\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
        r"|(?:на сумму|сумма сч[её]та)\s*[:\s]*\d+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    )
    if found:
        return found
    amounts = extract_amounts(text)
    return amounts[0] if amounts else None


def contract_has_delay_penalty(text: str) -> bool:
    sentences = re.split(r"[.\n;]+", text.lower())
    for sentence in sentences:
        if not any(marker in sentence for marker in PENALTY_MARKERS):
            continue
        if not any(marker in sentence for marker in DELAY_MARKERS):
            continue
        if re.search(r"\bне\s+неустойк", sentence) or "нет неустойк" in sentence:
            continue
        if any(marker in sentence for marker in DOWNTIME_MARKERS):
            continue
        return True
    return False


def mentions_no_limit(text: str) -> bool:
    lowered = text.lower()
    if any(marker in lowered for marker in NO_LIMIT_MARKERS):
        return True
    return "предел" in lowered and "не соглас" in lowered


def lease_monthly_amount(text: str) -> int | None:
    lowered = text.lower()
    if "аренда" not in lowered and "месяц" not in lowered:
        return None
    found = _amount_after(
        text,
        r"(?:ежемесячная арендная плата|плата по договору аренды|арендная плата).{0,120}?"
        r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
        r"|(?:ежемесячная арендная плата|плата по договору аренды|арендная плата).{0,120}?"
        r"\d+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    )
    if found:
        return found
    amounts = extract_amounts(text)
    return amounts[0] if amounts else None


def amendment_limit(text: str) -> int | None:
    """Новый предел берём только из фразы, которая его назначает."""
    found = _amount_after(
        text,
        r"(?:заменяет\s+)?подписанный предел одного платежа(?:\s+составляет|\s+на)\s*"
        r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
        r"|(?:заменяет\s+)?подписанный предел одного платежа(?:\s+составляет|\s+на)\s*"
        r"\d+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
        r"|предел одного платежа составляет\s*"
        r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
        r"|предел одного платежа составляет\s*"
        r"\d+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    )
    if found:
        return found
    item = signed_limit_from_text(text, "", None)
    if item and "не предел одного платежа" not in text.lower():
        return item.amount
    return None


def format_rub(amount: int) -> str:
    return f"{format_amount(amount)} руб."


def is_supply_document(doc: StoredDocument) -> bool:
    name = doc.file_name.lower()
    body = doc.body.lower()
    if is_lease_file(name) or is_invoice_file(name) or is_spec_file(name):
        return False
    if "поставк" in body or "поставк" in name or is_supply_contract_file(name):
        return "аренда" not in body or "поставк" in body
    return False


def is_amendment_document(doc: StoredDocument) -> bool:
    return is_amendment_file(doc.file_name) or "дополнительн" in doc.body.lower()


def current_supply_limits(
    docs: list[StoredDocument],
) -> list[tuple[StoredDocument, int, StoredDocument]]:
    """Действующий предел: допсоглашение заменяет сумму исходного договора."""
    amendments: dict[str, tuple[StoredDocument, int]] = {}
    contracts: list[StoredDocument] = []
    for doc in docs:
        number = contract_number_from_name(doc.file_name)
        if is_amendment_document(doc):
            amount = amendment_limit(doc.body)
            if number and amount:
                amendments[number] = (doc, amount)
            continue
        if not is_supply_document(doc):
            continue
        if not doc.file_name.lower().endswith("-dogovor.md"):
            continue
        contracts.append(doc)

    current: list[tuple[StoredDocument, int, StoredDocument]] = []
    seen: set[str] = set()
    for doc in contracts:
        number = contract_number_from_name(doc.file_name) or doc.file_name
        if number in seen:
            continue
        seen.add(number)
        if number in amendments:
            source, amount = amendments[number]
            current.append((doc, amount, source))
            continue
        # Допсоглашение без новой суммы предел не меняет.
        item = document_signed_limit(doc)
        if item:
            current.append((doc, item.amount, doc))
    for number, (source, amount) in amendments.items():
        if number in seen:
            continue
        current.append((source, amount, source))
    current.sort(key=lambda item: item[0].file_name)
    return current
