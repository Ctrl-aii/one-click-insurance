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
            general_limit = re.search(r"максимум|лимит|за каждый полный час|ставк\w*", sentence)
            if personal and not general_limit:
                return True
    return False
