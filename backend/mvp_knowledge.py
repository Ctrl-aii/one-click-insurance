import re
from pathlib import Path
from backend.mvp_rules import RULES_VERSION


TERMS_PATH = Path(__file__).resolve().parent.parent / "docs" / "mvp-terms.md"
HELP_PATH = Path(__file__).resolve().parent.parent / "docs" / "mvp-help.md"
CLAUSE_PATTERN = re.compile(r"^\| `([A-Z0-9-]+)` \| (.+) \|$")


_RU_MIXED_LOOKALIKES = str.maketrans("aceopxykmbth","асеорхукмвтн")


def normalize_query(text: str) -> str:
    normalized = text.lower().replace("ё", "е")
    # Correct lookalike typos only inside already Cyrillic words. Preserve
    # English UI terms (PDF, ICS) and flight numbers such as SU123.
    normalized = re.sub(r"[a-zа-я]{3,}", lambda m: m[0].translate(_RU_MIXED_LOOKALIKES)
                        if re.search(r"[а-я]",m[0]) and re.search(r"[a-z]",m[0])
                        else m[0],normalized)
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
        r"(?:а\s*(?:если|при|почему|сколько|какой|какая|какие|что|еще|другие|вариант\w*|лимит\w*|предел\w*)|и\s*(?:если|какой|какая|какие|сколько|еще|другие|вариант\w*)|то\s+есть|значит|получается|тогда|это|он|она|они|его|ее|там|такой|такая|без\s+него|с\s+ним)\b",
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


def has_current_product_reference(question: str, history: list[dict[str, str]] | None = None) -> bool:
    conversation = " ".join(
        [question, *(
            turn.get("content", "")
            for turn in (history or [])[-8:]
            if turn.get("role") == "user" and isinstance(turn.get("content"), str)
        )]
    )
    return bool(re.search(r"\b(?:альфа(?:\s*тревел)?|евро\s*инс)\w*\b", normalize_query(conversation)))


def weather_followup_kind(text):
    """Only brief questions about a prior widget, not arbitrary follow-ups."""
    normalized = normalize_query(text).strip()
    if len(normalized.split()) > 15 or re.search(r"страх|полис|выплат|рубл|билет|сегодня|завтра|в целом|вообще", normalized):
        return None
    if re.search(r"вылет", normalized) and re.search(r"прилет|посадк|прибыти", normalized) and re.search(r"или|касает|относит|одинаков|отлич", normalized):
        return "airport_comparison" if re.search(r"одинаков|отлич|сравн", normalized) else "airport"
    if re.search(r"^\s*(?:а |и )?(?:(?:какой|какая|какие)\s+(?:именно\s+)?(?:фактор|причин|прогноз)|(?:то есть\s+)?это .{0,30}(?:прилет|посадк)|(?:на|по|в)\s+прилет|почему(?:\s+(?:так|именно|высок\w*|низк\w*|такой\w*|оценил\w*)){0,3}\s*[?!.]*$)",normalized):
        return "airport" if re.search(r"прилет|посадк",normalized) else "factor"
    if re.fullmatch(r"(?:а |и )?(?:что (?:именно )?(?:повлияло|это значит)|из-за чего(?: именно| это)?|откуда (?:взялась )?(?:эта |такая )?оценка|как это понимать|почему (?:такой|этот) уровень|(?:можно )?поподробнее (?:про|о) причин\w*)[?!. ]*",normalized):
        return "factor"
    if re.search(r"задерж|отмен|опаздыва|опозд", normalized) and re.search(r"подтверж|точно|означа|будет|известно|уже", normalized):
        return "status"
    return None


def displayed_rating_status_question(question):
    """Distinguish a visible forecast's meaning from an official flight-status request."""
    return bool(weather_followup_kind(question)=="status" and re.search(
        r"\b(?:low|medium|high)\b|риск|оценк|виджет|плашк|знач[еи]т.{0,20}погод",normalize_query(question)))


def previous_weather_widget(history):
    for turn in reversed((history or [])[-6:]):
        if turn.get("role") != "user":
            continue
        previous = normalize_query(turn.get("content", "")).strip()
        if widget_reference(previous) or asks_about_recommendation(previous) or re.fullmatch(
                r"(?:а )?почему (?:рекомендуете|советуете|предлагаете)[?.! ]*",previous):
            return True
        if not weather_followup_kind(previous):
            break
    return False


