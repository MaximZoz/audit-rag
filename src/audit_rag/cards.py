"""Карточка документа: поля из текста, без догадки модели."""

from __future__ import annotations

import re
from dataclasses import dataclass

from audit_rag.textutil import (
    COUNTERPARTY_ALIASES,
    FILE_SLUGS,
    contract_number_from_name,
    format_amount,
    is_amendment_file,
    is_invoice_file,
    is_lease_file,
    is_spec_file,
    normalize_amount,
)

FIELD_TITLES = {
    "document_type": "Тип документа",
    "contract_number": "Номер",
    "document_date": "Дата",
    "counterparty": "Сторона",
    "inn": "ИНН",
    "amount": "Сумма",
    "currency": "Валюта",
    "subject": "Предмет",
    "payment_limit": "Предел платежа",
    "source_file": "Файл-источник",
}

LOW_WARNING = "нужно проверить вручную"
DRAFT_MARKERS = ("неподписан", "черновик", "черновике")
UNCERTAIN_MARKERS = ("возможно", "около", "примерно", "неясно", "кажется")
DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")
INN_RE = re.compile(r"\bИНН[:\s]*(\d{10}|\d{12})\b", re.IGNORECASE)
WEAK_INN_RE = re.compile(r"\bИНН[:\s]*(\d{3,9}|\d{11}|\d{13,})\b", re.IGNORECASE)
NUMBER_RE = re.compile(
    r"(?:договор(?:\s+поставки|\s+аренды)?|сч[её]т|спецификац\w*|соглашени\w*)\s*№\s*(\d+)",
    re.IGNORECASE,
)
PARTY_RE = re.compile(
    r"(?:контрагент|сторона)\s*[:\-]\s*([^\n.]{2,80})",
    re.IGNORECASE,
)
ORG_RE = re.compile(r"ООО\s*[«\"]([^»\"]+)[»\"]", re.IGNORECASE)
KIND_RE = re.compile(r"\bВид\s*:\s*([^\n.]{2,40})", re.IGNORECASE)
TYPE_LINE_RE = re.compile(r"\bТип\s*:\s*([^\n.]{2,60})", re.IGNORECASE)
SUBJECT_RE = re.compile(r"\bПредмет\s*:\s*([^\n]{3,160})", re.IGNORECASE)
LIMIT_RE = re.compile(
    r"(?:подписанный\s+)?предел(?:\s+одного)?\s+платежа.{0,140}?составляет\s*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
    r"|сумма одного платежа не превышает\s*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)"
    r"|заменяет\s+подписанный предел одного платежа\s+на\s*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    re.IGNORECASE | re.DOTALL,
)
SPEC_AMOUNT_RE = re.compile(
    r"цена спецификации\s*[:\s]*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    re.IGNORECASE,
)
CONTRACT_AMOUNT_RE = re.compile(
    r"(?:сумма договора|цена договора|стоимость договора)\s*[:\s]*"
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    re.IGNORECASE,
)


@dataclass
class CardField:
    entity_type: str
    title: str
    value: str
    confidence: str
    warning: str = ""


def extract_card(file_name: str, body: str) -> list[CardField]:
    text = body or ""
    fields: list[CardField] = []
    _add(fields, _document_type(file_name, text))
    _add(fields, _contract_number(file_name, text))
    _add(fields, _document_date(text))
    _add(fields, _counterparty(file_name, text))
    _add(fields, _inn(text))
    amount = _amount(file_name, text)
    limit = _payment_limit(file_name, text)
    _add(fields, amount)
    _add(fields, _currency(text, amount, limit))
    _add(fields, _subject(text))
    _add(fields, limit)
    fields.append(
        CardField("source_file", FIELD_TITLES["source_file"], file_name, "high")
    )
    return fields


def card_facts(fields: list[CardField]) -> list[CardField]:
    return [item for item in fields if item.confidence == "high"]


def card_warnings(fields: list[CardField]) -> list[CardField]:
    return [item for item in fields if item.confidence == "low"]


def replace_card(cur, document_id: int, file_name: str, body: str) -> None:
    cur.execute("DELETE FROM entities WHERE document_id = %s", (document_id,))
    for item in extract_card(file_name, body):
        cur.execute(
            """
            INSERT INTO entities (document_id, chunk_id, entity_type, value, confidence)
            VALUES (%s, NULL, %s, %s, %s)
            """,
            (document_id, item.entity_type, item.value, item.confidence),
        )


