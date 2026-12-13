from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


PRODUCTS = {
    "ALFA-SR": {
        "product_id": "ALFA-SR",
        "model_id": "demo-v1",
        "rules_version": "2026-11-26",
        "name": "АльфаТревел Классик C",
        "insurer": "АльфаСтрахование",
        "price_rub": Decimal("133.30"),
        "currency": "RUB",
        "threshold_minutes": 240,
        "threshold_inclusive": False,
        "rate": Decimal("1250"),
        "limit": Decimal("15000"),
        "source_document": "Карточка_полиса_АльфаСтрахование.xlsx",
        "source_status": "DEMO_ONLY",
    },
    "EVRO-SR": {
        "product_id": "EVRO-SR",
        "model_id": "demo-evro-v1",
        "rules_version": "2025-08-25",
        "name": "Евроинс Туристическое Страхование",
        "insurer": "Евроинс",
        "price_rub": Decimal("428.66"),
        "available_for_demo": False,
        "threshold_minutes": 240,
        "threshold_inclusive": True,
        "source_document": "Карточка_полиса_Евроинс.xlsx",
        "source_status": "DEMO_ONLY",
    },
}

FIELD_LABELS = {
    "delay_minutes": "точная длительность задержки в минутах",
    "flight_type": "тип рейса",
    "arrival_only": "задержка только по прибытию",
    "carrier_proof": "подтверждение перевозчика",
    "original_ticket": "оригинал билета или маршрутная квитанция",
    "boarding_pass": "посадочный талон",
    "registration": "подтверждение регистрации на рейс",
    "risk_included": "включение риска задержки в продукт",
    "period_ok": "соответствие периоду действия",
    "territory_ok": "соответствие территории страхования",
    "purchase_location_ok": "соответствие месту оформления",
    "exclusion_present": "проверка исключений",
    "cause": "причина события",
}


def get_product(product_id: str | None) -> dict | None:
    return PRODUCTS.get(product_id or "")


