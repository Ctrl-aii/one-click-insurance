"""Closed, read-only answers and recent conversation anchors for the public assistant."""
import re

from backend.mvp_knowledge import normalize_query
from backend.product_rules import PRODUCTS, asks_product_price, mentioned_product_ids


PAYOUT = re.compile(r"выплат|компенсац|начисл|посчитай|рассчитай|сколько (?:по|дадут|получу|выйдет|получится|составит|будет)|условия .*(?:выполн|соблюд)")
DELAY = re.compile(r"задерж|опоздан")
SAME_CONDITIONS = re.compile(r"(?:тех же|тем[и]? же|таких же|те же) услови|(?:остальн\w*|проч\w*) услови\w* (?:все )?те же")
ALL_MET = re.compile(
    r"(?:все\s+)?(?:остальн\w*|друг\w*|проч\w*|все)\s+услов\w*\s+(?:выполнен\w*|соблюден\w*)"
    r"|(?:выполнен\w*|соблюден\w*|выполнении|соблюдении)\s+(?:все\w*\s+)?(?:остальн\w*\s+|проч\w*\s+)?услов\w*"
)
DURATION = r"(?:\d+(?:[,.]\d+)?\s*(?:час\w*|ч\.?|мин\w*)|(?:один|два|двух|три|трех|четыре|четырех|пять|пяти|шесть|шести|семь|семи|восемь|восьми|девять|девяти|десять|десяти|полтора)\s+час\w*)"
CHANGE_TO_DURATION = r"(?:увелич|уменьш|измен|сократ|уточн)\w*\s+(?:(?:ее|его|время|задержк\w*|длительност\w*|продолжительност\w*)\s+)?до\s+"
DURATION_TURN = re.compile(
    rf"^(?:(?:а|и)\s+)?(?:(?:если|за|при|на|тогда|теперь|только|всего|ровно|пусть)\s+)*"
    rf"(?:(?:задержк\w*|задержится|опоздани\w*)\s+(?:на\s+)?)?(?:{CHANGE_TO_DURATION})?"
    rf"(?P<duration>{DURATION}\b(?:\s*(?:и\s+)?\d+\s*мин\w*\b)?)"
)
DURATION_DETAILS = re.compile(r"услови|порог|задерж|выплат|сумм|перевозчик|справк|территор|подтверж|чартер|альф|евро.?инс|документ")
LIMIT_USED = re.compile(r"(?:уже|ранее|раньше).{0,24}(?:выплатили|заплатили|получил\w*|использован\w*)")
PRICE_COMPARE = re.compile(r"дешевле|дороже|разниц\w*.{0,25}(?:цен|стоимост)|сравн\w*.{0,30}(?:цен|стоимост)")
PAIR = re.compile(r"\b(?:кажд\w*|двух|обоих|обеих|оба|обе)\b")
PICK_PRICE = re.compile(r"\bболее (дешев\w*|дорог\w*)\b")


def changed_evidence(text):
    return bool(re.search(r"справк|подтвержд|территор|чартер|\bнет\b|\bбез\b|не выполн|не соблюд|ранее уже",text))


def other_conditions_met(text):
    match = ALL_MET.search(text)
    return bool(match and not re.search(r"\bне\s*$", text[:match.start()]))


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
    match = DURATION_TURN.match(text.strip())
    if not match:
        return None
    remaining = text.strip()[match.end():].strip(" ,.;!?")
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


def grounded_policy_reply(question, history=None, selected=None):
    text = normalize_query(question).strip()
    names = mentioned_product_ids(text)
    if re.search(r"(?:погодн\w* оценк|прогноз|погодн\w* риск)", text) and re.search(r"статус\w*\s+рейс\w*", text) and re.search(r"отлич|разниц", text):
        return "Погодная оценка показывает возможные риски в аэропортах. Фактический статус сообщает аэропорт или перевозчик. Прогноз не означает, что рейс задержан или отменён."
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
