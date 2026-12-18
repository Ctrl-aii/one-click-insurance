from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from backend.mvp_knowledge import normalize_query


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
        "source_document": "Карточка_полиса_АльфаСтрахование_MVP.xlsx",
        "source_status": "DEMO_ONLY",
    },
    "EVRO-SR": {
        "product_id": "EVRO-SR",
        "model_id": "demo-evro-v2",
        "rules_version": "2026-12-13",
        "name": "Евроинс Туристическое Страхование",
        "insurer": "Евроинс",
        "price_rub": Decimal("428.66"),
        "currency": "EUR",
        "fixed_amount": Decimal("50"),
        "limit": Decimal("50"),
        "available_for_demo": True,
        "threshold_minutes": 240,
        "threshold_inclusive": True,
        "source_document": "Карточка_полиса_Евроинс_MVP.xlsx",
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
    "purchase_location_ok": "соответствие месту оформления",
    "exclusion_present": "проверка исключений",
    "cause": "причина события",
    "territory_ok": "соответствие территории полиса",
    "previous_payout_paid": "информация о предыдущей выплате по общему лимиту",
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
        "price_rub": float(product["price_rub"]),
        "price_currency": "RUB",
        "price_label": "Цена в демо",
        "demo_only": True,
    }
    if product_id == "ALFA-SR":
        result.update({"fixed_amount": None, "currency": "RUB", "limit": float(product["limit"]), "limit_currency": "RUB", "automatic_calculation": True})
    else:
        result.update({"currency": "EUR", "fixed_amount": float(product["fixed_amount"]), "limit": float(product["limit"]), "limit_currency": "EUR", "automatic_calculation": True, "territory_note": "Применимость зависит от территории, указанной в полисе."})
    return result


def product_facts(product_id: str) -> list[dict[str, str]]:
    product = PRODUCTS[product_id]
    display_price = _money_text(product["price_rub"], "RUB")
    if product_id == "ALFA-SR":
        terms = (
            "Демо-модель ALFA-SR: для задержки порог строго больше 240 минут. "
            "Демо-трактовка: 1 250 ₽ за каждый полный час начиная с четвёртого, максимум 12 оплачиваемых часов и 15 000 ₽. "
            "На 4 ч 00 мин — 0 ₽, на 4 ч 01 мин — 1 250 ₽, на 6 ч 00 мин — 3 750 ₽. "
            "Отсчёт с четвёртого полного часа — трактовка для демо, не подтверждённое решение страховщика. "
            "Расчёт зависит от подтверждающих данных и применимости условий. "
            "Эти данные не являются действующими условиями договора."
        )
    else:
        terms = (
            "Демо-модель EVRO-SR: порог задержки от 240 минут включительно. "
            "Если подтверждены остальные условия, включая территорию полиса, разовая выплата составляет 50 €. "
            "Общий лимит демо-модели — 50 €; если по нему уже была выплата, доступная сумма равна 0 €. "
            "Это сумма и лимит демо, не цена покупки. Валюта договора и применимость к конкретному рейсу не подтверждены; перевод в рубли не выполняется."
        )
    recommendation = (
        "Выбранная карточка Альфа задаёт правила расчёта этой поездки: сумма определяется учебной формулой в рублях. Погода не доказывает задержку конкретного рейса."
        if product_id == "ALFA-SR"
        else "Выбранная карточка Евроинс задаёт правила расчёта этой поездки: фиксированные 50 € при выполнении условий и с учётом территории полиса. Цена покупки указана отдельно в рублях как цена в демо. Погода не доказывает задержку конкретного рейса."
    )
    price_fact = f"Цена в демо: {display_price} ₽. Это пример для поездки 13–14 января, не актуальный тариф и не цена действующего предложения."
    return [
        {"rule_id": f"{product_id}-PRODUCT", "text": f"{product['insurer']}, продукт «{product['name']}». Источник: {product['source_document']}; редакция карточки {product['rules_version']}. Это учебные данные, не действующий договор.", "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-PRICE", "text": price_fact, "source_document": "Сравнение_полисов_и_API.xlsx", "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-DELAY", "text": terms, "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-LIMIT", "text": f"Общий предел учебной модели: {_money_text(product['limit'], product['currency'])} {'₽' if product['currency'] == 'RUB' else '€'}. Это не подтверждённый лимит действующего договора.", "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-DOCUMENTS", "text": "В карточке для расчёта указаны регистрация, подтверждение перевозчика, исходный билет и посадочный талон. Отдельно проверяются включение риска, период, территория и исключения. Карточка не заменяет полный текст договора.", "source_document": product["source_document"], "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-RECOMMENDATION", "text": recommendation, "source_document": "Сравнение_полисов_и_API_MVP.xlsx", "source_version": product["rules_version"]},
        {"rule_id": f"{product_id}-CLAIMS", "text": "Калькулятор выдаёт только предварительный результат по учебным данным для задержки рейса. Условия по отмене и багажу в этой карточке не подтверждены. Калькулятор не подтверждает событие, не проверяет документы и не принимает решение о реальной выплате.", "source_document": product["source_document"], "source_version": product["rules_version"]},
    ]