def clear_card(cur, document_id: int) -> None:
    cur.execute("DELETE FROM entities WHERE document_id = %s", (document_id,))


def _add(fields: list[CardField], item: CardField | None) -> None:
    if item is not None and item.value:
        fields.append(item)


def _field(entity_type: str, value: str, confidence: str) -> CardField:
    warning = LOW_WARNING if confidence == "low" else ""
    return CardField(entity_type, FIELD_TITLES[entity_type], value, confidence, warning)


def _heading(text: str) -> str:
    for line in text.splitlines():
        cleaned = line.strip().lstrip("#").strip().lower()
        if cleaned:
            return cleaned
    return ""


def _sentence(text: str, start: int, end: int) -> str:
    left = max(text.rfind("\n", 0, start), text.rfind(".", 0, start))
    right_candidates = [pos for pos in (text.find("\n", end), text.find(".", end)) if pos >= 0]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 : right + 1]


def _window(text: str, start: int, end: int, radius: int = 80) -> str:
    return text[max(0, start - radius) : min(len(text), end + radius)]


def _is_draft(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in DRAFT_MARKERS)


def _is_uncertain(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in UNCERTAIN_MARKERS)


def _document_type(file_name: str, text: str) -> CardField | None:
    lowered = text.lower()
    name = file_name.lower()
    kind = KIND_RE.search(text)
    typed = TYPE_LINE_RE.search(text)
    explicit = (typed.group(1) if typed else "") or (kind.group(1) if kind else "")
    explicit_l = explicit.lower()
    if "аренда" in explicit_l or "договор аренды" in lowered or is_lease_file(name):
        if "аренда" in lowered or "аренда" in explicit_l or is_lease_file(name):
            confidence = "high" if ("аренда" in lowered or "аренда" in explicit_l) else "low"
            return _field("document_type", "аренда", confidence)
    head = _heading(text)
    if is_invoice_file(name) or re.search(r"^#?\s*сч[её]т\b", text, re.IGNORECASE | re.MULTILINE):
        confidence = "high" if re.search(r"сч[её]т", text, re.IGNORECASE) else "low"
        return _field("document_type", "счёт", confidence)
    if is_spec_file(name) or "спецификац" in head:
        confidence = "high" if "спецификац" in lowered else "low"
        return _field("document_type", "спецификация", confidence)
    if is_amendment_file(name) or "дополнительн" in head:
        confidence = "high" if "дополнительн" in lowered else "low"
        return _field("document_type", "дополнительное соглашение", confidence)
    if "поставк" in explicit_l or "договор поставки" in lowered:
        return _field("document_type", "договор поставки", "high")
    if "услуг" in explicit_l:
        return _field("document_type", "договор услуг", "high")
    if explicit:
        return _field("document_type", explicit.strip(), "high")
    if re.search(r"договор", text, re.IGNORECASE):
        return _field("document_type", "договор", "high")
    if "dogovor" in name or "договор" in name:
        return _field("document_type", "договор", "low")
    return None


def _contract_number(file_name: str, text: str) -> CardField | None:
    match = NUMBER_RE.search(text)
    if match:
        window = _window(text, match.start(), match.end())
        confidence = "low" if _is_uncertain(window) else "high"
        return _field("contract_number", match.group(1), confidence)
    named = contract_number_from_name(file_name)
    if named:
        return _field("contract_number", named, "low")
    loose = re.search(r"№\s*(\d+)", text)
    if loose:
        return _field("contract_number", loose.group(1), "low")
    return None


def _document_date(text: str) -> CardField | None:
    labeled = re.search(
        r"(?:дата|от)\s*[:\s]*(\d{2}\.\d{2}\.\d{4})",
        text,
        flags=re.IGNORECASE,
    )
    if labeled:
        window = _window(text, labeled.start(), labeled.end())
        confidence = "low" if _is_uncertain(window) else "high"
        return _field("document_date", labeled.group(1), confidence)
    dates = DATE_RE.findall(text)
    if len(dates) == 1:
        return _field("document_date", dates[0], "low")
    return None