def public_product(product_id: str) -> dict:
    product = PRODUCTS[product_id]
    result = {
        key: str(value) if isinstance(value, Decimal) else value
        for key, value in product.items()
        if key not in {"rate", "fixed_amount", "limit", "price_rub"}
    } | {
        "price_rub": int(product["price_rub"].quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "demo_only": True,
    }
    if product_id == "ALFA-SR":
        result.update({"limit": float(product["limit"]), "limit_currency": "RUB"})
    else:
        result.update({"price_rub": None, "limit": None, "limit_currency": None, "automatic_calculation": False})
    return result


def product_facts(product_id: str) -> list[dict[str, str]]:
    product = PRODUCTS[product_id]
    display_price = _money(product["price_rub"].quantize(Decimal("1"), rounding=ROUND_HALF_UP), "RUB") if product_id == "ALFA-SR" else None
    if product_id == "ALFA-SR":
        terms = (
            "Демо-модель ALFA-SR: для задержки порог строго больше 240 минут. "
            "Формула карточки: 1 250 ₽ × min(12, floor(общая длительность в минутах / 60) − 3), "
            "максимум 15 000 ₽ до спорных налоговых коэффициентов. "
            "В 4 ч 01 мин демо-формула даёт 1 250 ₽, в 5 ч 59 мин — 2 500 ₽, в 15 ч — 15 000 ₽. "
            "Расчёт зависит от подтверждающих данных и применимости условий. "
            "Реальные условия, отдельные трактовки и налоги требуют подтверждения страховщика."
        )
    else:
        terms = (
            "Карточка EVRO-SR не предлагается в текущем выборе. "
            "Материалы не подтверждают размер выплаты и лимит в рублях, поэтому программа не рассчитывает сумму. "
            "Карточку можно вернуть в список только после проверки официальных условий страховщика в рублях."
        )
    price_fact = (
        f"Цена предложения в таблице: {display_price} ₽. Это справочная цена из сравнения, округлённая до рубля; она не подтверждает покупку или действующую стоимость."
        if product_id == "ALFA-SR"
        else "Эта карточка не включена в список доступных вариантов. Её цену и условия не показывают как предложение для оформления."
    )
    return [
        {"rule_id": f"{product_id}-PRODUCT", "text": f"{product['insurer']}, продукт «{product['name']}». Источник: {product['source_document']}; редакция карточки {product['rules_version']}. Это учебные данные, не действующий договор.", "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-PRICE", "text": price_fact, "source_document": "Сравнение_полисов_и_API.xlsx", "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-DELAY", "text": terms, "source_document": product["source_document"], "source_version": product["rules_version"]},
        *([{"rule_id": f"{product_id}-LIMIT", "text": f"Учебный предел: {_money(product['limit'], 'RUB')} ₽. Он не подтверждён как реальный лимит договора.", "source_document": product["source_document"], "source_version": product["rules_version"]}] if product_id == "ALFA-SR" else [{"rule_id": f"{product_id}-LIMIT", "text": "Размер выплаты и лимит в рублях по этой карточке не подтверждены. Автоматический расчёт суммы отключён.", "source_document": product["source_document"], "source_version": product["rules_version"]}]),
        {"rule_id": f"{product_id}-DOCUMENTS", "text": "В карточке для расчёта указаны регистрация, подтверждение перевозчика, исходный билет и посадочный талон. Отдельно проверяются включение риска, период, территория и исключения. Карточка не заменяет полный текст договора.", "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-RECOMMENDATION", "text": "В текущем выборе доступна только карточка АльфаТревел с учебной формулой в рублях. Карточка Евроинс исключена: её размер выплаты в рублях не подтверждён. Погода не доказывает задержку конкретного рейса и не является основанием для автоматического выбора продукта.", "source_document": "Сравнение_полисов_и_API.xlsx", "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-CLAIMS", "text": "Калькулятор выдаёт только предварительный результат по учебным данным. Он не подтверждает событие, не проверяет документы и не принимает решение о реальной выплате.", "source_document": product["source_document"], "source_version": product["rules_version"]},
    ]


def local_product_answer(product_ids: list[str], question: str) -> str:
    normalized = question.lower().replace("ё", "е")
    if len(product_ids) > 1:
        return "Сейчас доступна одна карточка: АльфаТревел. В учебной модели порог строго больше 4 часов, формула в рублях, предел 15 000 ₽ до спорных налоговых коэффициентов. Вторая карточка исключена, пока её рублёвые условия не подтверждены."
    product = PRODUCTS[product_ids[0]]
    if any(term in normalized for term in ("лимит", "максимум", "предел")):
        if product["product_id"] != "ALFA-SR":
            return "По этой карточке размер выплаты и предел в рублях не подтверждены. Калькулятор не рассчитывает сумму; нужно свериться с официальными условиями страховщика."
        limit = f"{_money(product['limit'], 'RUB')} ₽"
        note = "до спорных налоговых коэффициентов"
        return f"В учебной модели предел — {limit} ({note}). Действующий лимит страховщика по этой карточке не подтверждён."
    if any(term in normalized for term in ("цен", "стоим", "сколько стоит")):
        price = _money(product["price_rub"].quantize(Decimal("1"), rounding=ROUND_HALF_UP), "RUB")
        return f"В таблице сравнения указана справочная цена {price} ₽. Это учебное значение, его актуальность и оформление не подтверждены."
    if any(term in normalized for term in ("документ", "билет", "подтвержден", "регистрац", "посадочн")):
        return "Карточка перечисляет регистрацию, подтверждение перевозчика, исходный билет и посадочный талон. Это список для учебного расчёта, а не полный перечень условий договора."
    if any(term in normalized for term in ("отмен", "багаж", "потер")):
        return "Эта учебная карточка автоматически рассчитывает только задержку. Условия по отмене и багажу в ней не подтверждены."
    if product["product_id"] == "ALFA-SR":
        return "В учебной модели Альфа задержка должна быть строго больше 240 минут. Формула считает сумму в рублях, но реальные условия требуют подтверждения страховщика."
    return "Карточка Евроинс пока не предлагается: материалы не подтверждают сумму выплаты и лимит в рублях. В текущем выборе доступна только карточка с учебным расчётом в рублях."


def _duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours} ч {remainder} мин" if remainder else f"{hours} ч"


def _money(amount: Decimal, currency: str) -> int | float:
    normalized = amount.quantize(Decimal("0.01"))
    if currency == "RUB" and normalized == normalized.to_integral_value():
        return int(normalized)
    return float(normalized)


def _money_text(amount: Decimal, currency: str) -> str:
    value = _money(amount, currency)
    return f"{value:,}".replace(",", " ") if currency == "RUB" else str(value)


