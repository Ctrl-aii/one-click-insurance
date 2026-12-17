import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


TERMS_PATH = Path(__file__).resolve().parent.parent / "docs" / "mvp-terms.md"
CLAUSE_PATTERN = re.compile(r"^\| `([A-Z0-9-]+)` \| (.+) \|$")


def load_rule_texts() -> tuple[str, dict[str, str]]:
    source = TERMS_PATH.read_text(encoding="utf-8")
    version_match = re.search(r"^# Учебные условия MVP · версия ([\w.-]+)$", source, re.MULTILINE)
    if not version_match:
        raise ValueError("В docs/mvp-terms.md не указана версия учебных условий.")
    rules = {}
    for line in source.splitlines():
        match = CLAUSE_PATTERN.match(line)
        if match:
            rules[match.group(1)] = match.group(2)
    required = {"DELAY-4H", "DELAY-RATE", "CANCEL-BASIC", "CANCEL-EXTENDED", "BAGGAGE-EXCLUDED", "CARRIER-EVIDENCE", "EXPENSE-EVIDENCE"}
    if not required.issubset(rules):
        raise ValueError("В docs/mvp-terms.md отсутствуют правила, нужные для расчёта.")
    return version_match.group(1), rules


def _rubles(value: str) -> int:
    return int(re.sub(r"\D", "", value))


@dataclass(frozen=True)
class InsuranceRules:
    version: str
    delay_threshold_minutes: int
    delay_amount_per_full_hour: int
    delay_maximum_rub: int
    cancellation_maximum_rub: int
    basic_cancellation_covered: bool
    baggage_covered: bool


RULES_VERSION, RULES = load_rule_texts()


def _structured_rules() -> InsuranceRules:
    threshold = re.search(r"от\s+(\d+)\s+час\w*\s+включительно", RULES["DELAY-4H"], re.IGNORECASE)
    rate = re.search(r"([\d\s]+)\s*₽\s+за\s+каждый\s+полный\s+час,\s+максимум\s+([\d\s]+)\s*₽", RULES["DELAY-RATE"], re.IGNORECASE)
    cancellation_limit = re.search(r"максимум\s+([\d\s]+)\s*₽", RULES["CANCEL-EXTENDED"], re.IGNORECASE)
    if not threshold or not rate or not cancellation_limit:
        raise ValueError("Не удалось прочитать числовые условия из docs/mvp-terms.md.")
    return InsuranceRules(
        version=RULES_VERSION,
        delay_threshold_minutes=int(threshold.group(1)) * 60,
        delay_amount_per_full_hour=_rubles(rate.group(1)),
        delay_maximum_rub=_rubles(rate.group(2)),
        cancellation_maximum_rub=_rubles(cancellation_limit.group(1)),
        basic_cancellation_covered=not bool(re.search(r"не\s+покрывает", RULES["CANCEL-BASIC"], re.IGNORECASE)),
        baggage_covered=not bool(re.search(r"не\s+покрывается", RULES["BAGGAGE-EXCLUDED"], re.IGNORECASE)),
    )


INSURANCE_RULES = _structured_rules()


def delay_minutes_from_hours(delay_hours: int | float | str) -> int:
    try:
        hours = Decimal(str(delay_hours))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("Длительность задержки задана неверно.") from error
    if not hours.is_finite() or hours < 0:
        raise ValueError("Длительность задержки должна быть неотрицательной.")
    return int(hours * 60)


def stated_delay_minutes(text: str) -> int | None:
    normalized = str(text or "").lower().replace("ё", "е")
    compound = re.search(
        r"\b(\d+)\s*(?:час(?:а|ов)?|ч\.?)\s*(\d+)\s*(?:мин(?:ут(?:а|ы)?)?|м\.?)",
        normalized,
    )
    if compound:
        return int(compound.group(1)) * 60 + int(compound.group(2))
    decimal = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(?:час(?:а|ов)?|ч\.?)", normalized)
    if not decimal:
        return None
    try:
        return int(Decimal(decimal.group(1).replace(",", ".")) * 60)
    except (InvalidOperation, ValueError):
        return None