def product_catalog_facts() -> list[dict[str, str]]:
    return [
        fact
        for product_id in PRODUCTS
        for fact in product_facts(product_id)
        if str(fact.get("rule_id", "")).endswith(("-PRODUCT", "-PRICE"))
    ]


def asks_for_product_catalog(question: str) -> bool:
    normalized = normalize_query(question)
    product_words = r"(?:страхов\w*|полис\w*|тариф\w*|вариант\w*|карточк\w*|продукт\w*|опци\w*)"
    names = r"(?:названи\w*|называ\w*|наименовани\w*|перечень|перечисл\w*)"
    return bool(re.search(
        rf"(?:какие|какой|а\s+еще|еще|другие|есть\s+ли|{names}).{{0,42}}{product_words}|"
        rf"(?:вариант\w*|опци\w*|продукт\w*|карточк\w*|тариф\w*).{{0,32}}(?:страхов\w*|еще|друг\w*|есть|доступ\w*|{names})|"
        rf"{product_words}.{{0,42}}{names}",
        normalized,
    ))



def asks_about_card_cancellation(question: str) -> bool:
    text=normalize_query(question)
    return bool(re.search(r"\bотмен\w*\b",text)
                and re.search(r"страхов|полис|покры|карточк|альф|евр[оа][ -]*инс|(?:учебн\w*|демо).{0,30}выплат",text)
                and not re.search(r"базов|расширенн",text))


def asks_for_insurance_checkout(question: str) -> bool:
    """Buying/applying is not the same as locating or naming catalogue entries."""
    text=normalize_query(question)
    insurance=r"(?:страхов\w*|полис\w*|защит\w*)"
    action=r"(?:оформ\w*|куп\w*|оплат\w*|подключ\w*|добав\w*)"
    # Ask for authoritative procedure for an actual user action, even when
    # a request also asks what cards exist. Mere existence/name lookups do not.
    return bool(re.search(r"\bкак\b.{0,45}\bзастрах\w*\b",text)
                or re.search(rf"\b{action}\b.{{0,45}}\b{insurance}\b|\b{insurance}\b.{{0,45}}\b{action}\b",text))



def asks_for_insurance_benefit(question: str) -> bool:
    normalized = question.lower().replace("ё", "е")
    return bool(
        re.search(r"страхов\w*|полис\w*|страховани\w*", normalized)
        and re.search(r"полез\w*|польз[аыуеой]\w*|зачем|для чего|смысл|чем.{0,25}помо\w*|что.{0,25}да[её]т", normalized)
    )



# Scope of the engineering demo, not a statement about a real insurer's policy.
_DEMO_EVENT_SUPPORT = {
    "departure_delay": "SUPPORTED",
    "arrival_only_delay": "EXCLUDED",
    "cancellation": "UNCONFIRMED",
    "baggage": "UNCONFIRMED",
    "missed_connection": "UNCONFIRMED",
    "expense_reimbursement": "UNCONFIRMED",
    "medical": "UNCONFIRMED",
}


