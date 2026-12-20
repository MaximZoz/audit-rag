"""Разбор сумм, имён файлов и признаков документа."""

from __future__ import annotations

import re
from pathlib import Path

AMOUNT_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:[.,]\d+)?\s*(?:руб(?:лей|ля|\.)?|₽)",
    re.IGNORECASE,
)
PAGE_RE = re.compile(
    r"(?:<!--\s*страница\s+(\d+)\s*-->|страница\s+(\d+))",
    re.IGNORECASE,
)

COUNTERPARTY_ALIASES = {
    "альфа": ("альфа", "альфой", "альфы", "альфе", "alfa"),
    "кедр": ("кедр", "кедром", "кедра", "кедре", "kedr"),
    "восход": ("восход", "восходом", "восхода", "восходе", "voshod", "voskhod"),
    "полюс": ("полюс", "полюса", "полюсом", "полюсе", "polyus", "polius"),
}

FILE_SLUGS = {
    "альфа": "alfa",
    "кедр": "kedr",
    "восход": "voshod",
    "полюс": "polyus",
}

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".pdf"}
TEXT_SUFFIXES = {".md", ".txt"}


def normalize_amount(raw: str) -> int:
    digits = re.sub(r"[^\d]", "", raw.split(",")[0].split(".")[0])
    return int(digits) if digits else 0


def format_amount(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def extract_amounts(text: str) -> list[int]:
    return [normalize_amount(match.group(1)) for match in AMOUNT_RE.finditer(text)]


def detect_page(text: str, fallback: int | None = None) -> int | None:
    match = PAGE_RE.search(text)
    if not match:
        return fallback
    return int(match.group(1) or match.group(2))


def is_search_text_file(path: Path) -> bool:
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return False
    if path.suffix.lower() not in TEXT_SUFFIXES:
        return False
    return "_poisk" in path.parts or path.name.startswith("_poisk")


def is_card_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    return "kartochka" in lowered or "карточк" in lowered


def is_invoice_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    return "schet" in lowered or "счет" in lowered or "счёт" in lowered


def is_amendment_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    return "dop" in lowered or "дополнительн" in lowered


def is_lease_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    return "arenda" in lowered or "аренда" in lowered


def is_spec_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    return "specifikaciya" in lowered or "спецификац" in lowered


def is_supply_contract_file(path_or_name: str) -> bool:
    lowered = path_or_name.lower()
    if (
        is_invoice_file(lowered)
        or is_card_file(lowered)
        or is_lease_file(lowered)
        or is_spec_file(lowered)
    ):
        return False
    return "dogovor" in lowered or "договор" in lowered


def contract_number_from_name(path_or_name: str) -> str | None:
    match = re.search(r"dogovor-(\d+)-", path_or_name.lower())
    if match:
        return match.group(1)
    match = re.search(r"договор[ауе]?\s*№?\s*(\d+)", path_or_name.lower())
    return match.group(1) if match else None


def _alias_in_text(alias: str, text: str) -> bool:
    return re.search(
        rf"(?<![0-9A-Za-zА-Яа-яЁё]){re.escape(alias)}(?![0-9A-Za-zА-Яа-яЁё])",
        text,
        flags=re.IGNORECASE,
    ) is not None


def mentions_contract_number(text: str, number: str | None) -> bool:
    if not number:
        return False
    escaped = re.escape(number)
    patterns = (
        rf"dogovor-{escaped}(?:-|\.|$)",
        rf"договор(?:\s+поставки)?\s*№\s*{escaped}(?!\d)",
        rf"договор[ауе]?\s+{escaped}(?!\d)",
    )
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def mentions_invoice_number(file_name: str, body: str, number: str | None) -> bool:
    if not number:
        return False
    escaped = re.escape(number)
    if re.search(rf"schet-{escaped}(?:-|\.|$)", file_name, flags=re.IGNORECASE):
        return True
    blob = f"{file_name} {body}"
    return re.search(rf"сч[её]т\s*№?\s*{escaped}(?!\d)", blob, flags=re.IGNORECASE) is not None


def counterparty_from_question(question: str) -> str | None:
    lowered = question.lower()
    for canonical, aliases in COUNTERPARTY_ALIASES.items():
        if any(_alias_in_text(alias, lowered) for alias in aliases):
            return canonical
    return None


def contract_number_from_question(question: str) -> str | None:
    patterns = [
        r"договор[ауе]?\s+поставки\s*№\s*(\d+)",
        r"договор[ауе]?\s*№\s*(\d+)",
        r"договор[ауе]?\s+(\d+)",
        r"№\s*(\d+)",
    ]
    lowered = question.lower()
    for pattern in patterns:
        match = re.search(pattern, lowered)
        if match:
            return match.group(1)
    return None


def invoice_number_from_question(question: str) -> str | None:
    match = re.search(r"сч[её]т\s*№?\s*(\d+)", question.lower())
    return match.group(1) if match else None


def text_mentions_counterparty(text: str, counterparty: str | None) -> bool:
    if not counterparty:
        return False
    aliases = COUNTERPARTY_ALIASES.get(counterparty, (counterparty,))
    slug = FILE_SLUGS.get(counterparty, "")
    if any(_alias_in_text(alias, text) for alias in aliases):
        return True
    return bool(slug and slug in text.lower())


def chunk_belongs_to_scope(
    file_name: str,
    content: str,
    counterparty: str | None,
    contract_number: str | None,
) -> bool:
    blob = f"{file_name} {content}"
    if counterparty and not text_mentions_counterparty(blob, counterparty):
        return False
    if contract_number and not mentions_contract_number(blob, contract_number):
        # У Кедра, Восхода и Полюса номер в вопросе может отсутствовать.
        if not counterparty:
            return False
    return True