def _result(product: dict, status: str, explanation: str, **values) -> dict:
    amount = values.get("amount")
    if amount is None and status == "DENY":
        amount = Decimal("0")
    limit = product.get("limit")
    product_currency = product.get("currency", "RUB" if product["product_id"] == "ALFA-SR" else None)
    currency = values.get("currency", product_currency if amount is not None else None)
    limit_currency = product_currency if limit is not None else None
    limit_text = f"{_money(limit, limit_currency)} ₽" if limit is not None and limit_currency == "RUB" else None
    if limit_text and limit_text not in explanation:
        explanation = f"{explanation} Демо-предел модели — {limit_text}; он не подтверждён как реальный лимит договора."
    return {
        "product_id": product["product_id"],
        "model_id": product["model_id"],
        "rules_version": product["rules_version"],
        "status": status,
        "amount": _money(amount, currency) if amount is not None and currency else None,
        "amount_rub": _money(amount, "RUB") if amount is not None and currency == "RUB" else None,
        "currency": currency,
        "limit": _money(limit, limit_currency) if limit is not None and limit_currency else None,
        "limit_currency": limit_currency,
        "gross_rub": _money(amount, "RUB") if amount is not None and currency == "RUB" else None,
        "duration": _duration(values["delay_minutes"]) if values.get("delay_minutes") is not None else None,
        "delay_minutes": values.get("delay_minutes"),
        "missing_fields": values.get("missing_fields", []),
        "missing_labels": [FIELD_LABELS.get(field, field.replace("_", " ")) for field in values.get("missing_fields", [])],
        "explanation": explanation,
        "steps": values.get("steps", []),
        "basis": values.get("basis", [f"Учебная карточка {product['insurer']}, редакция {product['rules_version']}"]),
        "limitation": "Учебный расчёт: документы и решение страховщика не проверяются.",
        "assessment": {key: value for key, value in values.items() if key not in {"amount", "missing_fields", "steps", "basis"}},
        "source_document": product["source_document"],
        "source_status": "SIMULATED",
        "demo_only": True,
    }


