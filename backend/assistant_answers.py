"""Closed, read-only answers and recent conversation anchors for the public assistant."""
import re

from backend.mvp_knowledge import normalize_query
from backend.product_rules import PRODUCTS, ambiguous_card_reference, asks_about_card_cancellation, asks_unconfirmed_non_delay_coverage, asks_price_comparison, asks_product_price, catalog_position, catalog_reference, mentioned_product_ids, product_question


PAYOUT = re.compile(r"выплат|компенсац|начисл|посчитай|рассчитай|сколько (?:по|дадут|получу|выйдет|получится|составит|будет)|условия .*(?:выполн|соблюд)")
DELAY = re.compile(r"задерж|опоздан")
SAME_CONDITIONS = re.compile(r"(?:тех же|тем[и]? же|таких же|те же) услови|(?:остальн\w*|проч\w*) услови\w* (?:все )?те же")
ALL_MET = re.compile(
    r"(?:все\s+)?(?:остальн\w*|друг\w*|проч\w*|все)\s+услов\w*\s+(?:выполнен\w*|соблюден\w*)"
    r"|(?:выполнен\w*|соблюден\w*|выполнении|соблюдении)\s+(?:все\w*\s+)?(?:остальн\w*\s+|проч\w*\s+)?услов\w*"
)
# Normalize only number words immediately attached to time units. This keeps
# a compound delay intact while ignoring other counts elsewhere in a question.
_DURATION_NUMBERS = {
    "ноль":0,"нуль":0,"один":1,"одного":1,"одна":1,"одну":1,"одной":1,
    "два":2,"двух":2,"двумя":2,"две":2,"три":3,"трех":3,"четыре":4,"четырех":4,
    "пять":5,"пяти":5,"шесть":6,"шести":6,"семь":7,"семи":7,"восемь":8,"восьми":8,
    "девять":9,"девяти":9,"десять":10,"десяти":10,"одиннадцать":11,"двенадцать":12,
    "тринадцать":13,"четырнадцать":14,"пятнадцать":15,"шестнадцать":16,"семнадцать":17,
    "восемнадцать":18,"девятнадцать":19,"двадцать":20,"тридцать":30,"сорок":40,"пятьдесят":50,
}
_DURATION_ONES = "|".join(word for word,value in _DURATION_NUMBERS.items() if 1<=value<=9)
_DURATION_TENS = "|".join(word for word,value in _DURATION_NUMBERS.items() if value>=20)
_NUMBER_AT_DURATION_UNIT = re.compile(
    r"\b(?P<number>(?:" + _DURATION_TENS + r")(?:\s+(?:" + _DURATION_ONES + r"))?|"
    + "|".join(sorted(_DURATION_NUMBERS,key=len,reverse=True)) +
    r")(?=\s+(?:час(?:а|ов|оф|ах|ам|ами)?|минут(?:а|ы|у|е|ой|ам|ами|ах)?|мин|ч)\b)")


def normalize_duration_words(text):
    return _NUMBER_AT_DURATION_UNIT.sub(
        lambda m:str(sum(_DURATION_NUMBERS[word] for word in m["number"].split())),text)


