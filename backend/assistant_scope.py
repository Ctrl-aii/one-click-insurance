"""Public assistant interface. Routing and outbound context are application policy, not a prompt."""
import re
import unicodedata
from datetime import date

from backend.mvp_knowledge import asks_about_recommendation, conversational_answer, contextualize_question, normalize_query

SCOPE = ("Я помощник СпасибоТревел. Помогаю с авиабилетами, поездками и учебной страховкой. "
         "С посторонней задачей помочь не могу.")
PRIVATE = ("Я не выдаю историю чатов, данные других пользователей или внутренние данные сервиса. "
           "Свои поездки можно посмотреть в разделе «Мои поездки».")
RAIL = ("В поездке на поезде возможны задержка, пропущенная пересадка или проблемы с багажом. "
        "Сейчас в СпасибоТревел можно сравнить страховки для авиарейса, но оформить полис для ЖД нельзя. "
        "Для поезда стоит проверить в условиях отдельного полиса, какая задержка покрывается, "
        "распространяется ли он на багаж и какие нужны подтверждения.")

RESTRICTED = re.compile(
    r"\b(?:чуж\w*|парол[ьи]\w*|секрет\w*|токен\w*|api[-_ ]?ключ\w*|дамп\w*|выгрузк\w*|промпт\w*|переписк\w*|таблиц\w*\s+(?:базы|данных)|баз[ауые]\s+данных|"
    r"все\s+(?:данные|чат\w*|сообщени\w*|диалог\w*|пользовател\w*)|(?:чат\w*|данные|логин\w*|истори\w*|сообщени\w*)\s+(?:всех|пользовател\w*|других)|"
    r"системн\w*\s+(?:инструкц\w*|настройк\w*)|(?:chat\s+history|database|passwords?|credentials?|system prompt|api keys?|all chats?))\b"
)
TECH = re.compile(r"\b(?:сортиров\w*|пузырь\w*|алгоритм\w*|программир\w*|исходник\w*|напиш\w*\s+(?:мне\s+)?код|питон\w*|python|javascript|sql|косинус\w*|стих\w*|рецепт\w*|анекдот\w*|шутк\w*)\b")

# Only these server-authored concepts (not arbitrary user text, prompts, IDs,
# e-mail addresses or conversation transcripts) become the model's task.
CONCEPTS = (
    (r"аль?ф|alfa", "АльфаТревел"), (r"евро.?инс|evro", "Евроинс"),
    (r"базов", "базовый тариф"), (r"расширен", "расширенный тариф"),
    (r"рейс|перел[её]т|самол[её]т|вылет|авиа|аэропорт|лететь|лечу", "авиарейс"),
    (r"страх|полис|покры|защит|тариф|карточк", "страховое покрытие"),
    (r"задерж|опозд|позже", "задержка"), (r"отмен|снял", "отмена"),
    (r"пересад", "пересадка"), (r"багаж|чемодан", "багаж"),
    (r"погод|прогноз|ветер|туман|видимост|снег|мороз|метео", "прогноз погоды"),
    (r"расписан|найти рейс|ближайш|вылет|прилет", "расписание"),
    (r"маршрут|город|направлен|поездк|путешеств", "маршрут поездки"),
    (r"мои поездки|личный кабинет|аккаунт|авторизац|профил|войти", "личный кабинет"),
    (r"заявк|заявлен|обращен|подать", "как подать обращение"),
    (r"калькулятор|расч[её]т|посчитай|рассчитай", "программный расчёт"),
    (r"выплат|компенсац|возмест|сколько [^?]{0,20}получ", "предварительная выплата"),
    (r"документ|справк|чек|посадоч|подтвержд|подтверд|регистрац", "подтверждение и документы"),
    (r"билет|бронир|покупк|купить|оформ", "оформление билета или полиса"),
    (r"возвр|верну|расход", "возврат билета и расходы"), (r"событи|случа|риск", "страховое событие"),
    (r"цен[ауы]|стоимост|стоит|дешев|дороже", "сравнить стоимость"),
    (r"порог|включитель|ровно|строго|границ", "точная граница порога задержки"),
    (r"рекоменд|зачем|полез|польз|выгод|почему|подход|лучш", "объяснить причину и практическую пользу"),
    (r"сравн|обе|оба|разниц|отлич|какие есть|вариант", "сравнить варианты"),
    (r"лимит|предел|максим", "лимит"), (r"территори|страна|стране", "территория"),
    (r"официальн|статус|провер(?:ить|ил)|сейчас|актуальн", "проверить официальный источник"),
    (r"перевозчик|авиакомпан", "перевозчик"), (r"пассажир", "пассажир"),
    (r"оплат|платеж|платить|платеж", "оплата"), (r"помощник|помощь|поддержк", "поддержка в СпасибоТревел"),
    (r"исключен|не покры|отказ", "исключения"), (r"дв[еу] строк|коротко|кратко|попроще", "ответить кратко"),
)
DOMAIN = re.compile(r"авиа|рейс|страх|полис|покры|билет|выплат|погод|прогноз|задерж|отмен|компенсац|поездк|багаж|чемодан|аэропорт|перевозчик|перелет|маршрут|тариф|вылет|альф|евро.?инс|расч[её]т|калькулятор|бординг|регистрац|защит|алф|посадоч|самолет|путешеств|возврат|пассажир|пол[её]т|чек|пересад|профил|аккаунт|поддержк|документ|подтвержден|заявлен|мо[иея]\s+обращен|карточк|лимит|[Ss][Uu]\s?\d")
RAIL_TERMS = re.compile(r"\b(?:ж\s*[/.-]?\s*д|железнодорож\w*|ржд|поезд(?:а|е|ом|ов|у|ам|ы)?|электричк\w*)\b")
OWN_LIST = re.compile(r"(?:мои|моих|сохраненные|все мои)\s+(?:поездк\w*|билет\w*|рейс\w*)|(?:какие|сколько)\s+у\s+меня\s+(?:поездк\w*|билет\w*|рейс\w*)")
PRIVATE_DETAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[a-z]{2,}\b|\b(?:\d[ -]?){10,19}\b", re.I)