def coverage_scope(question):
    text=normalize_query(question)
    kinds=(
        ("arrival_only_delay",r"(?:только|лишь).{0,14}(?:прилет|прибыти)|(?:прилет|прибыти).{0,14}(?:только|лишь)"),
        ("cancellation",r"\bотмен\w*\b"),
        ("baggage",r"багаж|чемодан"),
        ("missed_connection",r"(?:пропущ\w*|пропуск\w*|сорв\w*|срыв\w*|потер\w*).{0,27}(?:стыков|пересад)|(?:стыков|пересад).{0,27}(?:сорв\w*|срыв\w*|пропущ\w*)"),
        ("expense_reimbursement",r"гостиниц|ночлег|ночев|питани|такси|трансфер"),
        ("medical",r"медицинск\w*|лечени\w*|болезн\w*|травм\w*"),
        ("departure_delay",r"задерж\w*"),
    )
    scoped={event:_DEMO_EVENT_SUPPORT[event] for event,pattern in kinds if re.search(pattern,text)}
    if "arrival_only_delay" in scoped and not re.search(r"вылет",text):
        scoped.pop("departure_delay",None)
    return scoped


def asks_unconfirmed_non_delay_coverage(question):
    text=normalize_query(question)
    return {event:state for event,state in coverage_scope(text).items()
            if event in {"missed_connection","medical"} and state=="UNCONFIRMED"
            and re.search(r"страхов|полис|покры|возмещ|компенс|выплат|карточк",text)}


def ambiguous_card_reference(question, history):
    text=normalize_query(question)
    if not history or mentioned_product_ids(text) or catalog_reference(question,history):
        return False
    pronoun=bool(re.search(r"\b(?:она|ее|у нее|у него|по ней|по нему|другой|другая)\b",text))
    insurance_action=bool(asks_product_price(text) or re.search(r"страх|карточк|выплат|лимит|порог|^\s*(?:а |и )?(?:она|другая|другой)[?!.\s]*$",text))
    return pronoun and insurance_action and any(t.get("role")=="user" and asks_for_product_catalog(str(t.get("content","")))
                                               for t in (history or [])[-6:])


def current_product_context_facts(question: str, selected_product: str | None = None) -> list[dict[str, str]]:
    # Retrieval should answer the question, not advertise a premium whenever a trip
    # or a generic product label appears. Keep both prices for an actual catalog/comparison.
    insurance_intent = re.search(r"страх|полис|покры|тариф|карточк|альф|евро.?инс|выплат|компенсац|"
                                 r"лимит|подтвержден|документ|задерж|отмен|багаж|территор|порог|расч[её]т|защит", question.casefold())
    catalog = asks_for_product_catalog(question)
    price = asks_product_price(question)
    if not (insurance_intent or selected_product or catalog or price):
        return []
    relevant = relevant_product_facts(question, selected_product)
    ids = {fact["rule_id"].rsplit("-", 1)[0] for fact in relevant}
    facts = [fact for fact in product_catalog_facts() if fact["rule_id"].rsplit("-", 1)[0] in ids]
    facts.extend(relevant)
    if not (price or catalog or asks_price_comparison(question)):
        facts = [fact for fact in facts if not fact["rule_id"].endswith("-PRICE")]
    scoped=coverage_scope(question)
    if any(k!="departure_delay" for k in scoped) and re.search(r"страх|покры|полис|компенс|выплат|карточк|расч",normalize_query(question)):
        # Hint from the current product documents, never a quote from prior prose.
        facts.append({"rule_id":"DEMO-EVENT-SCOPE","source_document":"product_documentation","source_version":"demo",
                      "coverage_scope":scoped,"text":"Демо оценивает задержку вылета (SUPPORTED при проверке условий). "
                          "Задержка только по прилёте не рассчитывается (EXCLUDED из расчёта). "
                          "При отсутствии источника об ином событии скажи «не подтверждено» (UNCONFIRMED), "
                          "не делай вывод о реальном договоре."})
    unique = {}
    for fact in facts:
        unique.setdefault(fact.get("rule_id"), fact)
    return list(unique.values())


def mentioned_product_ids(question: str) -> list[str]:
    normalized = normalize_query(question)
    return [product_id for product_id, pattern in (("ALFA-SR", r"аль?ф|алф[ауые]|классик\s*[cс]"), ("EVRO-SR", r"евр[оа][ -]*инс")) if re.search(pattern, normalized)]