def widget_reference(question, history=None):
    """An on-screen reference, not a general insurance or meteorology topic."""
    text = normalize_query(question).strip()
    if re.search(r"\b(?:вообще|в целом|обычно|в принципе)\b", text):
        return False
    anchor = re.search(r"\b(?:тут|здесь|сверху|показан\w*|эт[аоиу]|этот|этом|моей|моего|моем|мой|мою|выбран\w*)\b", text)
    if weather_followup_kind(text) and previous_weather_widget(history):
        return True
    subject = re.search(r"плашк|бейдж|виджет|оценк|риск|уровень|уровня|видимост|прогноз|погод", text)
    if re.search(r"погод|прогноз|видимост",text) and re.search(r"на карточке|по моему|в виджете",text):
        return True
    if anchor and subject:
        # A risk covered by a policy is not necessarily the weather rating.
        if re.search(r"покры|исключен|по (?:моему |этой |моей )?(?:полис|страхов|карточк)|в (?:моей |этой )?(?:страховк|карточк)", text) and not re.search(r"погод|виджет|плашк|видимост", text):
            return False
        return True
    if re.fullmatch(r"(?:а )?(?:почему|зачем|чем) (?:мне )?это (?:полезно|нужно)[ ?.!.]*", text):
        return True
    if re.fullmatch(r"(?:а |и )?(?:почему|из-за чего|откуда (?:это|цифра)|аэропорт прилета|в каком аэропорту|какой (?:фактор|аэропорт|интервал)|какая (?:там )?видимость|на какое время|насколько свежие данные|что это значит)[?!. ]*", text):
        prev = next((item["content"] for item in reversed(history or []) if item.get("role") == "user"), "")
        return bool(prev and (widget_reference(prev) or asks_about_recommendation(prev) or
                              asks_for_trip_specific_context(prev) and re.search(r"погод|прогноз|полез|риски", normalize_query(prev))))
    return False


def asks_about_recommendation(question: str) -> bool:
    text = normalize_query(question)
    reason = re.search(r"почему|зачем|из-за чего|чем обуслов|причин|что повлия|что значит|объясн|откуда", text)
    level = re.search(r"\b(?:high|medium|low)\b|уров\w*.{0,15}риск|погодн\w* оценк", text)
    offer = re.search(r"предлага|предлож|совету|рекоменд", text) and re.search(r"страх|полис", text)
    return bool(reason and (level or offer and re.search(r"\b(?:мне|моя|мой|моей|моего|этот|этом|здесь|показан\w*)\b", text)))


def asks_for_trip_specific_context(question: str, history: list[dict[str, str]] | None = None) -> bool:
    normalized = normalize_query(question).strip()
    if re.search(r"\b[a-z]{2}\s?[- ]?\d{2,4}\b|\bиз\s+[а-я-]+\s+в\s+[а-я-]+\b|\b(?:я\s+лечу|мой\s+рейс)\s+(?:в|из|до)\s+[а-я-]+\b", normalized):
        return False
    if asks_about_recommendation(question) or widget_reference(question, history):
        return True
    trip = r"(?:рейс\w*|перелет\w*|полет\w*|маршрут\w*|поездк\w*|вылет\w*)"
    reference = r"(?:мо(?:й|я|е|ем|ей|ему|ю|его|их)|эт(?:от|а|о|ом|ой|ому|у|ого)|данн\w*|выбранн\w*|сохраненн\w*)"
    if re.search(rf"\b{reference}\s+{trip}\b|\b{trip}\s+(?:у\s+меня|котор\w*\s+я\s+выбрал\w*)\b", normalized):
        return True
    if re.search(r"\b(?:(?:куда|откуда)\s+я\s+лечу|я\s+лечу|у\s+меня\s+(?:какой|когда|во\s+сколько)|(?:какой|когда|во\s+сколько).{0,20}у\s+меня\s+(?:рейс|вылет|прилет|маршрут|полет))\b", normalized):
        return True
    if re.search(r"\b(?:погод\w*|прогноз\w*|расписан\w*).{0,35}\b(?:аэропорт\w*\s+(?:вылета|прилета)|вылета|прилета)\b", normalized):
        return True
    if re.search(r"\b(?:статус|номер|время\s+(?:вылета|прилета)|когда\s+(?:вылет|прилет))\b", normalized) and re.search(rf"\b{trip}\b", normalized):
        return not bool(re.search(r"\b[a-z]{2}\s?\d{2,4}\b|\b(?:из|до|в)\s+[а-я]{4,}", normalized))
    if re.search(rf"\b(?:задержан\w*|отменен\w*|опаздыва\w*)\s+ли\s+{trip}\b", normalized):
        return not bool(re.search(r"\b[a-z]{2}\s?\d{2,4}\b|\b(?:из|до|в)\s+[а-я]{4,}", normalized))
    if re.search(r"\b(?:почему|из-за\s+чего)\s+(?:задержали|отменили|задержан|отменен)\s+рейс\b", normalized):
        return not bool(re.search(r"\b[a-z]{2}\s?\d{2,4}\b|\b(?:из|до|в)\s+[а-я]{4,}", normalized))
    if re.search(r"\b(?:а\s+)?(?:там|на\s+нем|у\s+него|в\s+нем|тогда)\b", normalized) and is_contextual_follow_up(normalized):
        previous = next((turn.get("content", "") for turn in reversed(history or []) if turn.get("role") == "user"), "")
        return bool(previous and asks_for_trip_specific_context(previous))
    return False