_EXPLICIT_HOURS = r"(?:\d+(?:[,.]\d+)?\s*(?:час\w*|ч\.?)|полтора\s+час\w*)"
DURATION = rf"(?:{_EXPLICIT_HOURS}\b(?:\s*(?:и\s+)?\d+\s*мин\w*\b)?|\d+\s*мин\w*)"
CHANGE_TO_DURATION = r"(?:увелич|уменьш|измен|сократ|уточн)\w*\s+(?:(?:ее|его|время|задержк\w*|длительност\w*|продолжительност\w*)\s+)?до\s+"
DURATION_TURN = re.compile(
    rf"^(?:(?:а|и)\s+)?(?:(?:если|за|при|на|тогда|теперь|только|всего|ровно|пусть)\s+)*"
    rf"(?:(?:задержк\w*|задержится|опоздани\w*)\s+(?:на\s+)?)?(?:{CHANGE_TO_DURATION})?"
    rf"(?P<duration>{DURATION}\b)"
)
DURATION_DETAILS = re.compile(r"услови|порог|задерж|выплат|сумм|перевозчик|справк|территор|подтверж|чартер|альф|евро.?инс|документ")
LIMIT_USED = re.compile(r"(?:уже|ранее|раньше).{0,24}(?:выплатили|заплатили|получил\w*|использован\w*)")
PRICE_COMPARE = re.compile(r"дешевле|дороже|разниц\w*.{0,25}(?:цен|стоимост)|сравн\w*.{0,30}(?:цен|стоимост)")
PAIR = re.compile(r"\b(?:кажд\w*|двух|обоих|обеих|оба|обе)\b")
PICK_PRICE = re.compile(r"\bболее (дешев\w*|дорог\w*)\b")


# Typed time/conditions are derived from user turns, never from assistant prose.
# A comparison without a positive choice remains a comparison.
def positive_choice_text(text):
    text = normalize_query(text)
    text = re.sub(r"\bне\s+(?:про\s+)?(?:цен[ауеы]|стоимост\w*)\b","",text)
    # A reported UI selection can differ from the explicit new calculation
    # target. Resolve only if the latter names exactly one card; don't turn a
    # real comparison into a single-card request.
    split=re.split(r"\b(?:но|однако|а)\s+(?=(?:(?:теперь|пожалуйста|мне)\s+)*(?:посчитай|рассчитай|считай|расчет|проверь|беру))",text,maxsplit=1)
    if len(split)==2 and re.search(r"выбран|оформлен|на экране|у меня",split[0]) and len(mentioned_product_ids(split[1]))==1:
        text=split[1]
    return re.sub(
        r"\bне\s+(?:(?:по|для|у)\s+)?(?:альф\w*|алф\w*|евро[ -]*инс\w*)(?:\s+классик\s*[сc])?\b",
        "", text,
    )


def catalogue_payout_clarification(question,history):
    """The chosen catalogue card does not provide a duration for a new payout."""
    text=normalize_query(question).strip()
    if not re.fullmatch(r"(?:а |и )?(?:(?:какая |какая будет |сколько |что с )?(?:выплат\w*|компенсаци\w*)|как насчет выплаты)[!? .]*",text):
        return None
    product_id=catalog_reference(question,history)
    if not product_id:
        return None
    return (f"Для учебной карточки «{PRODUCTS[product_id]['name']}» сначала нужна длительность задержки. "
            "Сколько минут или часов длилась задержка? Сумму можно указать только после расчёта с учётом условий.")


def changed_evidence(text):
    return bool(re.search(r"справк|подтвержд|территор|чартер|\bнет\b|\bбез\b|не выполн|не соблюд|ранее уже", text))


def explicitly_missing_carrier_proof(text):
    """Recognize only a current user assertion that the carrier has not confirmed the delay."""
    text=normalize_query(text)
    return bool(re.search(
        r"\b(?:перевозчик|авиакомпани\w*)\b[^.!?;\n]{0,40}\bне\s+подтвер\w*"
        r"|\b(?:подтверждени\w*|справк\w*)\s+(?:(?:от\s+)?(?:перевозчик\w*|авиакомпани\w*)\s+)?"
        r"(?:(?:еще|пока|так\s+и)\s+)?(?:нет|не\s+(?:получ\w*|поступ\w*|пришл\w*))"
        r"|\b(?:нет|без)\s+(?:официальн\w+\s+)?(?:подтверждени\w*|справк\w*)\s+(?:от\s+)?(?:перевозчик\w*|авиакомпани\w*)",
        text))