def asks_product_price(question: str) -> bool:
    text = normalize_query(question)
    # "Стоит сравнить" is a recommendation, not a quoted premium.
    text = re.sub(r"\bстоит\s+(?:ли\s+)?(?:(?:мне|нам|вообще)\s+)?(?:сравн\w*|выбр\w*|посмотр\w*|откры\w*|покуп\w*|провер\w*|брат\w*)",
                  "",text)
    return not re.search(r"билет|возврат|вернут", text) and bool(re.search(
        r"\b(?:цен[аыуеой]?|ценник\w*|стоимост\w*|стоить|сто[ия]т(?!\s+ли\b)|преми[яию]|почем|дешевле|дороже)\b",
        text,
    ))


def asks_price_comparison(question: str) -> bool:
    return bool(re.search(r"\b(?:обе|обоих|обеих|сколько\s+стоят|дешевле|дороже|сравн\w*|сопостав\w*)\b", question.lower()))


def catalog_position(question):
    """Ordinal reference to a UI card, not to an arbitrary output list."""
    match=re.fullmatch(
        r"(?:а\s+|и\s+)?(?:(?:что\s+за|какая|какой|назови|покажи|расскажи\s+(?:о|про))\s+)?"
        r"(перв\w*|втор\w*)(?:\s+(?:учебн\w*\s+)?(?:карточк\w*|страховк\w*|вариант\w*))?[?!.\s]*",
        normalize_query(question).strip(),
    )
    if match:
        return match[1][:4]
    # "Сколько стоит второй?" selects an ordinal for a price, not a duration.
    price_ordinal=re.search(r"\b(перв|втор)\w*\b",question) if asks_product_price(question) else None
    return price_ordinal[1] if price_ordinal else None


def catalog_reference(question, history):
    """Resolve a bounded chain using only user intent and stable UI card order."""
    current=normalize_query(question).strip()
    if not history or mentioned_product_ids(current) or len(current.split())>12 or asks_price_comparison(current):
        return None
    if re.search(r"билет|отмен|багаж|пересад|погод",current):
        return None
    position=catalog_position(current)
    other=re.fullmatch(r"(?:а |и )?(?:(?:что за|как насчет|про|по)\s+)?друг(?:ая|ой|ую)(?:\s+(?:карточк\w*|страховк\w*|вариант\w*))?[?!. ]*",current)
    reference=bool(position or other or re.search(r"\b(?:перв\w*|втор\w*|у него|у нее|по нему|по ней|по этому|по этой)\b",current)
                   or asks_product_price(current) or re.search(r"выплат|компенсац|порог|лимит",current))
    if not reference:
        return None
    for turn in reversed((history or [])[-12:]):
        if turn.get("role")!="user":
            continue
        prev=normalize_query(str(turn.get("content") or "")).strip()
        names=mentioned_product_ids(prev)
        old_position=catalog_position(prev)
        other_topic=re.search(r"билет|отмен|багаж|пересад|погод",prev)
        same_card_price=asks_product_price(current) and asks_about_card_cancellation(prev)
        if not position and len(names)==1 and (not other_topic or same_card_price):
            picked=names[0]
            return next(pid for pid in PRODUCTS if pid!=picked) if other else picked
        if other_topic:
            break
        if not position:
            position=old_position
        if asks_for_product_catalog(prev) or len(names)==2 or (
                re.search(r"\bвариант\w*|страхов\w*",prev) and re.search(r"\bкакие|покажи|перечисл|сравни",prev)):
            return list(PRODUCTS)[int(position=="втор") ^ bool(other)] if position else None
        known_price_turn=asks_product_price(prev) and len(prev.split())<=20
        if not (old_position or known_price_turn or len(prev.split())<=7 and
                re.search(r"выплат|компенсац|т[ао]к|по нему|по ней|услови|чем они отлич",prev)):
            break
    return None