def local_trip_answer(question: str, trip: dict, history: list[dict[str, str]] | None = None) -> str | None:
    if not asks_for_trip_specific_context(question, history):
        return None
    normalized = normalize_query(question)
    if re.search(r"страхов\w*|полис\w*|тариф\w*|компенсац\w*|выплат\w*", normalized):
        return None
    route = " — ".join(str(trip[key]) for key in ("origin", "destination") if trip.get(key))
    number = trip.get("flight_number") or trip.get("flight_id")
    departure = trip.get("departure_date")
    if re.search(r"статус|задержан\w*\s+ли|отменен\w*\s+ли|почему.{0,30}(?:задерж|отмен)|из-за\s+чего.{0,30}(?:задерж|отмен)", normalized):
        return "Фактический статус выбранного рейса не проверен. Проверьте табло аэропорта или приложение авиакомпании."
    if re.search(r"какой\s+у\s+меня\s+рейс|номер.{0,20}рейс|город\w*.{0,16}(?:вылета|назначения|прилета)|(?:куда|откуда)\s+я\s+лечу|(?:когда|во\s+сколько).{0,20}(?:вылет|прилет|рейс)|расскажи.{0,20}(?:мой|моем|моей).{0,15}(?:рейс|поездк|маршрут|полет)", normalized):
        details = [route, f"Рейс {number}" if number else "", f"Дата вылета {departure}" if departure else ""]
        return ". ".join(value for value in details if value) + "." if any(details) else None
    return None


def project_scope_reply(question: str, history: list[dict[str, str]] | None = None, product_context: bool = False) -> str | None:
    normalized = normalize_query(question).strip()
    if not normalized:
        return None
    social_message = bool(re.fullmatch(r"(?:привет(?:ик)?|здравствуй(?:те)?|здрасьте|добрый день|доброе утро|добрый вечер|салют|хай|йо|спасибо(?: большое)?|благодарю|спс|пожалуйста|как дела|как ты|что нового|ок(?:ей)?|ладно|ясно|ага|понял(?:а)?|да|нет|неа)[?!., ]*", normalized))
    joke_request = bool(re.search(r"шутк|анекдот|пошути|что-нибудь смешн", normalized))
    project_topic = bool(re.search(
        r"страх\w*|полис\w*|аль?ф\w*|евро\s*инс|выплат\w*|компенсац\w*|рейс\w*|вылет\w*|авиа\w*|билет\w*|аэропорт\w*|перевозчик\w*|погод\w*|прогноз\w*|маршрут\w*|поездк\w*|путешеств\w*|задерж\w*|опозд\w*|отмен\w*|багаж\w*|тариф\w*|услов\w*|карточк\w*|покрыт\w*|оплат\w*|подтвержден\w*|документ\w*|регистрац\w*|посадоч\w*|заявлен\w*|возврат\w*|мои поездки|поддержк\w*|профил\w*|аккаунт\w*|сервис\w*|приложени\w*|сайт\w*|проект\w*|кнопк\w*|экран\w*|интерфейс\w*|giga\s*chat|ассистент\w*|помощник\w*|чат\w*|гитхаб|репозитор\w*|ветк\w*|коммит\w*|сервер\w*|api\b",
        normalized,
    )) or bool(re.search(r"калькулятор.{0,35}(?:выплат|страх|поездк|проект|сайт|приложени)|(?:выплат|страх|поездк).{0,35}калькулятор", normalized))
    if product_context and re.fullmatch(r"(?:а\s+)?(?:(?:как\w*|что|кто)\s+)?(?:из них\s+)?(?:дешевле|дороже)[\s?!.,]*", normalized):
        return None
    if product_context and re.fullmatch(r"(?:а\s+)?(?:(?:у|по|для)\s+)?(?:мо[еийя]\w*|цен[аыуе]|почем|лимит\w*|стоимост\w*|сколько стоит)[\s?!.,]*", normalized):
        return None
    if social_message or joke_request or project_topic or asks_about_recommendation(question):
        return None
    recent = " ".join(
        turn.get("content", "")
        for turn in (history or [])[-8:]
        if turn.get("role") in {"user", "assistant"} and isinstance(turn.get("content"), str)
    )
    recent_project_topic = has_current_product_reference(recent) or bool(re.search(
        r"страх\w*|полис\w*|выплат\w*|компенсац\w*|калькулятор|рейс\w*|вылет\w*|авиа\w*|билет\w*|аэропорт\w*|перевозчик\w*|погод\w*|прогноз\w*|маршрут\w*|поездк\w*|путешеств\w*|задерж\w*|опозд\w*|отмен\w*|багаж\w*|тариф\w*|услов\w*|карточк\w*|покрыт\w*|мои поездки|приложени\w*|сайт\w*|проект\w*",
        normalize_query(recent),
    ))
    if recent_project_topic and re.match(r"(?:то есть|значит|получается)\b", normalized):
        return None
    followup_tokens = set(re.findall(r"[а-яa-z0-9]+", normalized))
    allowed_followup_tokens = {
        "а", "и", "ну", "если", "при", "почему", "сколько", "какой", "какая", "какие", "что", "где", "куда", "как", "есть", "ли", "еще", "другие", "вариант", "варианты", "можно", "нужно", "дальше", "подробнее", "это", "он", "она", "они", "его", "ее", "там", "тогда", "ровно", "точно", "до", "после", "час", "часа", "часов", "минут", "мин", "лимит", "предел", "максимум", "выбрать", "лучше", "стоит", "дороже", "дешевле", "разница", "различие", "карточка", "карточки", "полис", "полиса", "страховка", "страховки", "выплата", "выплаты", "рейс", "рейса", "задержка", "задержки", "отмена", "отмены", "калькулятор", "рублей", "руб", "евро", "4", "5", "6", "7", "8", "9", "10"
    }
    is_elliptical_followup = (is_contextual_follow_up(normalized) or normalized in {"подробнее", "а подробнее", "и подробнее", "почему", "а почему", "а сколько", "сколько", "какой", "какая", "какие", "где", "куда", "а где", "а как", "а что дальше", "что дальше", "и что дальше", "а дальше", "и дальше"}) and len(followup_tokens) <= 8 and followup_tokens <= allowed_followup_tokens
    if (product_context or recent_project_topic) and is_elliptical_followup:
        return None
    return "Я помощник СпасибоТревел по авиапоездкам, рейсам и учебной страховке. Этот вопрос вне темы сервиса."


