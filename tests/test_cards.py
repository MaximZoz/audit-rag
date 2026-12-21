from pathlib import Path

from audit_rag.cards import card_facts, card_warnings, extract_card

FIXTURES = Path(__file__).parent / "fixtures" / "_poisk"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _value(fields, entity_type: str) -> str | None:
    for item in fields:
        if item.entity_type == entity_type:
            return item.value
    return None


def test_alfa_limit_is_signed_not_draft():
    fields = extract_card("dogovor-17-alfa-dogovor.md", _read("dogovor-17-alfa-dogovor.md"))
    facts = card_facts(fields)
    assert _value(facts, "payment_limit") == "5 000 000 руб."
    assert _value(facts, "payment_limit") != "4 800 000 руб."
    assert _value(facts, "amount") is None
    assert _value(facts, "source_file") == "dogovor-17-alfa-dogovor.md"


def test_alfa_live_wording_keeps_signed_limit():
    body = "\n".join(
        [
            "Договор поставки № 17",
            "Договор № 17, ООО «Альфа», от 01.03.2024.",
            "ИНН 7701234567. Вид: поставка.",
            "В рабочем черновике называлась сумма 4 800 000 руб. Черновик не подписан.",
            "Стоимость тары равна 8 000 руб и в предел платежа не входит.",
            "Страховая сумма пишется в полисе и не равна пределу одного платежа.",
            "Пункт 4.2. Подписанный предел одного платежа по договору № 17 (ООО «Альфа»)",
            "составляет 5 000 000 руб.",
        ]
    )
    facts = card_facts(extract_card("dogovor-17-alfa-dogovor.md", body))
    assert _value(facts, "payment_limit") == "5 000 000 руб."
    assert _value(facts, "counterparty") == "Альфа"
    assert _value(facts, "inn") == "7701234567"
    assert _value(facts, "document_date") == "01.03.2024"
    assert _value(facts, "document_type") == "договор поставки"
    assert _value(facts, "amount") is None


def test_voshod_limit_stays_empty():
    fields = extract_card("dogovor-51-voshod-dogovor.md", _read("dogovor-51-voshod-dogovor.md"))
    facts = card_facts(fields)
    assert _value(facts, "payment_limit") is None
    assert _value(fields, "payment_limit") is None
    assert _value(facts, "amount") is None


def test_voshod_live_wording_does_not_take_tare():
    body = "\n".join(
        [
            "Договор № 51, ООО «Восход», от 11.01.2024.",
            "ИНН 9901000051. Вид: услуги.",
            "Стоимость тары равна 8 000 руб за место и в предел платежа не входит.",
            "Пункт 4.2. Подписанный предел одного платежа по договору № 51 (ООО «Восход»)",
            "стороны не согласовали. Сравнивать счета с пределом нельзя.",
        ]
    )
    fields = extract_card("dogovor-51-voshod-dogovor.md", body)
    assert _value(fields, "payment_limit") is None
    assert _value(card_facts(fields), "amount") is None


def test_polyus_card_is_rent_not_supply_limit():
    fields = extract_card(
        "dogovor-arenda-2-polyus-dogovor.md",
        _read("dogovor-arenda-2-polyus-dogovor.md"),
    )
    facts = card_facts(fields)
    assert _value(facts, "document_type") == "аренда"
    assert _value(facts, "amount") == "120 000 руб. в месяц"
    assert _value(facts, "payment_limit") is None


def test_spec_amount_is_not_payment_limit():
    fields = extract_card(
        "dogovor-17-alfa-tablicy-specifikaciya.md",
        _read("dogovor-17-alfa-tablicy-specifikaciya.md"),
    )
    facts = card_facts(fields)
    assert _value(facts, "amount") == "346 000 руб."
    assert _value(facts, "payment_limit") is None


def test_invoice_amount_is_not_payment_limit():
    fields = extract_card(
        "dogovor-17-alfa-schet-1708.md",
        _read("dogovor-17-alfa-schet-1708.md"),
    )
    facts = card_facts(fields)
    assert _value(facts, "amount") == "6 200 000 руб."
    assert _value(facts, "payment_limit") is None


def test_low_confidence_is_warning_not_fact():
    body = "Заметка без явных реквизитов. Сторона возможно названа позже."
    fields = extract_card("dogovor-99-alfa.md", body)
    facts = card_facts(fields)
    warnings = card_warnings(fields)
    assert _value(facts, "contract_number") is None
    assert _value(facts, "counterparty") is None
    assert _value(warnings, "contract_number") == "99"
    assert _value(warnings, "counterparty") == "Альфа"
    assert all(item.warning == "нужно проверить вручную" for item in warnings)
    assert _value(facts, "amount") is None
    assert _value(facts, "payment_limit") is None


def test_missing_amount_is_not_invented():
    fields = extract_card("pismo.md", "Письмо без суммы и без предела.")
    assert _value(fields, "amount") is None
    assert _value(fields, "payment_limit") is None
    assert _value(fields, "currency") is None