def product_question(question: str, history: list[dict] | None = None) -> str:
    """Inherit intent from checked public user turns, never provider-generated prose."""
    current=question.strip()
    chosen=catalog_reference(current,history)
    if chosen:
        return current+" ("+PRODUCTS[chosen]["name"]+")"
    if asks_price_comparison(current):
        return current

    def short_switch(text):
        words = re.findall(r"\w+", text.lower().replace("ё", "е"))
        return 0 < len(words) <= 7 and all(re.fullmatch(
            r"а|и|если|по|у|для|тогда|теперь|давай|переключ\w*|на|сколько|я|про|насчет|что|же|мо[еийя]\w*|сво\w*|карточк\w*|полис\w*|страховк\w*|аль?ф\w*|евро|инс\w*|евроинс\w*", word
        ) for word in words) and bool(mentioned_product_ids(text) or re.search(r"\b(?:мо[еёийя]|сво)", text.lower()))

    switch = short_switch(current)
    bare_price = asks_product_price(current) and not mentioned_product_ids(current) and not re.search(r"мо[еёийя]|сво|оформлен|выбран", current.lower())
    if not switch and not bare_price:
        return current
    for turn in reversed((history or [])[-12:]):
        if turn.get("role") != "user":
            continue
        previous = str(turn.get("content") or "")
        if switch and asks_product_price(previous):
            return "Цена в демо: " + current
        if bare_price and len(mentioned_product_ids(previous)) == 1:
            return current + " " + PRODUCTS[mentioned_product_ids(previous)[0]]["name"]
        if not short_switch(previous):
            break
    return current


def relevant_product_facts(question: str, selected_product: str | None = None) -> list[dict[str, str]]:
    normalized = question.lower().replace("ё", "е")
    asks_comparison = bool(re.search(r"сравн|сопостав|разниц|отлич|какой.{0,30}лучше|какую.{0,30}выбр|оба продукта|две карточ", normalized))
    asks_available_options = bool(re.search(r"(?:какие|какой|а\s+еще|еще|другие|есть\s+ли).{0,35}(?:вариант|продукт|карточк|страхов|опци|предлож)|(?:вариант|опци|продукт|карточк)\w*.{0,30}(?:еще|друг|есть|доступ)", normalized))
    asks_general_insurance = bool(re.search(r"про\s+страхов|страховк\w*\s+(?:в\s+целом|вообще)|страховани\w*\s+(?:в\s+целом|вообще)|вариант\w*\s+страхов", normalized))
    asks_legacy_mapping = bool(re.search(r"базов|расширенн", normalized))
    named_products = mentioned_product_ids(question)
    asks_comparison = asks_comparison or asks_price_comparison(question) or (
        not named_products and (asks_available_options or asks_general_insurance)
    )

    if asks_comparison or asks_legacy_mapping:
        product_ids = list(PRODUCTS)
    elif named_products:
        product_ids = list(dict.fromkeys(named_products))
    elif selected_product in PRODUCTS:
        product_ids = [selected_product]
    else:
        product_ids = list(PRODUCTS)

    candidates = [fact for product_id in product_ids for fact in product_facts(product_id)]
    if asks_comparison:
        return candidates

    target_suffixes = {"PRODUCT"}
    asks_price = asks_product_price(normalized)
    asks_payout = bool(re.search(r"выплат|компенсац|начисл|сумм|сколько.{0,30}(?:получ|вернут|выплат)", normalized))
    asks_delay = bool(re.search(r"задерж|опоздал|порог|час|минут", normalized))
    asks_limit = bool(re.search(r"лимит|предел|максимум", normalized))
    asks_documents = bool(re.search(r"документ|билет|талон|регистрац|подтвержден|справк|чек|квитанц|отел|гостиниц", normalized))
    asks_territory = bool(re.search(r"территор|страна|росси|валют|евро|рубл", normalized))
    asks_unconfirmed_event = bool(re.search(r"отмен|снят|снял|багаж|чемодан|расход|покрыт|событи", normalized))
    asks_overview = bool(re.search(r"страхов|полис|карточк|услови|покрыва", normalized))
    asks_recommendation = bool(re.search(r"выбр|подход|рекомендац|совет|лучше", normalized)) or asks_for_insurance_benefit(question)

    if asks_price:
        target_suffixes.add("PRICE")
    if asks_payout:
        target_suffixes.update(("DELAY", "LIMIT", "CLAIMS"))
    if asks_delay:
        target_suffixes.add("DELAY")
    if asks_limit:
        target_suffixes.update(("LIMIT", "DELAY"))
    asks_non_delay_event = bool(re.search(r"отмен|снят|снял|багаж|чемодан", normalized)) and not asks_delay
    if asks_documents and not asks_non_delay_event:
        target_suffixes.update(("DOCUMENTS", "CLAIMS"))
    if asks_territory:
        target_suffixes.update(("DELAY", "CLAIMS"))
    if asks_unconfirmed_event:
        target_suffixes.add("CLAIMS")
    if asks_recommendation:
        target_suffixes.update(("PRICE", "DELAY", "RECOMMENDATION", "CLAIMS"))
    if asks_overview and len(target_suffixes) == 1:
        target_suffixes.update(("PRICE", "DELAY", "RECOMMENDATION", "CLAIMS"))

    selected_facts = [fact for fact in candidates if fact["rule_id"].rsplit("-", 1)[-1] in target_suffixes]
    if selected_facts:
        return selected_facts

    tokens = [token for token in re.findall(r"[а-яa-z0-9]+", normalized) if len(token) >= 4]
    ranked = []
    for fact in candidates:
        if fact["rule_id"].endswith("-PRODUCT"):
            continue
        fact_tokens = re.findall(r"[а-яa-z0-9]+", fact["text"].lower().replace("ё", "е"))
        score = sum(1 for token in tokens if any(word.startswith(token[:4]) or token.startswith(word[:4]) for word in fact_tokens if len(word) >= 4))
        if score:
            ranked.append((score, fact))
    ranked.sort(key=lambda item: (-item[0], item[1]["rule_id"]))
    per_product = {product_id: [] for product_id in product_ids}
    for _, fact in ranked:
        parts = fact["rule_id"].split("-")
        product_id = "-".join(parts[:2])
        if product_id in per_product and len(per_product[product_id]) < 3:
            per_product[product_id].append(fact)
    product_facts_by_id = {product_id: [fact for fact in candidates if fact["rule_id"] == f"{product_id}-PRODUCT"] for product_id in product_ids}
    return [fact for product_id in product_ids for fact in [*product_facts_by_id[product_id], *per_product[product_id]]]