def contextual_plan(question: str, history: list[dict[str, str]] | None = None) -> str | None:
    if has_current_product_reference(question, history):
        return None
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
        return "Я GigaChat, помощник СпасибоТревел по авиапоездкам и учебной страховке. Помогу разобраться с рейсом и условиями полиса."
    if re.fullmatch(r"как (?:у тебя )?(?:дела|ты)", text):
        return "Всё хорошо, спасибо! Чем помочь с поездкой?"
    if re.fullmatch(r"(?:привет|здравствуй|здравствуйте|добрый день|доброе утро|добрый вечер|салют|хай)", text):
        return "Привет! Чем помочь с поездкой или страховкой?"
    if re.search(
        r"\bчто\s+ты\s+умеешь\b|\bчто\s+ты\s+можешь\b|\bчем\s+(?:ты\s+)?можешь\s+помочь\b|"
        r"\bкакие\s+вопросы\s+можно\s+задать\b|"
        r"\bна какие (?:вопросы|запросы) отвеча(?:ешь|ете)\b|"
        r"\bна какие (?:вопросы|запросы) отвечает (?:ваш )?(?:ии[- ]?)?помощник(?: спасиботревел)?$",
        text,
    ):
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
    if plan_id in ("basic", "extended"):
        if any(word in text for word in ("страхов", "защит", "тариф", "сравн")):
            selected.append("HELP-INSURANCE")
    elif any(word in text for word in ("страхов", "застрах", "защит", "тариф", "сравн")):
        selected.append("HELP-PRODUCT-CHOICE")
    if any(word in text for word in ("оформ", "купить", "оплат", "корзин", "застрах", "добавить страхов", "добавить полис", "подключить страхов")):
        selected.append("HELP-PURCHASE")
    asks_about_claim_steps = any(word in text for word in ("заявлен", "обращен", "что делать", "страхового случая", "после случая", "куда написать", "куда отправить", "как получить выплат", "как подать", "куда обратиться")) or bool(re.search(r"калькулятор.{0,30}выплат|выплат.{0,30}калькулятор", text))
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


def retrieve_current_help_clauses(question: str) -> list[dict[str, str]]:
    return [
        item for item in retrieve_clauses(question)
        if item.get("source_document") == "docs/mvp-help.md" and item.get("rule_id") not in {"HELP-CLAIM", "HELP-INSURANCE"}
    ]
