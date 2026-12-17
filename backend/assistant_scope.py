"""Public assistant interface. Routing and outbound context are application policy, not a prompt."""
import re
import unicodedata
from datetime import date

from backend.assistant_answers import payout_followup
from backend.mvp_knowledge import asks_about_recommendation, asks_for_trip_specific_context, conversational_answer, contextualize_question, normalize_query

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
RAIL_TERMS = re.compile(r"\b(?:ж\s*[/.-]?\s*д|железнодорож\w*|ржд|поезд(?:а|е|ом|ов|у|ами|ам|ах|ы)?|электричк\w*)\b")
OWN_LIST = re.compile(r"(?:мои|моих|сохраненные|все мои)\s+(?:поездк\w*|билет\w*|рейс\w*)|(?:какие|сколько)\s+у\s+меня\s+(?:поездк\w*|билет\w*|рейс\w*)")
PRIVATE_DETAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[a-z]{2,}\b|\b(?:\d[ -]?){10,19}\b", re.I)

AIR_TICKET = re.compile(r"\bавиа[- ]?билет\w*\b|\bбилет\w*\s+(?:на|для)\s+(?:самолет|авиарейс|рейс|перелет)\w*\b")
TICKET_ACTION = re.compile(r"\b(?:куп\w*|покуп\w*|иск\w*|ищ\w*|поиск\w*|найт\w*|подоб\w*|забронирова\w*|оформ\w*)\b")
POLICY_ACTION = re.compile(r"\b(?:куп\w*|покуп\w*|оформ\w*)\s+(?:(?:учебн\w*|страхов\w*)\s+)?(?:полис|страховк)\w*")
NON_TRAVEL_TICKET = re.compile(r"\bбилет\w*\s+(?:в|на)\s+(?:кино|театр|кинозал|концерт|матч|фестиваль|музе|выставк)\w*")


def safe_text(value):
    return normalize_query(unicodedata.normalize("NFKC", value).casefold())

def public_brief(question):
    text = safe_text(question)
    tags = [label for pattern, label in CONCEPTS if re.search(pattern, text)]
    # Do not collapse a recognized flight-ticket purchase into a generic
    # insurance checkout task before the provider sees the request.
    if AIR_TICKET.search(text) and TICKET_ACTION.search(text):
        tags = [tag for tag in tags if tag != "оформление билета или полиса"]
        tags.insert(0, "поиск и покупка авиабилета")
        if POLICY_ACTION.search(text):
            tags.insert(1, "оформление учебного страхового полиса")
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

CHAT = re.compile(r"\b(?:чат\w*|диалог\w*|переписк\w*|разговор\w*.{0,25}помощник\w*)\b")
NEW_CHAT = re.compile(r"\b(?:нов\w*\s+(?:чат|диалог|разговор)\w*|(?:созда|откр|нача)\w*.{0,15}нов\w*|новый вместо)\b")
NAV = re.compile(r"\b(?:где|куда|как|какой кноп|можно|в какой раздел|подскаж)")