def local_product_answer(product_ids: list[str], question: str) -> str:
    normalized = question.lower().replace("ё", "е")
    if asks_for_insurance_benefit(question):
        if product_ids == ["ALFA-SR"]:
            detail = "По демо-карточке Альфы порог строго больше 240 минут, сумма зависит от полных часов задержки."
        elif product_ids == ["EVRO-SR"]:
            detail = "По демо-карточке Евроинса порог от 240 минут включительно, сумма фиксированная. Применимость зависит от территории полиса."
        else:
            detail = "У Альфы сумма зависит от длительности задержки, у Евроинса она фиксированная и зависит от применимости полиса по территории."
        return f"Страховая выплата может частично компенсировать финансовые потери при длительной задержке рейса. {detail} Выплата зависит от подтверждения события и остальных условий; демо не гарантирует выплату."
    if len(product_ids) > 1:
        lead = "В демо доступны две карточки. "
        if re.search(r"дешевле|дороже", normalized):
            choose = min if "дешевле" in normalized else max
            name = choose((PRODUCTS[pid] for pid in product_ids), key=lambda card: card["price_rub"])["name"]
            lead = f"В демо {'дешевле' if choose is min else 'дороже'} {name}. "
        lines = []
        for pid in product_ids:
            card = PRODUCTS[pid]
            price = _money_text(card["price_rub"], "RUB")
            symbol = "₽" if card["currency"] == "RUB" else "€"
            threshold = ("от " if card["threshold_inclusive"] else "строго больше ") + str(card["threshold_minutes"]) + " минут"
            if card["threshold_inclusive"]:
                threshold += " включительно"
            terms = (f"фиксированные {_money_text(card['fixed_amount'], card['currency'])} {symbol}, применимость зависит от территории полиса"
                     if "fixed_amount" in card else f"{_money_text(card['rate'], card['currency'])} {symbol} за полный час начиная с четвёртого")
            lines.append(f"{card['name']} (цена в демо {price} ₽): {threshold}, {terms}; общий лимит {_money_text(card['limit'],card['currency'])} {symbol}.")
        return lead + " ".join(lines)
    product = PRODUCTS[product_ids[0]]
    if any(term in normalized for term in ("лимит", "максимум", "предел")):
        limit = _money_text(product["limit"], product["currency"])
        symbol = "₽" if product["currency"] == "RUB" else "€"
        return f"Общий предел учебной модели — {limit} {symbol}. Это не подтверждённый лимит действующего договора."
    if asks_product_price(question):
        return f"{product['name']}. Цена в демо — {_money_text(product['price_rub'], 'RUB')} ₽. Это пример для поездки 13–14 января, не актуальный тариф."
    if any(term in normalized for term in ("документ", "билет", "подтвержден", "регистрац", "посадочн")):
        return "Карточка перечисляет регистрацию, подтверждение перевозчика, исходный билет и посадочный талон. Это список для учебного расчёта, а не полный перечень условий договора."
    if any(term in normalized for term in ("отмен", "багаж", "потер")):
        return "Эта учебная карточка автоматически рассчитывает только задержку. Условия по отмене и багажу в ней не подтверждены."
    if product["product_id"] == "ALFA-SR":
        return "По выбранной карточке Альфа порог строго больше 240 минут. Затем демо начисляет 1 250 ₽ за каждый полный час начиная с четвёртого, максимум 15 000 ₽."
    return "По выбранной карточке Евроинс порог — от 240 минут включительно. При выполнении остальных условий демо показывает фиксированные 50 €, общий лимит — 50 €. Применимость зависит от территории в полисе."