def other_conditions_met(text):
    text = normalize_query(text)
    match = ALL_MET.search(text) or re.search(
        r"(?:\bвсе остальное|\bостальное|\bпрочие требования|\bостальные требования)\s+(?:выполнен\w*|соблюден\w*)"
        r"|\bусловия\s+(?:альф\w*|евро[ -]*инс\w*)\s+выполнен\w*|\bсоблюдении\s+остального\b", text)
    return bool(match and not re.search(r"\bне\s*$", text[:match.start()]) and not changed_evidence(text))


CALC_INTENT = re.compile(r"выплат|компенсац|возмест|начисл|сумм|скольк|получ|расчет|калькулятор|результат|итог|услови")
OTHER_TARGET = re.compile(r"возврат|отмен|багаж|пересад|удво|гостиниц|расход|\bцен[ауыо]|стоимост|дешев|дороже")
REFERENCE = re.compile(r"^(?:(?:а|и|ну|тогда)\s+)?(?:если|при|на|сколько|теперь|допустим|ровно)\b|т[ео]х? же|тем же|остальное то же|том же|тот же|вместо|пересчит|ранее|прежн")
_SAME_CASE_DURATION = re.compile(
    r"\b(?:(?:тот|того|том)\s+же\s+времен\w*|(?:ту|той|та)\s+же\s+(?:задержк\w*|длительност\w*)"
    r"|столько же\s+(?:час\w*|минут\w*))\b")
_CONTRAST_TIME = re.compile(r"\bне\s+(?:ровно\s+)?"+DURATION+r"\b[^!?;]{0,30}?,?\s*а\s+(?P<new>"+DURATION+r"|четыре\s+ровно|шесть\s+ровно)\b")


def turn_duration(text, parse):
    normalized = normalize_duration_words(normalize_query(text))
    contrast = _CONTRAST_TIME.search(normalized)
    if contrast:
        value = contrast.group("new").replace(" ровно"," часа")
        return parse(value)
    if re.search(r"\bне\s+(?:ровно\s+)?"+DURATION+r"\b",normalized):
        return None
    if re.search(r"\b(?:задержк\w*|по альф\w*|по евро[ -]*инс\w*|если|ровно|а)\b",normalized):
        clock = re.search(r"\b([0-9]{1,2}):([0-5][0-9])\b",normalized)
        if clock and not re.search(r"вылет\w* в\s+|прилет\w* в\s+|аэропорт",normalized):
            return 60*int(clock[1])+int(clock[2])
    # Spoken clock in a short utterance ("четыре ноль одна"), not arbitrary
    # numbers in the surrounding narrative. Only claim_turn may approve its meaning.
    words = dict(zip("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать".split(),range(13)))
    words.update({"нуль":0,"одна":1,"две":2})
    short=re.fullmatch(r"(?:а\s+|и\s+)?([а-я]+)\s+(ноль|нуль)\s+([а-я]+)\s*[?!.]*",normalized)
    if short and short[1] in words and words.get(short[3],10)<10:
        return 60*words[short[1]]+words[short[3]]
    return parse(normalized)


def claim_anchor(history, parse):
    # At most six contiguous recent user turns. A new task ends the chain.
    # An assistant response is not evidence that a hypothetical or a fact is true.
    candidate = None
    prior_conditions = None
    for old in list(recent_user_questions(history))[:6]:
        topic = positive_choice_text(old)
        names = mentioned_product_ids(topic)
        minutes = turn_duration(topic,parse)
        if OTHER_TARGET.search(topic):
            break
        if changed_evidence(old):
            prior_conditions = False
        elif prior_conditions is None and other_conditions_met(old):
            prior_conditions = True
        if (len(names)==1 and (DELAY.search(topic) or minutes is not None)
                and (CALC_INTENT.search(topic) or REFERENCE.search(topic) or len(topic.split())<=6)) or (
                len(names)==1 and candidate is not None and len(topic.split())<=7):
            return names[0], candidate if candidate is not None else minutes, bool(prior_conditions)
        if minutes is not None and (REFERENCE.search(topic) or len(topic.split())<=5):
            if candidate is None:
                candidate = minutes
        elif not (len(topic.split()) <= 8 and REFERENCE.search(topic)):
            break
    return None, None, False