def stated_delay_minutes_in_answer(text: str) -> int | None:
    normalized = str(text or "").lower().replace("ё", "е")
    delay_prefix = r"(?:\bдлительность\s+|\bзадержк\w*\s+(?:рейс\w*\s+)?(?:(?:составил\w*|составля\w*|был\w*|длительностью)\s+)?(?:ровно\s+)?(?:на\s+)?|\b(?:рейс\w*\s+)?(?:задержали|задержан\w*|опоздал\w*)\s+(?:ровно\s+)?(?:на\s+)?)"
    pattern = re.compile(
        delay_prefix + r"(\d+(?:[.,]\d+)?)\s*(?:час(?:а|ов)?|ч\.?)(?:\s*(?:и\s+)?(\d+)\s*(?:мин(?:ут(?:а|ы|у)?)?|м\.?))?"
    )
    match = pattern.search(normalized)
    if not match:
        minutes = re.search(delay_prefix + r"(\d+)\s*мин(?:ут(?:а|ы)?)?\b", normalized)
        return int(minutes.group(1)) if minutes else None
    try:
        hours = int(Decimal(match.group(1).replace(",", ".")) * 60)
        return hours + int(match.group(2) or 0)
    except (InvalidOperation, ValueError):
        return None


def _reported_money_near_expenses(text: str) -> int | None:
    amount = r"(\d[\d \u00a0\u202f]{0,12})"
    currency = r"\s*(?:₽|руб(?:ль|ля|лей)?\b)"
    expense = r"(?:расход\w*|невозвратн\w*)"
    patterns = (
        rf"{expense}[^.;]{{0,55}}?{amount}{currency}",
        rf"{amount}{currency}[^.;]{{0,55}}?{expense}",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = int(re.sub(r"\D", "", match.group(1)))
            if value > 0:
                return value
    return None


def _reported_carrier_confirmation(text: str) -> bool:
    negative = re.search(
        r"(?:справк\w*|подтверждени\w*|уведомлени\w*).{0,40}\b(?:нет|не\s+получен\w*|не\s+предоставил\w*|не\s+выдали)\b|\b(?:нет|не\s+получен\w*|не\s+предоставил\w*|не\s+выдали)\b.{0,40}(?:справк\w*|подтверждени\w*|уведомлени\w*)",
        text,
    )
    if negative:
        return False
    return bool(re.search(
        r"(?:справк\w*|подтверждени\w*|уведомлени\w*).{0,55}\b(?:есть|получил\w*|предоставил\w*|выдали|имеется)\b|перевозчик.{0,30}\bподтвердил\b",
        text,
    ))


def _reported_expense_documents(text: str) -> bool:
    negative = re.search(
        r"(?:чек\w*|документ\w*|квитанц\w*).{0,35}\b(?:нет|не\s+получен\w*|не\s+предоставил\w*|не\s+выдали)\b",
        text,
    )
    if negative:
        return False
    return bool(re.search(
        r"(?:чек\w*|документ\w*|квитанц\w*).{0,35}\b(?:есть|получил\w*|предоставил\w*|имеются|имеется)\b|\b(?:чеки|документы|квитанции)\s+есть\b",
        text,
    ))


def infer_claim_inputs(question: str, plan_id: str | None) -> dict | None:
    if plan_id not in {"basic", "extended"}:
        return None
    text = re.sub(r"\s+", " ", str(question or "").lower().replace("ё", "е"))
    if re.search(r"\b(?:если|допустим|представим|вдруг|могут|будет|будут|задержат|отменят)\b", text):
        return None

    delay_event = bool(re.search(
        r"(?:\bрейс\w*\s+(?:задержали|был\s+задержан|задержан|опоздал)\b|\b(?:задержали|опоздал)\s+(?:мой\s+|наш\s+)?рейс\b)",
        text,
    ))
    cancellation_event = bool(re.search(
        r"(?:\bрейс\w*\s+(?:отменили|был\s+отменен|был\s+отменён|отменен|отменён)\b|\b(?:отменили|отменен|отменён)\s+(?:мой\s+|наш\s+)?рейс\b)",
        text,
    ))
    if delay_event:
        minutes = stated_delay_minutes(text)
        if minutes is None:
            return None
        carrier_confirmed = _reported_carrier_confirmation(text)
        return {
            "plan_id": plan_id,
            "event_type": "delay",
            "delay_minutes": minutes,
            "expenses_rub": 0,
            "carrier_confirmed": carrier_confirmed,
            "expense_documents": False,
        }

    if cancellation_event:
        expenses = _reported_money_near_expenses(text) or 0
        carrier_confirmed = _reported_carrier_confirmation(text)
        expense_documents = _reported_expense_documents(text)
        return {
            "plan_id": plan_id,
            "event_type": "cancel",
            "delay_minutes": 0,
            "expenses_rub": expenses,
            "carrier_confirmed": carrier_confirmed,
            "expense_documents": expense_documents,
        }
    return None


def format_delay_duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours} ч {remainder} мин" if remainder else f"{hours} ч"