def local_trip_benefit_answer(trip: dict, product_id: str | None = None) -> str:
    route = " — ".join(str(trip[key]) for key in ("origin", "destination") if trip.get(key))
    number = trip.get("flight_number")
    context = f"Поездка {route}" if route else "Выбранная поездка"
    if number:
        context += f", рейс {number}"
    if product_id == "ALFA-SR":
        terms = "У Альфы порог строго больше 240 минут, сумма зависит от полных часов задержки."
    elif product_id == "EVRO-SR":
        terms = "У Евроинса порог от 240 минут, сумма в демо фиксирована; нужно проверить территорию полиса."
    else:
        terms = "У Альфы сумма зависит от длительности задержки, у Евроинса она фиксированная и зависит от применимости полиса по территории."
    return f"{context}. Если длительная задержка нарушит ваши планы и приведёт к финансовым потерям, выплата может частично их компенсировать. {terms} Задержка вашего рейса не подтверждена; выплата зависит от остальных условий демо."


def _duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours} ч {remainder} мин" if remainder else f"{hours} ч"


def _money(amount: Decimal, currency: str) -> int | float:
    normalized = amount.quantize(Decimal("0.01"))
    if currency == "RUB" and normalized == normalized.to_integral_value():
        return int(normalized)
    return float(normalized)


def _money_text(amount: Decimal, currency: str) -> str:
    normalized = amount.quantize(Decimal("0.01"))
    value = f"{normalized:,.2f}".replace(",", " ").replace(".", ",")
    return value[:-3] if value.endswith(",00") else value


