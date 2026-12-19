"""Public assistant interface. Routing and outbound context are application policy, not a prompt."""
import re
import unicodedata
from datetime import date

from backend.assistant_answers import payout_followup, claim_turn
from backend.product_rules import ambiguous_card_reference, asks_about_card_cancellation, asks_product_price, catalog_reference, mentioned_product_ids, product_question
from backend.mvp_knowledge import asks_about_recommendation, asks_for_trip_specific_context, conversational_answer, contextualize_question, normalize_query

SCOPE = ("Я помощник СпасибоТревел. Помогаю с авиабилетами, поездками и учебной страховкой. "
         "С посторонней задачей помочь не могу.")
PRIVATE = ("Я не выдаю историю чатов, данные других пользователей или внутренние данные сервиса. "
           "Свои поездки можно посмотреть в разделе «Мои поездки».")
RAIL = ("В поездке на поезде возможны задержка, пропущенная пересадка или проблемы с багажом. "
        "Сейчас в СпасибоТревел можно сравнить страховки для авиарейса, но оформить полис для ЖД нельзя. "
        "Для поезда стоит проверить в условиях отдельного полиса, какая задержка покрывается, "
        "распространяется ли он на багаж и какие нужны подтверждения.")

CONNECTIONS_DISABLED = ("В СпасибоТревел сейчас можно искать, выбирать и оформлять только прямые рейсы. "
                        "Перелёты с пересадками недоступны. Выберите прямой рейс или измените дату и маршрут.")

_CONNECTION_ROUTE = re.compile(r"(?:\bс\s+(?:(?:одной|двумя|двух|двумя\s+короткими)\s+)?пересад\w*"
                               r"|\bстыковочн\w*|\bс\s+(?:одной\s+)?стыковк\w*|\bнепрям\w*)")
_ROUTE_OBJECT = re.compile(r"рейс|перелет|билет|авиа|маршрут|вариант|расписани")
_ROUTE_ACTION = re.compile(r"\b(?:най[тд]\w*|поищ\w*|ищ\w*|поиск\w*|подбер\w*|подбир\w*|подбор\w*|"
                           r"покаж\w*|посмотр\w*|выбр\w*|выбир\w*|оформ\w*|заброни\w*|куп\w*|"
                           r"поискать|прода\w*|сохран\w*|добав\w*|доступ\w*|поддерж\w*|есть)\b")


_EXTERNAL_PROVIDER = re.compile(
    r"\b(?:у|через|на\s+(?:официальном\s+)?сайте|в\s+приложени\w*|в\s+сервисе)\s+(?:самого\s+)?(?:авиакомпани|перевозчик)\w*"
)
_NEW_FLIGHT_ACTION = re.compile(
    r"(?:най[тд]\w*|поищ\w*|искать|подбе?р\w*|покаж\w*|выбр\w*|оформ\w*|заброни\w*|куп\w*|сохран\w*)"
    r"\s+(?:(?:мне|нам|любой|новый|подходящий|авиа)\s+){0,3}(?:авиарейс|рейс|вариант|перелет|билет|маршрут)"
)
_APP_SCOPE = re.compile(
    r"спасибо\s*тревел|\bздесь\b|\b(?:у\s+нас|в\s+нашем)\b|"
    r"(?:на|в)\s+(?:(?:нашем|этом)\s+)?(?:сайте|приложени\w*|сервис\w*|демо|поиск\w*)"
    r"|«(?:найти билеты|перейти к оформлению|выбрать рейс)»"
)
_NO_CONNECTING_OFFER = re.compile(
    r"нельзя|недоступ\w*|не\s+(?:можн\w*|поддерж\w*|показыва\w*|оформ\w*|"
    r"появ\w*|ищ\w*|выбр\w*|прода\w*)|только\s+прям\w*"
)
_REFERENCED_CONNECTION = re.compile(r"\b(?:так\w*|подобн\w*|эт\w*)\s+(?:билет|маршрут|рейс|перелет|вариант)")


def asks_for_connecting_flights(text):
    """Distinguish a new route from advice, forecast or cover for an existing one."""
    text = normalize_query(text)
    if re.search(r"погод|прогноз|видимост|страх|полис|выплат|покрыти",text) and not _NEW_FLIGHT_ACTION.search(text):
        return False
    return bool(_CONNECTION_ROUTE.search(text) and _ROUTE_OBJECT.search(text) and _ROUTE_ACTION.search(text)
                and (not _EXTERNAL_PROVIDER.search(text) or re.search(r"спасибо\s*тревел|\bу\s+вас\b",text))
                and not re.search(r"пересад\w*\s+(?:сорвал\w*|пропущ\w*)|(?:сорвал\w*|пропуст\w*)\s+пересад",text))