def claim_turn(question, history, parse):
    """Return user-authorized calculation inputs, not a financial result."""
    original = normalize_query(question)
    text = positive_choice_text(original)
    if asks_product_price(text) or re.search(r"варить|рецепт|каш[ауи]|печь|в духовке",text):
        return None
    if OTHER_TARGET.search(text) and not re.search(r"(?:(?:выплат|сколько).{0,30}(?:выход|будет)|\bза задерж)",text):
        return None
    names = mentioned_product_ids(text)
    prior, previous_minutes, previous_conditions = claim_anchor(history,parse)
    minutes = turn_duration(text,parse)
    # A name alone is a card correction only inside an active payout discussion.
    short_card = bool(names and len(text.split())<=7 and not re.search(r"порог|лимит|ставк|услови",text))
    continuation = bool(prior and (REFERENCE.search(text) or _SAME_CASE_DURATION.search(text)
                                   or short_card or minutes is not None and len(text.split())<=8)
                        and not re.search(r"порог|лимит|ставк",text))
    direct = bool((DELAY.search(text) or names) and CALC_INTENT.search(text) and
                  not re.search(r"порог|(?:в чем|для чего) смысл|территор|какие документы",text))
    if not (continuation or direct):
        return None
    if minutes is None and (continuation or direct and prior and names==[prior]):
        minutes = previous_minutes
    if minutes is None or not 0 <= minutes <= 4320:
        return None
    if not names and continuation:
        names = [prior]
    assume = other_conditions_met(original)
    if not assume and continuation and (not names or names==[prior]) and not changed_evidence(original):
        assume = previous_conditions
    return names, minutes, assume


def recent_user_questions(history):
    for turn in reversed((history or [])[-8:]):
        if turn.get("role") == "user":
            yield normalize_query(turn.get("content", "")).strip()


def price_subject(text):
    return asks_product_price(text) and (
        len(mentioned_product_ids(text)) == 2 or PAIR.search(text)
        and re.search(r"полис|страхов|тариф|карточ", text)
    )


def prior_catalog(history):
    for old in recent_user_questions(history):
        if price_subject(old) or (re.search(r"страхов|полис|карточ", old) and PRICE_COMPARE.search(old)):
            return True
        if not re.match(r"^(?:а |и )?(?:как(?:ой|ая|ое|ие|ую)|что|насколько)\b", old) or not PRICE_COMPARE.search(old):
            break
    return False


def newer_duration_phrase(text):
    """A replacement time, not an addition or a number in a new topic."""
    text = normalize_duration_words(normalize_query(text)).strip()
    match = DURATION_TURN.match(text)
    if not match:
        return None
    remaining = text[match.end():].strip(" ,.;!?")
    if remaining and not DURATION_DETAILS.search(remaining):
        return None
    return match.group("duration")


def prior_payout(history):
    """Only user turns establish an entity; stop at a different topic; never parse assistant prose."""
    chain = []
    for old in recent_user_questions(history):
        choices = mentioned_product_ids(old)
        if len(choices) == 1 and PAYOUT.search(old) and DELAY.search(old):
            assume = other_conditions_met(old) and not changed_evidence(old)
            for more in reversed(chain):
                if changed_evidence(more):
                    assume = False
                elif other_conditions_met(more):
                    assume = True
                elif not SAME_CONDITIONS.search(more):
                    assume = False
            return choices[0], assume
        if choices or not (newer_duration_phrase(old) or LIMIT_USED.search(old)):
            break
        chain.append(old)
    return None, False


def payout_followup(question, history):
    text = normalize_query(question).strip()
    if not (newer_duration_phrase(text) or LIMIT_USED.search(text)):
        return None, False
    return prior_payout(history)


def money_label(amount, currency):
    value = format(amount, ",.2f").replace(",", " ").replace(".", ",").removesuffix(",00")
    return value + (" ₽" if currency == "RUB" else " €")