def _result(product: dict, status: str, explanation: str, **values) -> dict:
    amount = values.get("amount")
    if amount is None and status == "DENY":
        amount = Decimal("0")
    limit = product.get("limit")
    product_currency = product.get("currency", "RUB" if product["product_id"] == "ALFA-SR" else None)
    currency = values.get("currency", product_currency if amount is not None else None)
    if status != "APPROVE_CONDITIONAL" and values.get("delay_minutes") is not None and not values.get("threshold_not_met"):
        explanation = f"Длительность {_duration(values['delay_minutes'])}. {explanation}"
    if status == "DENY" and amount is not None and currency:
        explanation += f" По учебной формуле — {_money_text(amount, currency)} {'€' if currency == 'EUR' else '₽'}."
    limit_currency = product_currency if limit is not None else None
    limit_text = f"{_money_text(limit, limit_currency)} {'₽' if limit_currency == 'RUB' else '€'}" if limit is not None and limit_currency else None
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
        operator = "от 4 часов включительно" if product["threshold_inclusive"] else "строго больше 240 минут (4 часов)"
        return _result(product, "DENY", f"Длительность {duration} не достигает порога демо-модели: {operator}.", delay_minutes=minutes, event_type="delay", threshold_not_met=True, steps=[f"Задержка: {duration} ({minutes} минут).", f"Порог модели: {operator}.", "По этой учебной формуле выплата не начисляется."])

    flight_type = str(data.get("flight_type") or "").strip().lower()
    if flight_type and flight_type not in {"regular", "регулярный"}:
        return _result(product, "MANUAL_REVIEW", "Этот тип рейса не подтверждён для автоматического расчёта по карточке.", delay_minutes=minutes, event_type="delay", flight_type=flight_type)

    for field in ("risk_included", "period_ok", "territory_ok", "purchase_location_ok"):
        value = data.get(field)
        if value is False:
            return _result(product, "DENY", f"По данным формы условие «{FIELD_LABELS[field]}» не выполнено.", delay_minutes=minutes, event_type="delay", failed_condition=field)

    if product_id == "EVRO-SR" and data.get("previous_payout_paid") is True:
        return _result(product, "DENY", "Общий учебный лимит 50 € уже использован; повторная выплата по нему не рассчитывается.", delay_minutes=minutes, event_type="delay", previous_payout_paid=True, limit_exhausted=True, amount=Decimal("0"), currency="EUR")
    if data.get("exclusion_present") is True:
        return _result(product, "DENY", "По данным формы применимо исключение из учебных условий.", delay_minutes=minutes, event_type="delay")
    if data.get("cause") not in (None, "", "weather", "weather_event", "погода") and product_id == "ALFA-SR":
        return _result(product, "MANUAL_REVIEW", "Карточка не подтверждает автоматический расчёт для указанной причины.", delay_minutes=minutes, event_type="delay", cause=data.get("cause"))

    required = {"carrier_proof": True}
    if product_id == "EVRO-SR":
        required.update({"territory_ok": True, "previous_payout_paid": False})
    missing = [field for field, expected in required.items() if data.get(field) is None]
    missing.extend(field for field, expected in required.items() if data.get(field) is not None and data.get(field) is not expected)
    missing = list(dict.fromkeys(missing))
    if missing:
        labels = ", ".join(FIELD_LABELS.get(field, field) for field in missing)
        return _result(product, "NEED_INFO", f"Для учебного расчёта не хватает данных: {labels}.", delay_minutes=minutes, event_type="delay", missing_fields=missing, steps=[f"Учтённая задержка: {duration}.", f"Для расчёта суммы нужно предоставить: {labels}."])

    if product_id == "EVRO-SR":
        amount = min(product["fixed_amount"], product["limit"])
        explanation = f"По демо-правилам при задержке {duration} и выполнении условий карточки сумма составляет {_money_text(amount, 'EUR')} €. Общий лимит — {_money_text(product['limit'], 'EUR')} €. Валюта договора и территория покрытия конкретного рейса не подтверждены; это не решение страховщика."
        return _result(product, "APPROVE_CONDITIONAL", explanation, amount=amount, currency="EUR", delay_minutes=minutes, event_type="delay", previous_payout_paid=False, steps=[f"Задержка: {duration} ({minutes} минут).", "Порог модели: от 240 минут включительно.", f"Фиксированная сумма: {_money_text(amount, 'EUR')} €.", f"Общий лимит модели: {_money_text(product['limit'], 'EUR')} €."])

    if product_id == "ALFA-SR":
        hours_after_rule_start = minutes // 60 - 3
        paid_hours = min(12, max(0, hours_after_rule_start))
        raw_amount = product["rate"] * paid_hours
        amount = min(raw_amount, product["limit"])
        explanation = f"По демо-формуле задержка {duration} даёт предварительно {_money_text(amount, 'RUB')} ₽. Максимум модели — 15 000 ₽. Отсчёт с четвёртого полного часа — трактовка для демо, не подтверждённое решение страховщика."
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
