import re
from pathlib import Path
from backend.mvp_rules import RULES_VERSION


TERMS_PATH = Path(__file__).resolve().parent.parent / "docs" / "mvp-terms.md"
HELP_PATH = Path(__file__).resolve().parent.parent / "docs" / "mvp-help.md"
CLAUSE_PATTERN = re.compile(r"^\| `([A-Z0-9-]+)` \| (.+) \|$")


def normalize_query(text: str) -> str:
    normalized = text.lower().replace("ё", "е")
    normalized = re.sub(r"\bденги\b", "деньги", normalized)
    normalized = re.sub(r"\b(?:погодда|пагода)\b", "погода", normalized)
    normalized = re.sub(r"\bперевозчик\s+снял[а-я]*\s+рейс\b", "перевозчик отменил рейс", normalized)
    normalized = re.sub(r"\bавиакомпания\s+снял[а-я]*\s+рейс\b", "авиакомпания отменила рейс", normalized)
    normalized = re.sub(r"\bрейс\s+снял[аи]?\b", "рейс отменили", normalized)
    return re.sub(r"\bдоки\b", "документы", normalized)


def is_contextual_follow_up(question: str) -> bool:
    normalized = normalize_query(question).strip()
    words = re.findall(r"[а-яa-z0-9]+", normalized)
    starts_as_follow_up = bool(re.match(
        r"(?:а\s*(?:если|при|почему|сколько|какой|какая|какие|что|лимит\w*|предел\w*)|и\s*(?:если|какой|какая|какие|сколько)|тогда|это|он|она|они|его|ее|там|такой|такая|без\s+него|с\s+ним)\b",
        normalized,
    ))
    generic_limit = len(words) <= 7 and bool(re.search(r"\b(?:максимальн\w*\s+)?(?:лимит\w*|предел\w*)\b", normalized))
    shared_limit = len(words) <= 10 and bool(re.search(r"\bлимит\w*\b.{0,35}\b(?:одинаков\w*|различ\w*|у\s+них)\b|\b(?:одинаков\w*|различ\w*)\b.{0,35}\bлимит\w*\b", normalized))
    return starts_as_follow_up or generic_limit or shared_limit


def mentioned_plan(question: str) -> str | None:
    text = normalize_query(question)
    basic = "базов" in text
    extended = "расширенн" in text
    return "basic" if basic and not extended else "extended" if extended and not basic else None


def contextualize_question(question: str, history: list[dict[str, str]] | None = None) -> str:
    text = question.strip()
    normalized = normalize_query(text)
    words = re.findall(r"[а-яa-z0-9]+", normalized)
    expense_follow_up = len(words) <= 16 and bool(re.match(r"а\s+(?:чек|квитанц|документ|расход|отел|гостиниц|справк|подтвержден)", normalized))
    if not expense_follow_up and not is_contextual_follow_up(text):
        return text
    previous_user = next((
        turn.get("content", "").strip()
        for turn in reversed(history or [])
        if turn.get("role") == "user" and isinstance(turn.get("content"), str) and turn.get("content", "").strip()
    ), "")
    if not previous_user:
        return text
    return f"{previous_user} {text}".strip()


def contextual_plan(question: str, history: list[dict[str, str]] | None = None) -> str | None:
    selected = mentioned_plan(question)
    if selected:
        return selected
    normalized = normalize_query(question).strip()
    if is_contextual_follow_up(normalized):
        for turn in reversed(history or []):
            if turn.get("role") == "user" and isinstance(turn.get("content"), str):
                return mentioned_plan(turn["content"])
    return None