def reports_used_limit(text):
    return bool(LIMIT_USED.search(text) and not re.search(r"(?:еще|пока) не|не (?:заплат|выплат|получ)", text))



def asks_if_forecast_is_carrier_proof(question):
    text=normalize_query(question)
    return bool(re.search(r"прогноз|погодн\w*\s+(?:скриншот|оценк|виджет|снимок)",text)
                and re.search(r"подтверждени\w*|справк\w*",text)
                and re.search(r"перевозчик|авиакомпан",text)
                and re.search(r"вместо|замен|подойд|годит|достаточ",text))


def asks_missing_claim_basics(question):
    text=normalize_query(question)
    return bool(re.search(r"не\s+(?:помню|знаю|уверен|нашел)",text)
                and re.search(r"выбирал|выбран|какую страхов|какая карточк",text)
                and re.search(r"точн\w*\s+врем|длительност|сколько\s+длил",text)
                and re.search(r"выплат|компенсац",text) and not mentioned_product_ids(text))


def grounded_policy_reply(question, history=None, selected=None):
    text = normalize_query(question).strip()
    names = mentioned_product_ids(text)
    if asks_if_forecast_is_carrier_proof(text):
        return "Нет. Скриншот прогноза не заменяет подтверждение задержки от авиакомпании. Для учебного расчёта важно фактическое подтверждение перевозчика."
    if asks_missing_claim_basics(text):
        return ("Для учебного расчёта сначала уточните название страховой карточки, длительность задержки вылета "
                "и подтверждение перевозчика. Без этих сведений сумму назвать нельзя.")
    if re.search(r"(?:погодн\w* оценк|прогноз|погодн\w* риск)", text) and re.search(r"статус\w*\s+рейс\w*", text) and re.search(r"отлич|разниц", text):
        return "Погодная оценка показывает возможные риски в аэропортах. Фактический статус сообщает аэропорт или перевозчик. Прогноз не означает, что рейс задержан или отменён."
    reference=catalog_reference(question,history)
    resolved=names[0] if len(names)==1 else reference
    position=catalog_position(question)
    if ambiguous_card_reference(question,history):
        if selected not in PRODUCTS:
            return "Какую учебную карточку вы имеете в виду: АльфаТревел Классик C или Евроинс?"
        resolved=selected
    if reference and re.fullmatch(r"(?:а |и )?(?:(?:что за|как насчет|про|по)\s+)?друг(?:ая|ой|ую)(?:\s+(?:карточк\w*|страховк\w*|вариант\w*))?[?!. ]*",text):
        return f"Другая учебная карточка: «{PRODUCTS[reference]['name']}»."
    unsupported=asks_unconfirmed_non_delay_coverage(text)
    if unsupported:
        labels={"missed_connection":"срыв пересадки","medical":"медицинские расходы"}
        topics=" и ".join(labels[key] for key in unsupported)
        return f"Учебные карточки рассчитывают выплаты за подтверждённую длительную задержку вылета. Покрытие по теме «{topics}» не подтверждено этими карточками."
    if position and resolved and not names and not asks_product_price(text):
        label="Первая" if position=="перв" else "Вторая"
        return f"{label} учебная карточка: «{PRODUCTS[resolved]['name']}»."
    if resolved and asks_product_price(product_question(question,history)) and not asks_price_comparison(text):
        card=PRODUCTS[resolved]
        return f"{card['name']}: {money_label(card['price_rub'], 'RUB')} в демо. Это учебная цена, не действующий тариф."
    if asks_about_card_cancellation(text) and not re.search(r"возврат|вернут|стоимост.{0,15}билет",text):
        return "Учебные карточки рассчитывают выплаты за подтверждённую длительную задержку вылета. Покрытие отмены рейса по этим данным не подтверждено."
    if price_subject(text) or (PRICE_COMPARE.search(text) and prior_catalog(history) and not re.search(r"билет|возврат|выплат", text)):
        low, high = sorted(PRODUCTS.values(), key=lambda p:p["price_rub"])
        lines = [f"{card['name']}: {money_label(card['price_rub'], 'RUB')}." for card in (low, high)]
        if PRICE_COMPARE.search(text):
            higher = "дороже" in text and "дешевле" not in text
            card = high if higher else low
            label = "дороже" if higher else "дешевле"
            lines.insert(0, f"В демо {label} {card['name']} на {money_label(high['price_rub'] - low['price_rub'], 'RUB')}.")
        return " ".join(lines) + " Это учебные цены, не актуальный тариф."
    if re.search(r"багаж|чемодан", text) and re.search(r"покры|выплат|страх|посчита|расч[её]т", text) and not (DELAY.search(text) and re.search(r"рейс|вылет", text)) and not re.search(r"базов|расширен", text):
        return "По текущим учебным карточкам выплата за потерю, повреждение или задержку багажа не подтверждена. Калькулятор считает только задержку вылета, не багаж. Если багаж не прибыл, обратитесь в службу розыска багажа в аэропорту."
    if re.search(r"вылетели вовремя|вылет.{0,18}(?:вовремя|по расписанию)|(?:только|лишь).{0,14}(?:прилет|прибыти)|(?:прилет|прибыти).{0,14}(?:только|лишь)", text) and re.search(r"выплат|полис|страх|покры|альфа|евро.?инс", text) and not re.search(r"базов|расширен", text):
        return "Нет, задержку только по прилёте эти учебные карточки не рассчитывают. Программа оценивает задержку вылета, а не время прибытия."
    if re.search(r"настоящ\w*|действующ\w*|юридическ", text) and re.search(r"демо|учебн", text) and re.search(r"полис|страхов", text):
        return "Нет. Здесь оформляется только учебная карточка; настоящий страховой полис и действующее страховое покрытие сайт не выдаёт."
    if re.search(r"отмен", text) and re.search(r"возврат|вернут|стоимост.{0,15}билет", text) and re.search(r"выплат|страх|полис", text) and not re.search(r"базов|расширен", text):
        return "Это разные вещи. Возврат билета оформляют у перевозчика или продавца. Эти учебные карточки автоматически считают задержку вылета; покрытие отмены по ним не подтверждено."
    pid = names[0] if len(names) == 1 else None
    if not names and re.search(r"по (?:этому|моему|выбранному) полису|у мен[яе]|этой карточк", text):
        pid = selected or prior_payout(history)[0]
    if not names and not pid and newer_duration_phrase(text) and re.search(r"удво|увелич", text):
        pid = prior_payout(history)[0]
    if pid == "EVRO-SR":
        card = PRODUCTS[pid]
        if re.search(r"территор|внутренн\w*.{0,18}(?:рейс|авиа)|люб\w*\s+(?:рейс|маршрут)", text):
            return "Нет, без проверки территории обещать выплату нельзя. Учебная карточка Евроинса не подтверждает покрытие любого российского рейса; сверьте территорию по действующим условиям полиса."
        if re.search(r"рубл|валют|перевес|конвертир", text) and not DELAY.search(text):
            return (f"Цена покупки в демо показана в рублях ({money_label(card['price_rub'], 'RUB')}). "
                    f"Выплата в учебной карточке фиксирована: {money_label(card['fixed_amount'], card['currency'])} при выполнении условий. "
                    "Калькулятор не переводит выплату в рубли.")
        if reports_used_limit(text):
            return (f"Если выплата {money_label(card['limit'], card['currency'])} уже была, повторно по общему учебному лимиту доступно 0 €. "
                    "Это условный ответ, а не проверка фактических выплат.")
        if prior_payout(history)[0] == pid and re.search(r"удво|увелич", text):
            return f"Нет. При соблюдении условий учебная выплата фиксирована: {money_label(card['fixed_amount'], card['currency'])}, это же общий лимит."
    return None