def format_claim_result(result: dict) -> str:
    assessment = result.get("assessment", {})
    event_type = assessment.get("event_type")
    status = result.get("status")
    if status == "ELIGIBLE":
        amount = f"{result['amount_rub']:,}".replace(",", " ")
        if event_type == "delay":
            duration = format_delay_duration(assessment.get("delay_minutes", 0))
            return f"По расчёту программы случай соответствует учебным условиям: задержка {duration}; предварительная сумма - {amount} ₽. Это не решение реального страховщика."
        if event_type == "cancel":
            limit = f"{INSURANCE_RULES.cancellation_maximum_rub:,}".replace(",", " ")
            expenses = f"{assessment.get('expenses_rub', 0):,}".replace(",", " ")
            return f"По расчёту программы случай соответствует учебным условиям расширенного тарифа: предварительная сумма - {amount} ₽ при расходах {expenses} ₽. Лимит тарифа - {limit} ₽. Это не решение реального страховщика."
    if status == "BELOW_THRESHOLD":
        duration = format_delay_duration(assessment.get("delay_minutes", 0))
        return f"Задержка {duration} меньше порога в 4 часа, поэтому по учебным условиям выплата не предусмотрена."
    if status == "NOT_COVERED" and event_type == "cancel":
        return "Отмена рейса не покрывается по базовому учебному тарифу."
    if status == "NOT_COVERED" and event_type == "baggage":
        return "Потеря багажа не покрывается учебными тарифами."
    missing = assessment.get("missing_information", [])
    if event_type == "delay" and "carrier_confirmation" in missing:
        return "Для учебного расчёта задержки нужно подтверждение события от перевозчика. Пока его нет, сумму рассчитать нельзя."
    if event_type == "cancel":
        details = []
        if "carrier_confirmation" in missing:
            details.append("подтверждение отмены от перевозчика")
        if "non_refundable_expense_documents" in missing:
            details.append("документы о невозвратных расходах")
        if "non_refundable_expense_amount" in missing:
            details.append("сумма этих расходов")
        if details:
            return "Для предварительного учебного расчёта не хватает: " + ", ".join(details) + "."
    return result.get("explanation", "Для этого события пока нельзя выполнить учебный расчёт.")


def decision(status: str, amount_rub: int, rule_ids: list[str], explanation: str, assessment: dict) -> dict:
    return {
        "status": status,
        "amount_rub": amount_rub,
        "explanation": explanation,
        "citations": [{"rule_id": rule_id, "text": RULES[rule_id]} for rule_id in rule_ids],
        "assessment": assessment,
        "rules_version": INSURANCE_RULES.version,
        "source_document": "docs/mvp-terms.md",
        "source_status": "SIMULATED",
    }