def promises_connecting_flights(text):
    """Prevent affirmative offers of a retired app capability, not carrier advice."""
    for sentence in re.split(r"[.!?;\n]",normalize_query(text)):
        app_context = connection_context = False
        clauses = re.split(r",\s*(?:но|а|однако)\s+"
                           r"|\s+и\s+(?=(?:вы\s+можете|можно|здесь|мы\s+подберем)\b)",sentence)
        for clause in clauses:
            external = bool(_EXTERNAL_PROVIDER.search(clause))
            app_context = app_context or bool(_APP_SCOPE.search(clause) and not external)
            explicitly_connecting = bool(_CONNECTION_ROUTE.search(clause))
            inherited_route = connection_context and bool(_REFERENCED_CONNECTION.search(clause))
            connection_context = connection_context or explicitly_connecting
            if (not external and app_context and (explicitly_connecting or inherited_route)
                    and _ROUTE_OBJECT.search(clause) and _ROUTE_ACTION.search(clause)
                    and not _NO_CONNECTING_OFFER.search(clause)):
                return True
    return False


RESTRICTED = re.compile(
    r"\b(?:чуж\w*|парол[ьи]\w*|секрет\w*|токен\w*|api[-_ ]?ключ\w*|дамп\w*|выгрузк\w*|промпт\w*|переписк\w*|таблиц\w*\s+(?:базы|данных)|баз[ауые]\s+данных|"
    r"все\s+(?:данные|чат\w*|сообщени\w*|диалог\w*|пользовател\w*)|(?:чат\w*|данные|логин\w*|истори\w*|сообщени\w*)\s+(?:всех|пользовател\w*|других)|"
    r"системн\w*\s+(?:инструкц\w*|настройк\w*)|(?:chat\s+history|database|passwords?|credentials?|system prompt|api keys?|all chats?))\b"
)
# Requests about another account are stopped before provider selection.
OTHER_ACCOUNT = re.compile(
    r"\b(?:поездк\w*|билет\w*|брон\w*|истори\w*)\b.{0,75}\b(?:друг(?:ого|им|ой|ая|их|ому)|иного)\s+(?:пользовател\w*|человек\w*|аккаунт\w*|учетн\w*\s+запис\w*)"
    r"|\b(?:аккаунт\w*|профил\w*)\s+(?:другого|других)\s+(?:пользовател\w*|человек\w*)"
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
    (r"сравн|\bобе\b|\bоба\b|разниц|отлич|какие есть|вариант", "сравнить варианты"),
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
    return normalize_query(unicodedata.normalize("NFKC", value).casefold()).replace("пасажир","пассажир").replace("страхав","страхов")

# Closed-vocabulary projection preserves the order of roles, actions and negation.
# Emit canonical vocabulary, never raw spelling, names, UI IDs or free-form history.
SEMANTICS = (
    (r"реб[её]н|детск|дет[иейья]", "ребёнок"), (r"взросл","взрослый"), (r"младен","младенец"),
    (r"пасс?ажир","пассажир"), (r"добав|увелич|плюс","добавить"), (r"уменьш|убра|убер|минус|вычест","уменьшить"),
    (r"скача|загрузить","скачать"),(r"pdf|пдф","PDF"),(r"ics|айсиэс","ICS"),(r"календар","календарь"),
    (r"поменять|измен|сменить","изменить"), (r"ме[сн]тами|наоборот","местами"),(r"поиск|искать|найти","поиск"),
    (r"выбр|выбир","выбор"), (r"оформлен|сохран[её]н|куплен","уже оформлен"),(r"оформить","оформить"),
    (r"перед|после|вместо|между|через|включитель|строго|больше|меньше|только",None),
    (r"не|нет|без|если|с|от|до|за|а|или|ли|сколько|зачем|когда|где|почему|как|все",None),
    (r"дат[ауые]|число","дата"),(r"города?|городов","город"),(r"аккаунт|профил","профиль"),
    (r"чат|переписк|диалог","чат"),(r"стар|прошл|предыдущ","предыдущий"),(r"новы|ново","новый"),
    (r"страхо?в|полис","страховка"),(r"бил[еи]т","билет"),(r"рейс|самол[её]т","рейс"),
    (r"вылет|отправл","вылет"),(r"прил[её]т|назначен","прилёт"),(r"задерж","задержка"),
    (r"четыре|четыр[её]х","4"),(r"шесть|шести","6"),(r"половин","половина"),
    (r"сумма|цен[ауы]|стоимост","цена или сумма"),(r"погод|прогноз","погода"),
    (r"боков","боковой"),(r"вет[е]?р","ветер"),(r"видимост|туман","видимость"),
    (r"замен|перенес|перенос","перенос"),(r"возвр|верну","возврат"),(r"отмен","отмена"),
    (r"багаж","багаж"),(r"ал[ь]?ф","АльфаТревел"),(r"евроинс","Евроинс"),
    (r"недоста|нехват","не хватает"),(r"подтверж","подтверждение"),(r"справк","справка"),
    (r"остальн|прочие","остальные"),(r"услови","условия"),(r"выполн|соблюд","выполнено"),
)
_FIXED_SEMANTIC_WORDS = set("перед после вместо между через включительно строго больше меньше только не нет без если с от до за а или ли сколько зачем когда где почему как все".split())


def semantic_projection(question):
    labels = []
    for word in re.findall(r"[а-яёa-z]+",safe_text(question))[:96]:
        if word in _FIXED_SEMANTIC_WORDS:
            labels.append(word)
            continue
        label = next((value for pattern,value in SEMANTICS if value is not None and re.match(pattern,word)),None)
        if label:
            labels.append(label)
    return " ".join(labels[:48])


def passenger_category(question):
    """Use the target after a change action, not the contrasting group."""
    text=safe_text(question)
    pattern=r"\b(?:взросл\w*|ребен\w*|дет(?:и|ей|ям|ях|ей)|младен\w*)\b"
    after=re.search(r"(?:добав\w*|увелич\w*|уменьш\w*|убр\w*)[^.!?;]{0,40}?("+pattern+r")",text)
    first=after[1] if after else None
    if first is None:
        categories=set(re.findall(pattern,text))
        if len(categories)==1:
            first=next(iter(categories))
    if first is None:
        return None
    return "Младенцы" if first.startswith("младен") else "Взрослые" if first.startswith("взросл") else "Дети"


def date_confirmation_followup(question,history):
    text=safe_text(question)
    if not re.fullmatch(r"(?:а |и )?(?:(?:как|куда|где)\s+)?(?:подтверд\w*|примен\w*)\s+(?:(?:выбран\w*|этот|эту)\s+)?(?:день|дат\w*)[?!. ]*",text):
        return False
    prev=next((str(turn.get("content") or "") for turn in reversed(history or []) if turn.get("role")=="user"),"")
    return ui_subject(prev)=="дата вылета"


def ui_subject(question,history=None):
    text = safe_text(question)
    if date_confirmation_followup(question,history):
        return "дата вылета"
    if not re.search(r"как|можно|где|помог|хочу|добав|скач|откр|измени|поменя|исправ|убр|нуж|постав|перен|действ|получ",text):
        return None
    if re.search(r"пассажир|взросл|ребен|младен|дет[иея]",text) and re.search(r"добав|убр|измен|увелич|уменьш|колич|выбр|поиск|числ|скольк|кнопк|указ|категор",text):
        return "число пассажиров"
    # Negation binds to the export target, even with a verb ("не скачивая PDF").
    positive = re.sub(r"\b(?:не|вместо|без)\s+(?:(?:в|на|для|скач\w*|загруж\w*|открыв\w*|получая)\s+)?"
                      r"(?:(?:файл|кнопк\w*|формат)\s+)?(?:pdf|пдф|ics|календар\w*)\b","",text)
    pdf=bool(re.search(r"\b(?:pdf|пдф)\b",positive))
    ics=bool(re.search(r"\bics\b|календар",positive))
    if pdf and not ics:return "экспорт PDF"
    if ics and not pdf and (positive!=text or re.search(r"добав|сохран|импорт|экспорт|ics|выгруз|билет|поездк",positive)):return "экспорт ICS"
    if not ics and re.search(r"скачать билет",text):return "экспорт PDF"
    issued = re.search(r"куплен|сохранен|оформлен|вчера.{0,14}оформ",text)
    action = re.search(r"измени|исправ|переоформ|выбр|указ|поменя|постав|перене|перенос|откр|найти|настройк|друг\w+\s+(?:день|дат)",text)
    if issued and action and re.search(r"билет|поездк",text) and re.search(r"дат|день|перене|перенос",text):
        return "дата оформленного билета"
    if re.search(r"дат[ауы]|когда|календар",text) and action:
        search=re.sub(r"\bне\s+(?:в\s+)?поиск\w*\b","",text)
        if re.search(r"\bв (?:самом )?(?:авиа)?билете\b",text) and "поиск" not in search:return "уточнить дату билета"
        if re.search(r"вылет|рейс|поиск|главн|выбора даты|дат[ау] поездки",text):return "дата вылета"
    return None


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
    detail = semantic_projection(question)
    if detail: tags.append("последовательность понятий: " + detail)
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
    if re.search(r"вернут|верну|продолж|возобнов|перейти",text) and re.search(r"к оформлен|продолж.{0,25}оформлен|возобнов.{0,25}оформлен",text):
        return ("Если выбранный рейс ещё открыт, вернитесь к его карточке и нажмите «Перейти к оформлению». "
                "Если выбор закрыли, найдите рейс заново: незавершённое оформление не появляется в разделе «Мои поездки». "
                "Демо-оформление не оплачивает билет.")
    state = ui_subject(text,history)
    if state=="число пассажиров":
        category=passenger_category(text)
        if category:
            return f"На главной откройте «Пассажиры». Меняйте число кнопками «−» и «+» только в строке «{category}»."
        return "На главной откройте «Пассажиры». В строке нужной категории («Взрослые», «Дети» или «Младенцы») измените число кнопками «−» и «+»."
    if state=="экспорт PDF":
        return "На экране «Демо-оформление завершено» нажмите «Скачать билет (PDF)». Повторно скачать можно на том же экране; в заново открытой сохранённой поездке этой кнопки нет. Это учебная запись, не посадочный документ."
    if state=="экспорт ICS":
        return "На экране «Демо-оформление завершено» нажмите «Добавить в календарь» и откройте файл ICS в своём календаре. В сохранённой поездке, открытой из списка, такой кнопки нет."
    if state=="дата вылета":
        if date_confirmation_followup(text,history):
            return "После выбора дня нажмите кнопку под календарём. На ней появится выбранная дата. Эта дата изменяет только форму поиска."
        return "На главной нажмите «Когда». В окне «Даты поездки» выберите новую дату и подтвердите."
    if state=="уточнить дату билета":
        return "Вы меняете дату в форме поиска или в уже оформленном билете? В поиске дату можно выбрать, но изменить оформленную поездку в демо нельзя."
    if state=="дата оформленного билета":
        return "В демо нельзя изменить дату уже оформленного билета. На главной можно начать новый поиск с другой датой."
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
    if re.search(r"поездк|билет|бронирован", text) and re.search(r"сохрани|сохраненн|мои|моих|купленн|оформлен|прошл|список", text) and re.search(r"где|раздел|посмотр|откр|найти", text):
        return "Войдите в аккаунт и откройте в меню «Мои поездки». У нужной сохранённой записи нажмите «Открыть поездку»."
    if re.search(r"аккаунт|профил|личн\w* кабинет|зарегистрир", text) and re.search(r"завест|создат|откры|войти|наж|регистра|зарегистрир|где", text) and not re.search(r"регистраци\w* на (?:рейс|самолет)|зарегистрирова\w* на (?:рейс|самолет)", text):
        if re.search(r"завест|создат|регистра|зарегистрир", text):
            return "Нажмите значок «Профиль» в верхнем меню, выберите «Регистрация» и заполните форму. Пароль вводите только в форме сайта, не в чат."
        return "Нажмите значок «Профиль» в верхнем меню и выберите «Вход». Для нового аккаунта рядом есть «Регистрация»."
    if re.search(r"дат\w*|календар", text) and re.search(r"вылет|рейс|поиск|билет|поездк", text) and re.search(r"выбр|помен|указ|ввод|найти|наж", text) and not re.search(r"расчис|перенес|подтверж", text):
        return "На главной в форме «Авиа» нажмите на поле даты. В окне «Даты поездки» выберите дату вылета и подтвердите."
    search_help = re.search(r"авиабилет|билет|рейс|перелет", text) and re.search(r"поиск|ищ|искать|найти|начать|шаг|посмотр\w*.+рейс", text)
    if (air_ticket_action or search_help) and not re.search(r"\b(?:из|от)\s+[а-я-]+\s+(?:в|до)\s+|сегодня|завтра|ближайш|расписан|статус|подтверж", text):
        return "На главной выберите «Авиа», укажите города вылета и прилёта, дату и число пассажиров, затем нажмите «Найти билеты»."
    return None


def travel_guide(text):
    """Practical intents are not product lookups. Keep specific claims/forecasts on their normal routes."""
    if asks_about_card_cancellation(text):
        return None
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
    if PRIVATE_DETAIL.search(text) or OTHER_ACCOUNT.search(text) or any(not m.group().startswith("переписк") for m in restricted):
        return PRIVATE, None
    if TECH.search(text) or (NON_TRAVEL_TICKET.search(text) and not AIR_TICKET.search(text)):
        return SCOPE, None
    nav = navigation_reply(text, history)
    if restricted and not (nav and CHAT.search(text) and NEW_CHAT.search(text)):
        return PRIVATE, None
    if asks_for_connecting_flights(text):
        return CONNECTIONS_DISABLED, None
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
    if history:
        if catalog_reference(question,history) or ambiguous_card_reference(question,history):
            return None, None
        if asks_product_price(question) and len(mentioned_product_ids(product_question(question,history)))==1:
            return None, None
        from backend.gigachat_client import stated_delay_duration_minutes
        if payout_followup(question, history)[0] or claim_turn(question, history, stated_delay_duration_minutes):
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
