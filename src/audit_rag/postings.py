"""Выгрузка проводок. Цифра берётся из строк базы, не из текста договора или счёта."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

from audit_rag.textutil import format_amount, normalize_amount

AMOUNT_HEADERS = {"amount", "сумма", "sum"}
DATE_HEADERS = {"date", "posted_on", "дата"}
PARTY_HEADERS = {"counterparty", "контрагент", "сторона"}
NUMBER_HEADERS = {"contract_number", "договор", "номер", "номер_договора"}
NOTE_HEADERS = {"note", "назначение", "комментарий"}
CURRENCY_HEADERS = {"currency", "валюта"}


class PostingFileError(ValueError):
    """Файл не похож на табличную выгрузку проводок."""


@dataclass
class Posting:
    subject: str
    posted_on: str
    counterparty: str
    contract_number: str
    amount: int
    currency: str
    note: str
    source_name: str


def parse_postings(text: str, subject: str, source_name: str) -> list[Posting]:
    sample = (text or "").strip()
    if not sample:
        raise PostingFileError("выгрузка пустая")
    if "\n" not in sample and "," not in sample and ";" not in sample:
        raise PostingFileError("это не табличная выгрузка проводок")
    delimiter = ";" if sample.splitlines()[0].count(";") > sample.splitlines()[0].count(",") else ","
    reader = csv.DictReader(io.StringIO(sample), delimiter=delimiter)
    if not reader.fieldnames:
        raise PostingFileError("это не табличная выгрузка проводок")
    columns = {_key(name): name for name in reader.fieldnames if name}
    amount_key = _pick(columns, AMOUNT_HEADERS)
    if not amount_key:
        raise PostingFileError("это не табличная выгрузка проводок")
    date_key = _pick(columns, DATE_HEADERS)
    party_key = _pick(columns, PARTY_HEADERS)
    number_key = _pick(columns, NUMBER_HEADERS)
    note_key = _pick(columns, NOTE_HEADERS)
    currency_key = _pick(columns, CURRENCY_HEADERS)
    rows: list[Posting] = []
    for raw in reader:
        amount_text = (raw.get(amount_key) or "").strip()
        if not amount_text:
            continue
        amount = normalize_amount(amount_text)
        if amount <= 0:
            continue
        rows.append(
            Posting(
                subject=subject,
                posted_on=(raw.get(date_key) or "").strip() if date_key else "",
                counterparty=(raw.get(party_key) or "").strip() if party_key else "",
                contract_number=(raw.get(number_key) or "").strip() if number_key else "",
                amount=amount,
                currency=(raw.get(currency_key) or "").strip() if currency_key else "руб.",
                note=(raw.get(note_key) or "").strip() if note_key else "",
                source_name=source_name,
            )
        )
    if not rows:
        raise PostingFileError("в выгрузке нет сумм")
    return rows


def answer_from_rows(
    rows: list[Posting],
    subject: str,
    counterparty: str | None,
    contract_number: str | None,
) -> str:
    owned = [row for row in rows if row.subject == subject]
    if not owned:
        return (
            "Выгрузки проводок нет. "
            "Сумму из счёта или договора как проводку не подставляю."
        )
    matched = _filter(owned, counterparty, contract_number)
    total = sum(row.amount for row in matched)
    query = display_query(subject, counterparty, contract_number)
    return (
        f"По выгрузке проводок сумма {format_amount(total)} руб. Строк: {len(matched)}.\n"
        f"Запрос: {query}"
    )


def display_query(subject: str, counterparty: str | None, contract_number: str | None) -> str:
    clauses = [f"subject = '{_sql_text(subject)}'"]
    if counterparty:
        clauses.append(f"counterparty ILIKE '{_sql_text(counterparty)}'")
    if contract_number:
        clauses.append(f"contract_number = '{_sql_text(contract_number)}'")
    where = " AND ".join(clauses)
    return f"SELECT SUM(amount) AS total, COUNT(*) AS rows FROM postings WHERE {where}"


def _filter(
    rows: list[Posting],
    counterparty: str | None,
    contract_number: str | None,
) -> list[Posting]:
    found = rows
    if counterparty:
        needle = counterparty.casefold()
        found = [row for row in found if needle in row.counterparty.casefold()]
    if contract_number:
        found = [row for row in found if row.contract_number == contract_number]
    return found


def _key(name: str) -> str:
    return name.strip().lower().replace(" ", "_")


def _pick(columns: dict[str, str], names: set[str]) -> str | None:
    for name in names:
        if name in columns:
            return columns[name]
    return None


def _sql_text(value: str) -> str:
    return value.replace("'", "''")