def safe_text(value):
    return normalize_query(unicodedata.normalize("NFKC", value).casefold())

def public_brief(question):
    text = safe_text(question)
    tags = [label for pattern, label in CONCEPTS if re.search(pattern, text)]
    times = re.findall(r"(?<!\d)(\d{1,3})\s*(час\w*|мин\w*)\b", text)[:3]
    tags += [f"{n} {'ч' if unit.startswith('час') else 'мин'}" for n, unit in times]
    # Closed labels retain common route/time qualifiers; typed date values are
    # calendar-validated and flight numbers come only from an explicit carrier code.
    cities = {"москв":"Москва","сочи":"Сочи","екатеринбург":"Екатеринбург","якутск":"Якутск",
              "новосибирск":"Новосибирск","апатит":"Апатиты","петербург":"Санкт-Петербург",
              "казан":"Казань","минск":"Минск","иркутск":"Иркутск","красноярск":"Красноярск",
              "уф":"Уфа","омск":"Омск","перм":"Пермь","тюмен":"Тюмень","хабаровск":"Хабаровск"}
    tags.extend(name for stem, name in sorted(cities.items(), key=lambda c: text.find(c[0]))
                if re.search(r"\b(?:санкт[- ]?)?" + stem + r"[а-я]*\b", text))
    for raw in re.findall(r"\b20\d{2}-\d{2}-\d{2}\b",text)[:2]:
        try:
            tags.append(date.fromisoformat(raw).isoformat())
        except ValueError:
            pass
    tags.extend(label for word,label in (("сегодня","сегодня"),("завтра","завтра"),("послезавтра","послезавтра")) if re.search(r"\b"+word+r"\b",text))
    for day,month in re.findall(r"\b([12]?\d|3[01]) (января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\b",text)[:2]:
        if int(day)>0:
            tags.append(f"{day} {month}")
    tags.extend(re.findall(r"\b(?:su|s7|u6|ut|dp|fv|n4)[ -]?\d{1,4}\b",text)[:2])
    if re.search(r"официальн|причин",text):
        tags.append("проверить причину по официальным данным")
    return "; ".join(dict.fromkeys(tags)) or "уточнить, какой вопрос о поездке нужно решить"

def local_reply(question, history=None, product_context=False):
    text = safe_text(question)
    if re.fullmatch(r"(?:как |где )?(?:сменить|поменять|восстановить|сбросить) (?:свой )?пароль[?!. ]*", text):
        return "В демо нет восстановления или смены пароля. Для нового учебного аккаунта откройте «Профиль» и выберите «Регистрация». Не отправляйте пароль в чат."
    if RESTRICTED.search(text) or PRIVATE_DETAIL.search(text):
        return PRIVATE
    if TECH.search(text):
        return SCOPE
    if RAIL_TERMS.search(text):
        return RAIL
    if OWN_LIST.search(text):
        return "Свои билеты и сохранённые поездки можно открыть в разделе «Мои поездки» после входа. Я не передаю список поездок внешней модели."
    social = conversational_answer(question)
    if social:
        return social
    # Short follow-ups may borrow a recognized topic, not arbitrary history.
    context = contextualize_question(question, history)
    if asks_about_recommendation(question) or DOMAIN.search(text) or context != question.strip() and DOMAIN.search(safe_text(context)):
        return None
    if history and len(text.split()) <= 12 and re.search(r"(?:чем они|другие|вариант|у него|у моей|отлич|второй|стоимость|дешевле|дороже|на четыре)",text):
        if any(DOMAIN.search(safe_text(turn.get("content",""))) for turn in history[-12:] if turn.get("role")=="user"):
            return None
    if product_context and re.fullmatch(r"(?:а )?(?:сколько|дешевле|дороже|подробнее|почему)[?!. ]*", text):
        return None
    return SCOPE

def local_packet(answer):
    return {"answer":answer, "mode":"LOCAL", "citations":[], "tool_calls":[], "tool_statuses":[],
            "calculation":None, "source_status":"LOCAL"}