def _counterparty(file_name: str, text: str) -> CardField | None:
    labeled = PARTY_RE.search(text)
    if labeled:
        value = labeled.group(1).strip(" .;\r")
        window = _window(text, labeled.start(), labeled.end())
        confidence = "low" if _is_uncertain(window) else "high"
        return _field("counterparty", value, confidence)
    org = ORG_RE.search(text)
    if org:
        return _field("counterparty", org.group(1).strip(), "high")
    lowered = f"{file_name} {text}".lower()
    for canonical, aliases in COUNTERPARTY_ALIASES.items():
        if any(alias in lowered for alias in aliases):
            in_text = any(alias in text.lower() for alias in aliases)
            return _field("counterparty", canonical.capitalize(), "high" if in_text else "low")
    for canonical, slug in FILE_SLUGS.items():
        if slug and slug in file_name.lower():
            return _field("counterparty", canonical.capitalize(), "low")
    return None


def _inn(text: str) -> CardField | None:
    match = INN_RE.search(text)
    if match:
        window = _window(text, match.start(), match.end())
        confidence = "low" if _is_uncertain(window) else "high"
        return _field("inn", match.group(1), confidence)
    weak = WEAK_INN_RE.search(text)
    if weak:
        return _field("inn", weak.group(1), "low")
    return None


def _amount(file_name: str, text: str) -> CardField | None:
    name = file_name.lower()
    from audit_rag.facts import invoice_amount, lease_monthly_amount

    head = _heading(text)
    if is_invoice_file(name) or re.search(r"^#?\s*сч[её]т\b", text, re.IGNORECASE | re.MULTILINE):
        value = invoice_amount(text)
        if value:
            return _field("amount", _rub(value), "high")
        return None
    if is_lease_file(name) or re.search(r"\bвид\s*:\s*аренда\b", text, re.IGNORECASE) or "тип: аренда" in head:
        value = lease_monthly_amount(text)
        if value:
            return _field("amount", f"{_rub(value)} в месяц", "high")
        return None
    if is_spec_file(name) or "спецификац" in head:
        match = SPEC_AMOUNT_RE.search(text)
        if match:
            return _field("amount", _rub(normalize_amount(match.group(1))), "high")
        return None
    match = CONTRACT_AMOUNT_RE.search(text)
    if match:
        window = _window(text, match.start(), match.end())
        if _is_draft(window) or _is_uncertain(window):
            return _field("amount", _rub(normalize_amount(match.group(1))), "low")
        return _field("amount", _rub(normalize_amount(match.group(1))), "high")
    return None


def _payment_limit(file_name: str, text: str) -> CardField | None:
    name = file_name.lower()
    lowered = text.lower()
    if is_invoice_file(name) or is_lease_file(name) or is_spec_file(name):
        return None
    if re.search(r"\bвид\s*:\s*аренда\b", lowered) or re.search(
        r"тип\s*:\s*аренда", lowered
    ):
        return None
    from audit_rag.facts import mentions_no_limit

    if mentions_no_limit(text):
        return None
    found: list[tuple[int, str]] = []
    for match in LIMIT_RE.finditer(text):
        raw = next(group for group in match.groups() if group)
        sentence = _sentence(text, match.start(), match.end())
        if _is_draft(sentence):
            continue
        if "не является пределом" in sentence.lower() or "не входят" in sentence.lower():
            continue
        confidence = "low" if _is_uncertain(sentence) else "high"
        found.append((normalize_amount(raw), confidence))
    if not found:
        return None
    amount, confidence = found[-1]
    return _field("payment_limit", _rub(amount), confidence)


def _currency(text: str, amount: CardField | None, limit: CardField | None) -> CardField | None:
    if not amount and not limit:
        return None
    if re.search(r"руб|₽", text, re.IGNORECASE):
        return _field("currency", "руб.", "high")
    return None


def _subject(text: str) -> CardField | None:
    match = SUBJECT_RE.search(text)
    if not match:
        return None
    value = match.group(1).strip(" .;")
    if not value or value.endswith("."):
        value = value.rstrip(".")
    if len(value) < 3:
        return None
    window = _window(text, match.start(), match.end())
    confidence = "low" if _is_uncertain(window) else "high"
    return _field("subject", value, confidence)


def _rub(amount: int) -> str:
    return f"{format_amount(amount)} руб."
