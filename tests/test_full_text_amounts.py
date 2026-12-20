from audit_rag.facts import amendment_limit, invoice_amount, lease_monthly_amount
from audit_rag.pipeline import ask
from audit_rag.store import MemoryStore
from audit_rag.embeddings import HashEmbedder


INVOICE = """# Счёт № 1708
Договор № 17, ООО «Альфа».
Стоимость тары равна 8 000 руб за место и в предел платежа не входит.
Счёт № 1708 от 14.08.2024 на сумму 6 200 000 руб. выставлен ООО «Альфа».
"""

ALFA = """# Договор поставки № 17
Контрагент: Альфа.
Подписанный предел одного платежа составляет 5 000 000 руб.
"""

KEDR = """# Договор № 73
Контрагент: Кедр.
Подписанный предел одного платежа составляет 15 000 000 руб.
"""

KEDR_DOP = """# Дополнительное соглашение
Договор № 73, ООО «Кедр».
Стоимость тары равна 8 000 руб за место и в предел платежа не входит.
Дополнительное соглашение заменяет подписанный предел одного платежа на 9 000 000 руб.
"""

OTHER = """# Договор поставки
Адрес склада: г. Кедровый.
Подписанный предел одного платежа составляет 11 500 000 руб.
"""

POLYUS = """# Договор аренды № 2
Контрагент: Полюс.
Штраф за разглашение составляет 12 000 руб.
Ежемесячная арендная плата по договору № 2 составляет 120 000 руб.
Это аренда, не предел одного платежа по договору поставки.
"""


def test_amounts_skip_earlier_distractors() -> None:
    assert invoice_amount(INVOICE) == 6_200_000
    assert amendment_limit(KEDR_DOP) == 9_000_000
    assert lease_monthly_amount(POLYUS) == 120_000


def test_full_text_control_answers() -> None:
    store = MemoryStore()
    embedder = HashEmbedder()
    store.ingest_text("dogovor-17-alfa-dogovor.md", ALFA, "irina")
    store.ingest_text("dogovor-17-alfa-schet-1708.md", INVOICE, "irina")
    store.ingest_text("dogovor-73-kedr-dogovor.md", KEDR, "irina")
    store.ingest_text("dogovor-73-kedr-dop-predel.md", KEDR_DOP, "irina")
    store.ingest_text("dogovor-1854-letniy-klyuch-dogovor.md", OTHER, "irina")
    store.ingest_text("dogovor-arenda-2-polyus-dogovor.md", POLYUS, "irina")
    store.index_vectors(embedder)

    invoice = ask(
        store,
        embedder,
        "Счёт 1708 от 14.08.2024 по договору 17 выше подписанного предела? Это проводка?",
        "irina",
    )["answer"]
    assert "6 200 000" in invoice
    assert "5 000 000" in invoice
    assert "да" in invoice.lower()

    kedr = ask(
        store,
        embedder,
        "Какой предел одного платежа действует по договору с Кедром после дополнительного соглашения?",
        "irina",
    )["answer"]
    assert "9 000 000" in kedr
    assert "15 000 000" in kedr
    assert "11 500 000" not in kedr

    polyus = ask(
        store,
        embedder,
        "Какой предел одного платежа по договору поставки у Полюса?",
        "irina",
    )["answer"]
    assert "120 000" in polyus
    assert "12 000" not in polyus