def navigation_reply(text, history=None):
    prev = next((safe_text(t["content"]) for t in reversed(history or []) if t.get("role") == "user"), "")
    chat = CHAT.search(text)
    prior_chat = CHAT.search(prev) and not RESTRICTED.search(prev) and NAV.search(prev)
    if NAV.search(text) and NEW_CHAT.search(text) and (chat or prior_chat):
        return "Откройте ИИ-помощник и нажмите кнопку «Новый чат» (+) вверху. Предыдущий диалог останется в списке «Переключить чат» в этом браузере."
    if chat and re.search(r"истори|стар\w*|предыдущ\w*|прошл\w*|переключ|сохраненн", text) and re.search(r"где|посмотр|найти|откры|переключ|верну", text):
        return "Откройте ИИ-помощник и выберите нужный диалог в списке «Переключить чат» вверху. История хранится в этом браузере; на другом устройстве её не будет."
    air_ticket_action = bool(AIR_TICKET.search(text) and TICKET_ACTION.search(text) and not POLICY_ACTION.search(text))
    starts_here = re.search(r"\b(?:с чего начать|первый шаг|как начать|что сначала)\b",text)
    if not NAV.search(text) and not (air_ticket_action and starts_here):
        return None
    if re.search(r"город\w*|вылет\w*.{0,15}прилет|откуда.{0,15}куда|направлен|пункт\w*.{0,30}(?:отправлен|назначен)", text) and re.search(r"местами|наоборот|перестав|обмен|помен|сменить", text):
        return "На главной в поиске «Авиа» нажмите кнопку со стрелками «Поменять города местами» рядом с полями маршрута."
    if re.search(r"пассажир|путешественник|сколько человек", text) and re.search(r"выбр|числ|указ|количеств|измен|добав|дво|поле|наж|постав|установ", text):
        return "На главной в форме «Авиа» нажмите «Пассажиры», измените количество кнопками «−» и «+» и подтвердите выбор."
    if re.search(r"поездк|билет", text) and re.search(r"сохрани|сохраненн|мои|моих|купленн", text) and re.search(r"где|раздел|посмотр|откр|найти", text):
        return "Войдите в аккаунт и откройте в меню «Мои поездки». Нажмите на нужную сохранённую поездку."
    if re.search(r"аккаунт|профил|личн\w* кабинет|зарегистрир", text) and re.search(r"завест|создат|откры|войти|наж|регистра|зарегистрир|где", text) and not re.search(r"регистраци\w* на (?:рейс|самолет)|зарегистрирова\w* на (?:рейс|самолет)", text):
        if re.search(r"завест|создат|регистра|зарегистрир", text):
            return "Нажмите значок «Профиль» в верхнем меню, выберите «Регистрация» и заполните форму. Пароль вводите только в форме сайта, не в чат."
        return "Нажмите значок «Профиль» в верхнем меню и выберите «Вход». Для нового аккаунта рядом есть «Регистрация»."
    if re.search(r"дат\w*|календар", text) and re.search(r"вылет|рейс|поиск|билет|поездк", text) and re.search(r"выбр|помен|указ|ввод|найти|наж", text) and not re.search(r"расчис|перенес|подтверж", text):
        return "На главной в форме «Авиа» нажмите на поле даты. В окне «Даты поездки» выберите дату вылета и подтвердите."
    search_help = re.search(r"авиабилет|билет|рейс|перелет", text) and re.search(r"поиск|ищ|искать|найти|начать|шаг", text)
    if (air_ticket_action or search_help) and not re.search(r"\b(?:из|от)\s+[а-я-]+\s+(?:в|до)\s+|сегодня|завтра|ближайш|расписан|статус|подтверж", text):
        return "На главной выберите «Авиа», укажите города вылета и прилёта, дату и число пассажиров, затем нажмите «Найти билеты»."
    return None