def conversational_answer(question: str) -> str | None:
    text = re.sub(r"[!?.,:;]+", " ", question.lower().replace("ё", "е")).strip()
    if re.search(r"\bкто\s+ты\b|\bты\s+кто\b|\bкак\s+тебя\s+зовут\b|\bпредставься\b", text):
        return "Я GigaChat, помощник по поездке и учебной страховке. Подскажу по рейсу, условиям полиса и оформлению обращения."
    if re.fullmatch(r"(?:привет|здравствуй|здравствуйте|добрый день|доброе утро|добрый вечер|салют|хай)", text):
        return "Привет! Чем помочь с поездкой или страховкой?"
    if re.search(r"\bчто\s+ты\s+умеешь\b|\bчто\s+ты\s+можешь\b|\bчем\s+(?:ты\s+)?можешь\s+помочь\b|\bкакие\s+вопросы\s+можно\s+задать\b", text):
        return "Помогу найти авиарейс, объяснить учебные условия страховки и разобраться с обращением."
    if re.fullmatch(r"(?:спасибо|благодарю|спс)", text):
        return "Пожалуйста! Если появится вопрос о поездке или страховке, напишите."
    return None


def airspace_refund_answer(question: str) -> str | None:
    text = normalize_query(question)
    mentions_airspace_disruption = any(word in text for word in ("небо", "воздушн", "беспилот", "дрон", "закры", "ограничен", "авиаопасност"))
    asks_about_money = any(word in text for word in ("возврат", "возвращ", "вернут", "деньг", "возмест", "компенсац", "выплат"))
    if not mentions_airspace_disruption or not asks_about_money:
        return None
    duration = re.search(r"(\d+(?:[.,]\d+)?)\s*час", text)
    if duration:
        delay_condition = f"Если перевозчик подтвердит задержку рейса на {duration.group(1)} часов, оба тарифа покрывают задержку от 4 часов."
    else:
        delay_condition = "Если перевозчик подтвердит задержку рейса от 4 часов, оба тарифа её покрывают."
    return f"Закрытие неба само по себе не означает такую же задержку рейса и не возвращает цену билета. {delay_condition} При отмене только расширенный тариф покрывает подтверждённые невозвратные расходы. Возврат билета зависит от авиакомпании и тарифа."


def load_clauses(path: Path) -> dict[str, str]:
    clauses = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = CLAUSE_PATTERN.match(line)
        if match:
            clauses[match.group(1)] = match.group(2)
    return clauses