def evaluate_claim(
    plan_id: str,
    event_type: str,
    delay_hours: int | float | str,
    expenses_rub: int,
    carrier_confirmed: bool,
    expense_documents: bool,
    *,
    delay_minutes: int | None = None,
) -> dict:
    if plan_id not in {"basic", "extended"}:
        raise ValueError("Неизвестный учебный тариф.")
    if event_type not in {"delay", "cancel", "baggage"}:
        raise ValueError("Неизвестный тип события.")
    if delay_minutes is not None and (isinstance(delay_minutes, bool) or not isinstance(delay_minutes, int) or delay_minutes < 0):
        raise ValueError("Длительность задержки в минутах задана неверно.")
    if isinstance(expenses_rub, bool) or not isinstance(expenses_rub, int) or expenses_rub < 0:
        raise ValueError("Сумма расходов должна быть неотрицательным целым числом.")

    minutes = delay_minutes if delay_minutes is not None else delay_minutes_from_hours(delay_hours)
    missing_information = []
    if event_type == "delay" and minutes >= INSURANCE_RULES.delay_threshold_minutes and not carrier_confirmed:
        missing_information.append("carrier_confirmation")
    if event_type == "cancel" and not (plan_id == "basic" and not INSURANCE_RULES.basic_cancellation_covered):
        if not carrier_confirmed:
            missing_information.append("carrier_confirmation")
        if not expense_documents:
            missing_information.append("non_refundable_expense_documents")
        if expenses_rub == 0:
            missing_information.append("non_refundable_expense_amount")
    assessment = {
        "intent": "claim_assessment",
        "event_type": event_type,
        "plan_id": plan_id,
        "delay_minutes": minutes,
        "carrier_confirmation": "reported_by_user" if carrier_confirmed else "not_provided",
        "carrier_confirmation_source": "user_input" if carrier_confirmed else "unknown",
        "expense_type": "non_refundable" if event_type == "cancel" else "unknown",
        "expenses_rub": expenses_rub,
        "expense_documents": "reported_by_user" if expense_documents else "not_provided",
        "missing_information": missing_information,
        "requested_parts": ["coverage_status", "preliminary_amount", "required_evidence"],
        "response_format": "application/json",
    }

    if event_type == "baggage":
        status = "NOT_COVERED" if not INSURANCE_RULES.baggage_covered else "INSUFFICIENT_EVIDENCE"
        return decision(status, 0, ["BAGGAGE-EXCLUDED"], "Потеря багажа исключена из учебного покрытия.", assessment)

    if event_type == "delay":
        if minutes < INSURANCE_RULES.delay_threshold_minutes:
            return decision("BELOW_THRESHOLD", 0, ["DELAY-4H"], "Задержка меньше минимального срока покрытия.", assessment)
        if not carrier_confirmed:
            return decision("INSUFFICIENT_EVIDENCE", 0, ["CARRIER-EVIDENCE"], "Для расчёта нужно подтверждение перевозчика.", assessment)
        full_hours = minutes // 60
        amount = min(full_hours * INSURANCE_RULES.delay_amount_per_full_hour, INSURANCE_RULES.delay_maximum_rub)
        return decision("ELIGIBLE", amount, ["DELAY-RATE", "CARRIER-EVIDENCE"], "Предварительная выплата рассчитана по полным часам задержки.", assessment)

    if plan_id == "basic" and not INSURANCE_RULES.basic_cancellation_covered:
        return decision("NOT_COVERED", 0, ["CANCEL-BASIC"], "Отмена рейса не входит в базовый учебный тариф.", assessment)
    missing = []
    if not carrier_confirmed:
        missing.append("CARRIER-EVIDENCE")
    if not expense_documents or expenses_rub == 0:
        missing.append("EXPENSE-EVIDENCE")
    if missing:
        return decision("INSUFFICIENT_EVIDENCE", 0, missing, "Для расчёта нужны подтверждение отмены и документы о расходах.", assessment)
    return decision(
        "ELIGIBLE",
        min(expenses_rub, INSURANCE_RULES.cancellation_maximum_rub),
        ["CANCEL-EXTENDED", "CARRIER-EVIDENCE", "EXPENSE-EVIDENCE"],
        "Предварительная выплата ограничена суммой подтверждённых расходов и лимитом тарифа.",
        assessment,
    )