def travel_guide(text):
    """Practical intents are not product lookups. Keep specific claims/forecasts on their normal routes."""
    chats = re.search(r"\b(?:чат|диалог)\w*", text)
    own = re.search(r"\b(?:мо[ийеяю]|моих|сво[ийюе]|своих|предыдущ\w*|сохраненн\w*|прошл\w*)\b", text)
    if chats and own and re.search(r"где|посмотр|откры|найти|переключ|истори|верну", text):
        return ("Откройте ИИ-помощник и выберите нужный диалог в списке «Переключить чат» вверху. "
                "История хранится в этом браузере; на другом устройстве её не будет.")
    if "аэропорт" in text and re.search(r"добра|доех|доез|проех|проезд|трансфер|транспорт|аэроэкспресс|автобус", text):
        return ("Между аэропортом и городом обычно ходят автобусы, также можно взять такси; в некоторых аэропортах есть поезд. "
                "Проверьте раздел «Транспорт» на сайте своего аэропорта: там указаны остановки и часы работы. "
                "Уточните аэропорт и куда в городе вам нужно: без этого нельзя назвать конкретный маршрут.")
    general_calc = (re.search(r"калькулятор|учебн\w* расч[её]т", text)
                    and re.search(r"как (?:он |это )?(?:работ|польз|устро)|что (?:делает|учитывает)|как пользоваться", text))
    if general_calc and not re.search(r"\d|альф|евро.?инс", text):
        return ("Калькулятор берёт условия выбранной учебной карточки и длительность задержки в минутах. "
                "Укажите данные рейса и какие подтверждения есть. Сумму и статус считает программа, а не GigaChat. "
                "Цена полиса и возможная выплата — разные вещи; расчёт не отправляет заявление и не подтверждает выплату.")
    flight = re.search(r"рейс|вылет|самолет|аэропорт|авиакомпан|перевозчик",text)
    disruption = re.search(r"задерж|отлож|перен[ео]с",text)
    personal = re.search(r"\b(?:мой|моего|моей|моем|мо[её]|этот|этом|выбран\w*|сегодня|завтра|сейчас|показан\w*|карточк\w*|виджет\w*|[a-z]{2}[- ]?\d{2,4})\b", text)
    weather = re.search(r"погод|прогноз|метеосвод|видимост|туман|ветр|метел|снег",text)
    # A request for the official source is different from asking us to look up a
    # named flight or interpret a private displayed-weather snapshot.
    if (flight and re.search(r"где|как (?:мне |нам )?(?:узнать|проверить|посмотреть)",text)
            and re.search(r"статус|фактич|на самом деле|что происходит|вылетел ли|состоялся ли",text)
            and not re.search(r"выплат|полис|расчет",text)):
        return ("Фактический статус проверьте на онлайн-табло аэропорта или в приложении авиакомпании. "
                "Для поиска используйте номер рейса; не путайте подтверждённый статус с плановым расписанием или прогнозом.")
    if (not personal and weather and re.search(r"значит|означа|подтвержда|доказыва|счита\w*|призна\w*",text)
            and re.search(r"задерж|отмен",text) and not re.search(r"страх|полис|выплат|справк",text)):
        return ("Нет. Прогноз показывает возможный погодный риск, а не подтверждает задержку или отмену. "
                "Фактический статус конкретного рейса проверьте на табло аэропорта или у авиакомпании.")
    document_list = re.search(r"документ|посадочн|маршрутн|чек",text) and re.search(r"сохран|собра|остав|взять|не потер",text)
    event_proof = re.search(r"\bчем\b.{0,26}подтверд|каки\w*.{0,16}(?:доказательств|подтверждени)",text)
    if flight and disruption and (document_list or event_proof):
        return ("Сохраните билет или маршрутную квитанцию и посадочный талон. Запросите у авиакомпании "
                "справку или другое официальное подтверждение задержки с номером рейса и временем. "
                "Оповещение о задержке полезно сохранить, но оно не гарантирует выплату по полису.")
    weather_explain = (not personal and not asks_for_trip_specific_context(text)
                       and re.search(r"почему|как .{0,55}влия|чем .{0,35}опас|из-за чего",text)
                       and not re.search(r"выплат|страх|расчет",text))
    if weather_explain and re.search(r"боков\w*\s+вет[е]?р|вет[е]?р.{0,15}поперек",text):
        return ("Сильный боковой ветер затрудняет удержание самолёта на линии полосы при взлёте и посадке. "
                "Если условия выходят за допустимые для самолёта и полосы, экипаж может подождать улучшения погоды "
                "или использовать другую полосу, если она доступна. Это возможная причина задержки, не подтверждение статуса рейса.")
    if weather_explain and re.search(r"видимост|туман",text):
        return ("При низкой видимости пилотам сложнее видеть полосу. Аэропорт может увеличить интервалы между рейсами "
                "или ограничить посадку. Это погодный риск, а не подтверждение задержки или право на выплату. "
                "Статус конкретного рейса смотрите у перевозчика.")
    if re.search(r"расписан", text) and re.search(r"места|остал|наличие билет", text):
        return "Расписание показывает запланированные рейсы, но не наличие мест. Проверяйте свободные места и цену у перевозчика или в сервисе продажи билетов."
    if (re.search(r"рейс|вылет|перевозчик|авиакомпан", text)
            and re.search(r"(?:подтверждени|справк|отметк).{0,40}(?:задерж|перенос)|(?:задерж|перенос).{0,40}(?:подтверждени|справк|отметк)", text)
            and re.search(r"\b(?:где|как|у кого)\b", text) and re.search(r"взять|получить|запросить|попросить|найти", text)):
        return "Запросите подтверждение задержки у авиакомпании: на стойке перевозчика в аэропорту или через её официальный канал поддержки. Сохраните билет и посадочный талон."
    if (flight and disruption and re.search(r"что (?:мне |нам )?(?:делать|сделать)|как (?:мне |нам )?(?:поступить|действовать)|мои действия", text)
            and not re.search(r"альф|евро.?инс|\d|выплат|рассчит|багаж|отмен|причин", text)):
        return ("Проверьте новое время вылета на табло или у авиакомпании и уточните, где ждать посадку. "
                "Для обращения по страховке запросите подтверждение задержки у перевозчика и сохраните билет, посадочный талон и чеки. "
                "Потом откройте свою карточку полиса: порог задержки и условия выплаты у продуктов разные.")
    return None