def evaluate_product_claim(product_id: str, data: dict) -> dict:
    product = get_product(product_id)
    if not product:
        raise ValueError("Неизвестный страховой продукт.")
    data = dict(data)
    if "risk_included" not in data and "cause_covered" in data:
        data["risk_included"] = data["cause_covered"]
    if "carrier_proof" not in data and "carrier_confirmation" in data:
        data["carrier_proof"] = data["carrier_confirmation"]
    if "registration" not in data and "registered" in data:
        data["registration"] = data["registered"]
    if "territory_ok" not in data and "territory_eligible" in data:
        data["territory_ok"] = data["territory_eligible"]
    if "period_ok" not in data and "period_eligible" in data:
        data["period_ok"] = data["period_eligible"]
    if "flight_type" not in data and "flight_regular" in data:
        data["flight_type"] = "regular" if data["flight_regular"] is True else "charter" if data["flight_regular"] is False else None
    if data.get("policy_active") is False:
        return _result(product, "DENY", "По данным калькулятора полис не действует.", event_type=data.get("event_type", "delay"))
    if data.get("document_fraud_confirmed") is True:
        return _result(product, "DENY", "Калькулятор отметил подтверждённую подделку документа.", event_type=data.get("event_type", "delay"))
    if data.get("arrival_only") is True:
        return _result(product, "DENY", "Карточка не рассчитывает задержку только по времени прибытия.", event_type=data.get("event_type", "delay"))
    if data.get("passenger_late") is True:
        return _result(product, "DENY", "Карточка исключает ситуацию, когда пассажир опоздал на рейс.", event_type=data.get("event_type", "delay"))
    if data.get("cause_covered") is False or data.get("risk_included") is False:
        return _result(product, "DENY", "По данным формы причина события не входит в учебное покрытие.", event_type=data.get("event_type", "delay"))
    if data.get("version_confirmed") is False:
        return _result(product, "MANUAL_REVIEW", "Версия условий карточки не совпала с версией расчёта. Нужна ручная проверка.", event_type=data.get("event_type", "delay"))
    if data.get("mode", "DEMO") != "DEMO":
        return _result(product, "MANUAL_REVIEW", "Для реального обращения этот учебный калькулятор не используется.")
    if data.get("event_type", "delay") != "delay":
        return _result(product, "MANUAL_REVIEW", "Карточка и демонстрационная формула не подтверждают расчёт этого события.", event_type=data.get("event_type"))

    minutes = data.get("delay_minutes")
    if minutes is None:
        return _result(product, "NEED_INFO", "Укажите точную длительность задержки в минутах.", missing_fields=["delay_minutes"], event_type="delay", steps=["Введите время задержки по вылету в часах и минутах."])
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 0 or minutes > 4320:
        raise ValueError("Длительность задержки должна быть целым числом минут от 0 до 4 320.")

    threshold = product["threshold_minutes"]
    below_threshold = minutes < threshold if product["threshold_inclusive"] else minutes <= threshold
    duration = _duration(minutes)
    if below_threshold:
        operator = "от 4 часов включительно" if product["threshold_inclusive"] else "строго больше 4 часов"
        return _result(product, "DENY", f"Длительность {duration} не достигает порога демо-модели: {operator}.", delay_minutes=minutes, event_type="delay", steps=[f"Задержка: {duration} ({minutes} минут).", f"Порог модели: {operator}.", "По этой учебной формуле сумма не рассчитывается."])

    if product_id == "EVRO-SR":
        return _result(product, "MANUAL_REVIEW", f"Учебный порог достигнут: задержка {duration}. Размер выплаты и предел в рублях по карточке не подтверждены, поэтому калькулятор не рассчитывает сумму. Для реального случая нужны официальные условия страховщика.", delay_minutes=minutes, event_type="delay")

    flight_type = str(data.get("flight_type") or "").strip().lower()
    if flight_type and flight_type not in {"regular", "регулярный"}:
        return _result(product, "MANUAL_REVIEW", "Этот тип рейса не подтверждён для автоматического расчёта по карточке.", delay_minutes=minutes, event_type="delay", flight_type=flight_type)

    for field in ("risk_included", "period_ok", "territory_ok", "purchase_location_ok"):
        value = data.get(field)
        if value is False:
            return _result(product, "DENY", f"По данным формы условие «{FIELD_LABELS[field]}» не выполнено.", delay_minutes=minutes, event_type="delay", failed_condition=field)
    if data.get("exclusion_present") is True:
        return _result(product, "DENY", "По данным формы применимо исключение из учебных условий.", delay_minutes=minutes, event_type="delay")
    if data.get("cause") not in (None, "", "weather", "weather_event", "погода") and product_id == "ALFA-SR":
        return _result(product, "MANUAL_REVIEW", "Карточка не подтверждает автоматический расчёт для указанной причины.", delay_minutes=minutes, event_type="delay", cause=data.get("cause"))

    required = ["carrier_proof"]
    missing = [field for field in required if data.get(field) is not True]
    missing = list(dict.fromkeys(missing))
    if missing:
        labels = ", ".join(FIELD_LABELS.get(field, field) for field in missing)
        return _result(product, "NEED_INFO", f"Для учебного расчёта не хватает данных: {labels}.", delay_minutes=minutes, event_type="delay", missing_fields=missing, steps=[f"Учтённая задержка: {duration}.", "До суммы не хватает подтверждения задержки от перевозчика."])

    if product_id == "ALFA-SR":
        hours_after_rule_start = minutes // 60 - 3
        paid_hours = min(12, max(0, hours_after_rule_start))
        raw_amount = product["rate"] * paid_hours
        amount = min(raw_amount, product["limit"])
        explanation = f"По демо-формуле задержка {duration} даёт предварительно {_money_text(amount, 'RUB')} ₽. Максимум модели — 15 000 ₽ до спорных налоговых коэффициентов. Это не решение страховщика."
        full_hours = minutes // 60
        steps = [
            f"Задержка: {duration} ({minutes} минут), полных часов: {full_hours}.",
            f"Оплачиваемые часы: min(12, {full_hours} − 3) = {paid_hours}.",
            f"Расчёт: {paid_hours} × 1 250 ₽ = {_money_text(raw_amount, 'RUB')} ₽."
        ]
        if raw_amount > amount:
            steps.append("Сумма ограничена пределом учебной модели 15 000 ₽.")
        return _result(product, "APPROVE_CONDITIONAL", explanation, amount=amount, delay_minutes=minutes, paid_hours=paid_hours, event_type="delay", formula="1250 * min(12, floor(delay_minutes / 60) - 3)", steps=steps)

    return _result(product, "MANUAL_REVIEW", "Сумма по этой карточке не рассчитывается автоматически.", delay_minutes=minutes, event_type="delay")


def evaluate_policy_product(policy: dict, data: dict) -> dict:
    stored = dict(policy)
    product_id = stored.get("product_id")
    product = get_product(product_id)
    if not product:
        raise ValueError("Неизвестный страховой продукт.")
    version_confirmed = stored.get("model_id") == product["model_id"] and stored.get("rules_version") == product["rules_version"]
    inputs = dict(data)
    inputs["policy_active"] = True
    inputs["version_confirmed"] = version_confirmed
    return evaluate_product_claim(product_id, inputs)