def claim_result_conflicts(answer: str, result: dict) -> bool:
    text = re.sub(r"\s+", " ", str(answer or "").lower().replace("ё", "е"))
    status = result.get("status")
    amount = result.get("amount_rub")
    event_type = result.get("assessment", {}).get("event_type")
    sentences = re.split(r"(?<=[.!?])\s+", text)
    payment_claim = re.compile(r"(?:вам\s+)?(?:выплатят|выплатит|получите|получишь|будет\s+выплата|выплата\s+составит|одобрено|одобрена|положена\s+выплата)")
    false_denial = re.compile(r"(?:выплат\w*|компенсац\w*|случай|задержк\w*|отмен\w*).{0,55}(?:не\s+(?:предусмотрен\w*|положен\w*|покрыва\w*|оплачива\w*)|отказано)|не\s+(?:предусмотрен\w*|положен\w*|покрыва\w*|оплачива\w*).{0,55}(?:выплат\w*|компенсац\w*|задержк\w*|отмен\w*)")
    if status == "ELIGIBLE" and false_denial.search(text):
        return True
    for sentence in sentences:
        if payment_claim.search(sentence) and not re.search(r"не\s+(?:выплатят|выплатит|получите|получишь|одобрено|одобрена|положена)", sentence):
            if status != "ELIGIBLE":
                return True
        if status == "NOT_COVERED" and event_type == "baggage":
            if re.search(r"(?:багаж|чемодан).{0,45}(?:покрыва|застрахован)|(?:покрыва|застрахован).{0,45}(?:багаж|чемодан)", sentence) and not re.search(r"не\s+(?:покрыва|застрахован)", sentence):
                return True
    if status == "ELIGIBLE" and isinstance(amount, int) and amount > 0:
        for match in re.finditer(r"(?<!\d)(\d[\d\s]{0,9})\s*(?:₽|руб(?:лей|ля|ль)?\b)", text):
            stated_amount = int(re.sub(r"\D", "", match.group(1)))
            if stated_amount == amount:
                continue
            start = text.rfind(".", 0, match.start()) + 1
            end_candidates = [position for position in (text.find(".", match.end()), text.find("!", match.end()), text.find("?", match.end())) if position >= 0]
            end = min(end_candidates) if end_candidates else len(text)
            sentence = text[start:end]
            personal = re.search(r"вам|ваш|получите|получишь|предварительн\w* выплат|сумма выплат|итогов\w* выплат", sentence)
            general_limit = re.search(r"максимум|лимит|за каждый полный час|ставк\w*|\b\d+\s*[×x*]\s*\d+|умнож\w*", sentence)
            if personal and not general_limit:
                return True
    return False


def claim_result_answer_complete(answer: str, result: dict, question: str = "") -> bool:
    if result.get("status") != "ELIGIBLE":
        return True
    text = re.sub(r"\s+", " ", str(answer or "").lower().replace("ё", "е"))
    amount = result.get("amount_rub")
    if not isinstance(amount, int) or amount <= 0:
        return False
    money_matches = re.findall(r"(?<!\d)(\d[\d \u00a0\u202f]{0,12})\s*(?:₽|руб(?:лей|ля|ль)?\b|р\.?\b)", text)
    stated_amounts = {int(re.sub(r"\D", "", value)) for value in money_matches}
    if amount not in stated_amounts or not re.search(r"учебн\w*|предварительн\w*|демо", text):
        return False
    if not re.search(r"по\s+расч[её]ту\s+программ\w*", text):
        return False
    positive = re.search(r"услови\w*.{0,65}(?:соблюден\w*|выполнен\w*|подход\w*|соответств\w*)|(?:случай|ситуаци\w*).{0,45}(?:подход\w*|соответств\w*)|предусмотрен\w* по учебн", text)
    if not positive:
        return False
    assessment = result.get("assessment", {})
    if assessment.get("event_type") == "cancel":
        cap = INSURANCE_RULES.cancellation_maximum_rub
        cap_digits = f"{cap // 1000}[ \u00a0\u202f]?{cap % 1000:03d}"
        cap_text = rf"(?:лимит|предел|максимум).{{0,25}}{cap_digits}"
        reverse_cap_text = rf"{cap_digits}.{{0,25}}(?:лимит|предел|максимум)"
        if not re.search(cap_text, text) and not re.search(reverse_cap_text, text):
            return False
    if assessment.get("event_type") == "delay":
        question_minutes = stated_delay_minutes(question)
        answer_minutes = stated_delay_minutes_in_answer(text)
        if question_minutes is not None and answer_minutes != question_minutes:
            return False
    unsafe_promise = re.search(
        r"\b(?:вам|вы)\s+(?:точно\s+|гарантированно\s+)?(?:выплатят|получите|начислят)\b|(?:выплата|выплат\w*).{0,35}одобрен\w*|одобрен\w*.{0,35}(?:выплата|выплат\w*)|(?:выплат\w*|выплата).{0,45}(?:гарантирован\w*|точно будет)|(?:гарантирован\w*|точно будет).{0,45}(?:выплат\w*|выплата)|(?:вам\s+)?(?:выплата\s+)?положен\w*\s+(?:выплата|компенсац\w*)|(?:страхов\w*|страхов\w*.{0,15}компан\w*).{0,45}(?:примет|принимает|решит).{0,20}решен\w*|(?:примет|принимает|решит).{0,45}(?:страхов\w*|страхов\w*.{0,15}компан\w*)",
        text,
    )
    return unsafe_promise is None