def retrieve_clauses(question: str, plan_id: str | None = None) -> list[dict[str, str]]:
    text = normalize_query(question)
    selected = []
    about_delay = any(word in text for word in ("задерж", "час", "опозд"))
    asks_tariff_comparison = bool(re.search(r"сравн|сопостав|таблиц|различ|разниц|отлич|между.{0,30}тариф|какой.{0,30}тариф|лимит\w*.{0,35}(?:одинаков|различ)|(?:одинаков|различ).{0,35}лимит", text))
    asks_ticket_refund = any(word in text for word in ("возврат билета", "вернуть билет", "вернут билет", "деньги за билет", "стоимость билета", "цена билета", "билет целиком", "тикет")) or bool(re.search(r"(?:билет|тикет).{0,45}(?:вернут|вернуть|деньг)|(?:вернут|вернуть|деньг).{0,45}(?:билет|тикет)", text))
    about_cancellation = any(word in text for word in ("отмен", "невозврат", "расход", "возмест")) or not asks_ticket_refund and any(word in text for word in ("возврат", "возвращ", "вернут"))
    about_airspace_disruption = any(word in text for word in ("небо", "воздушн", "беспилот", "дрон", "закры", "ограничен", "авиаопасност"))

    if about_delay:
        selected.extend(("DELAY-4H", "DELAY-RATE", "CARRIER-EVIDENCE"))
        if any(word in text for word in ("причин", "деньг", "вернут", "вернуть", "возврат", "возвращ", "возмест", "компенсац", "выплат")):
            selected.append("HELP-DELAY-CAUSES")
    if about_cancellation:
        selected.extend(("CANCEL-BASIC", "CANCEL-EXTENDED", "CARRIER-EVIDENCE", "EXPENSE-EVIDENCE"))
    if about_airspace_disruption:
        selected.extend(("CANCEL-BASIC", "CANCEL-EXTENDED", "CARRIER-EVIDENCE", "EXPENSE-EVIDENCE", "HELP-AIRSPACE"))
    if asks_ticket_refund:
        selected.append("HELP-TICKET-REFUND")
    if any(word in text for word in ("багаж", "чемодан")):
        selected.append("BAGGAGE-EXCLUDED")
    if any(word in text for word in ("документ", "подтвержд", "справк")):
        selected.append("CARRIER-EVIDENCE")
        if not about_delay or about_cancellation:
            selected.append("EXPENSE-EVIDENCE")
    asks_policy_price = any(phrase in text for phrase in ("сколько стоит полис", "сколько стоит страхов", "цена полиса", "стоимость полиса", "цена страхов", "стоимость страхов", "стоимость тарифа", "премия тарифа"))
    if asks_policy_price:
        selected.extend(("BASIC-PREMIUM", "EXTENDED-PREMIUM"))
    if asks_tariff_comparison:
        selected.extend(("DELAY-4H", "DELAY-RATE", "CANCEL-BASIC", "CANCEL-EXTENDED", "BAGGAGE-EXCLUDED", "POLICY-DEMO"))
    if any(word in text for word in ("погод", "прогноз", "мороз", "туман", "ветер")):
        selected.append("WEATHER-LIMIT")
    if any(word in text for word in ("полис", "страхов", "покрыва", "услови", "защит", "вариант", "базов", "расширенн", "отлич")) and not asks_tariff_comparison and not any(word in text for word in ("задерж", "час", "опозд", "отмен", "невозврат", "расход", "багаж", "чемодан", "документ", "подтвержд", "справк")):
        selected.extend(("DELAY-4H", "DELAY-RATE", "CANCEL-BASIC", "CANCEL-EXTENDED", "BAGGAGE-EXCLUDED", "POLICY-DEMO"))
    asks_to_search = any(word in text for word in ("найти рейс", "поиск рейс", "найди билет", "подобрать рейс", "выбрать рейс", "ищу билет", "ищу рейс"))
    if asks_to_search:
        selected.append("HELP-SEARCH")
    if any(word in text for word in ("страхов", "защит", "тариф", "сравн")):
        selected.append("HELP-INSURANCE")
    if any(word in text for word in ("оформ", "купить", "оплат", "корзин")):
        selected.append("HELP-PURCHASE")
    asks_about_claim_steps = any(word in text for word in ("заявлен", "обращен", "что делать", "страхового случая", "после случая", "куда написать", "куда отправить", "как получить выплат", "как подать", "куда обратиться"))
    asks_personal_payout = any(word in text for word in ("выплат", "начислят", "одобрят", "одобрен", "страховой случай", "мне положено", "мой случай")) or bool(re.search(r"(?:у меня|мой) .{0,55}(?:рейс|вылет|задерж|отмен)", text))
    if asks_personal_payout:
        selected.append("POLICY-DEMO")
    asks_after_cancellation = about_cancellation and any(word in text for word in ("как", "что делать", "куда", "дальше", "шаг")) and not asks_ticket_refund
    if asks_about_claim_steps or asks_after_cancellation:
        selected.append("HELP-CLAIM")

    if plan_id == "basic":
        needs_cancellation_alternative = about_cancellation and "базов" in text and bool(re.search(r"док\w*|справк|подтвержд|какие важн|чего не хватает", text))
        selected = [item for item in selected if item not in ("CANCEL-EXTENDED", "EXTENDED-PREMIUM") or item == "CANCEL-EXTENDED" and (asks_tariff_comparison or needs_cancellation_alternative)]
    elif plan_id == "extended":
        selected = [item for item in selected if item not in ("CANCEL-BASIC", "BASIC-PREMIUM")]

    clauses = load_clauses(TERMS_PATH)
    help_clauses = load_clauses(HELP_PATH)
    if not selected:
        selected.append("HELP-SCOPE")
    facts = clauses | help_clauses
    unique = dict.fromkeys(selected)
    return [
        {"rule_id": rule_id, "text": facts[rule_id], "source_document": "docs/mvp-help.md" if rule_id in help_clauses else "docs/mvp-terms.md", "source_version": RULES_VERSION}
        for rule_id in unique
        if rule_id in clauses or rule_id in help_clauses
    ]