def local_reply(question, history=None, product_context=False):
    return classified_local_reply(question, history, product_context)[0]


def classified_local_reply(question, history=None, product_context=False):
    """A supported public answer may be drafted by the model; hard scope never is."""

    text = safe_text(question)
    if re.fullmatch(r"(?:как |где )?(?:сменить|поменять|восстановить|сбросить) (?:свой )?пароль[?!. ]*", text):
        return "В демо нет восстановления или смены пароля. Для нового учебного аккаунта откройте «Профиль» и выберите «Регистрация». Не отправляйте пароль в чат.", None
    # The only exception is a static UI instruction about switching/creating a chat.
    # It never reads conversation content or bypasses any other private marker.
    restricted = list(RESTRICTED.finditer(text))
    if PRIVATE_DETAIL.search(text) or any(not m.group().startswith("переписк") for m in restricted):
        return PRIVATE, None
    if TECH.search(text) or (NON_TRAVEL_TICKET.search(text) and not AIR_TICKET.search(text)):
        return SCOPE, None
    nav = navigation_reply(text, history)
    if restricted and not (nav and CHAT.search(text) and NEW_CHAT.search(text)):
        return PRIVATE, None
    if nav:
        return nav, "navigation"
    guide = travel_guide(text)
    if guide:
        return guide, "guidance"
    if RAIL_TERMS.search(text):
        return RAIL, "guidance"
    if OWN_LIST.search(text):
        return "Свои билеты и сохранённые поездки можно открыть в разделе «Мои поездки» после входа. Я не передаю список поездок внешней модели.", None
    social = conversational_answer(question)
    if social:
        return social, None
    if payout_followup(question, history)[0]:
        return None, None
    # Short follow-ups may borrow a recognized topic, not arbitrary history.
    context = contextualize_question(question, history)
    if asks_for_trip_specific_context(question, history) or asks_about_recommendation(question) or DOMAIN.search(text) or context != question.strip() and DOMAIN.search(safe_text(context)):
        return None, None
    if history and len(text.split()) <= 12 and re.search(r"(?:чем они|другие|вариант|у него|у моей|отлич|второй|стоимость|дешевле|дороже|на четыре)",text):
        if any(DOMAIN.search(safe_text(turn.get("content",""))) for turn in history[-12:] if turn.get("role")=="user"):
            return None, None
    if product_context and re.fullmatch(r"(?:а )?(?:сколько|дешевле|дороже|подробнее|почему)[?!. ]*", text):
        return None, None
    return SCOPE, None

def local_packet(answer):
    return {"answer":answer, "mode":"LOCAL", "mode_reason":"local_rule", "citations":[], "tool_calls":[], "tool_statuses":[],
            "calculation":None, "source_status":"LOCAL"}
