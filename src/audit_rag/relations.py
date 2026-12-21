"""Граф связей: договор, допсоглашение, счёт, сторона и карточка."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Protocol

from audit_rag.cards import extract_card
from audit_rag.textutil import (
    contract_number_from_name,
    is_amendment_file,
    is_invoice_file,
)

FILE_PARTY_RE = re.compile(r"dogovor-\d+-([a-z0-9]+)-", re.IGNORECASE)
FAMILY_RELATIONS = {"amendment_of", "invoice_of"}


class LinkedDocument(Protocol):
    file_name: str
    body: str


@dataclass(frozen=True)
class Link:
    subject: str
    relation: str
    from_kind: str
    from_id: str
    to_kind: str
    to_id: str
    source_file: str
    evidence: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def build_links(docs: list[LinkedDocument], subject: str) -> list[Link]:
    links: list[Link] = []
    keyed: dict[tuple[str, str], list[LinkedDocument]] = {}
    for doc in docs:
        number, party, party_evidence = _identity(doc)
        links.append(
            Link(
                subject,
                "card",
                "document",
                doc.file_name,
                "card",
                doc.file_name,
                doc.file_name,
                "карточка собрана из текста этого файла",
            )
        )
        if party:
            links.append(
                Link(
                    subject,
                    "party",
                    "document",
                    doc.file_name,
                    "party",
                    party,
                    doc.file_name,
                    party_evidence,
                )
            )
        if number and party:
            keyed.setdefault((number, party), []).append(doc)

    for (number, party), group in keyed.items():
        contracts = [doc for doc in group if _is_contract(doc)]
        if not contracts:
            continue
        contract = sorted(contracts, key=lambda item: item.file_name)[0]
        evidence = f"номер {number}, сторона {party}"
        for doc in group:
            if doc.file_name == contract.file_name:
                continue
            if is_amendment_file(doc.file_name) or "дополнительн" in doc.body.lower():
                links.append(
                    Link(
                        subject,
                        "amendment_of",
                        "document",
                        doc.file_name,
                        "document",
                        contract.file_name,
                        doc.file_name,
                        evidence,
                    )
                )
            elif is_invoice_file(doc.file_name):
                links.append(
                    Link(
                        subject,
                        "invoice_of",
                        "document",
                        doc.file_name,
                        "document",
                        contract.file_name,
                        doc.file_name,
                        evidence,
                    )
                )
    links.sort(key=lambda item: (item.relation, item.from_id, item.to_id))
    return links


def linked_files(links: list[Link], file_names: set[str]) -> set[str]:
    found = set(file_names)
    for link in links:
        if link.relation not in FAMILY_RELATIONS:
            continue
        if link.from_id in file_names or link.to_id in file_names:
            found.add(link.from_id)
            found.add(link.to_id)
    return found


def links_for_file(links: list[Link], file_name: str) -> list[Link]:
    if not file_name:
        return links
    return [
        link
        for link in links
        if link.from_id == file_name or link.to_id == file_name or link.source_file == file_name
    ]


def _identity(doc: LinkedDocument) -> tuple[str | None, str | None, str]:
    fields = {item.entity_type: item for item in extract_card(doc.file_name, doc.body)}
    number = contract_number_from_name(doc.file_name)
    number_field = fields.get("contract_number")
    if not number and number_field and number_field.confidence == "high":
        number = number_field.value
    party_field = fields.get("counterparty")
    if party_field and party_field.confidence == "high" and party_field.value:
        party = party_field.value.strip(" .;").casefold()
        return number, party, f"сторона из карточки: {party_field.value.strip(' .;')}"
    match = FILE_PARTY_RE.search(doc.file_name)
    if match:
        slug = match.group(1).casefold()
        return number, slug, f"сторона из имени файла: {slug}"
    return number, None, ""


def _is_contract(doc: LinkedDocument) -> bool:
    name = doc.file_name.lower()
    if is_invoice_file(name) or is_amendment_file(name):
        return False
    return name.endswith("-dogovor.md") or "договор" in doc.body.lower()
