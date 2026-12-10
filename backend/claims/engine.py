"""Расчёт решения по обращению о задержке рейса.

Правила и числа лежат в terms/demo_models.json, сюда они не зашиты.
Модель ИИ в расчёте не участвует: решение и сумма считаются здесь,
а текст объяснения потом может только пересказать результат.

    from claims import evaluate_claim
    result = evaluate_claim("demo-v1", {"delay_minutes": 360, "carrier_confirmation": True})
"""

import json
from decimal import Decimal
from pathlib import Path

TERMS_PATH = Path(__file__).resolve().parent.parent.parent / "frontend" / "terms" / "demo_models.json"

APPROVE = "APPROVE_CONDITIONAL"
DENY = "DENY"
NEED_INFO = "NEED_INFO"
MANUAL_REVIEW = "MANUAL_REVIEW"

# В таблице решение «отказ» всегда записано с суммой 0 RUB.
DENY_CURRENCY = "RUB"

_CACHE = {}


def load_models(path=TERMS_PATH):
    key = str(path)
    if key not in _CACHE:
        with open(path, encoding="utf-8") as handle:
            _CACHE[key] = json.load(handle)["models"]
    return _CACHE[key]


def _number(value):
    """Decimal без потери точности, int там, где число целое."""
    return Decimal(str(value))


def _plain(value):
    """Decimal -> int или float для JSON."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _result(model_id, model, decision, reason, basis, steps, amount=None, currency=None, missing=None):
    return {
        "policy_id": model_id,
        "model_version": model["version"],
        "decision": decision,
        "amount": amount,
        "currency": currency,
        "reason": reason,
        "basis": [item for item in basis if item],
        "missing": missing or [],
        "steps": steps,
        "limitation": model["limitation"],
    }


def _deny(model_id, model, reason, basis, steps):
    return _result(model_id, model, DENY, reason, [basis], steps, amount=0, currency=DENY_CURRENCY)


def _check_exclusions(model_id, model, inputs):
    for rule in model["exclusions"]:
        if inputs.get(rule["field"]) is rule["equals"]:
            return _deny(model_id, model, rule["reason"], rule["basis"], [rule["text"]])
    return None


def _live_guard(model_id, model, inputs):
    """Коммерческие тарифы: автоматического решения нет, только ручная проверка."""
    reasons = []
    if inputs.get("version_confirmed") is not True:
        reasons.append("не подтверждена редакция правил")
    for field, text in (("territory_eligible", "территория"), ("period_eligible", "срок")):
        if inputs.get(field) is None:
            reasons.append(f"не подтверждено условие: {text}")
    if inputs.get("currency_conflict"):
        reasons.append("конфликт валюты договора")
    if inputs.get("receipts_present") is False:
        reasons.append("нет чеков")
    if inputs.get("home_airport"):
        reasons.append("событие в аэропорту постоянного места жительства")
    if inputs.get("event_started_before_expiry") or inputs.get("departure_after_expiry"):
        reasons.append("событие рядом с окончанием срока полиса")
    if inputs.get("alternative_offered_within_4h"):
        reasons.append("перевозчик предложил альтернативу")
    steps = ["Коммерческий тариф не допущен к автоматическому решению."] + [r.capitalize() + "." for r in reasons]
    return _result(model_id, model, MANUAL_REVIEW, "LIVE_GUARD", model["basis"].values(), steps)


def _missing_documents(model_id, model, inputs):
    missing = []
    delay = inputs.get("delay_minutes")
    if delay is None:
        missing.append("delay_minutes")
    if inputs.get("carrier_confirmation") is not True:
        missing.append("carrier_confirmation")
    if not missing:
        return None
    steps = []
    if "delay_minutes" in missing:
        steps.append("Не указаны первоначальное и фактическое время вылета.")
    if "carrier_confirmation" in missing:
        steps.append("Нет подтверждения задержки от перевозчика.")
    return _result(model_id, model, NEED_INFO, "MISSING_DOCUMENTS", [model["basis"]["documents"]], steps, missing=missing)


def _hourly(model_id, model, delay):
    threshold = model["threshold_minutes"]
    if delay <= threshold:
        steps = [f"Задержка {delay} мин не превышает порог {threshold} мин."]
        return _deny(model_id, model, "DELAY_BELOW_THRESHOLD", model["basis"]["threshold"], steps)

    hours = delay // 60
    paid_hours = min(model["max_paid_hours"], hours - model["free_hours"])
    raw = _number(model["rate"]) * paid_hours
    amount = min(raw, _number(model["cap"]))
    steps = [
        f"Задержка {delay} мин больше порога {threshold} мин.",
        f"Полных часов {hours}, оплачиваемых min({model['max_paid_hours']}; {hours} − {model['free_hours']}) = {paid_hours}.",
        f"{paid_hours} × {model['rate']} = {_plain(raw)} {model['currency']}.",
    ]
    if raw > amount:
        steps.append(f"Сумма ограничена лимитом {model['cap']} {model['currency']}.")
    return _result(model_id, model, APPROVE, "DELAY_ABOVE_THRESHOLD", [model["basis"]["amount"]],
                   steps, amount=_plain(amount), currency=model["currency"])


def _fixed(model_id, model, delay):
    if delay <= model["deny_up_to_minutes"]:
        steps = [f"Задержка {delay} мин не превышает {model['deny_up_to_minutes']} мин."]
        return _deny(model_id, model, "DELAY_BELOW_THRESHOLD", model["basis"]["threshold"], steps)
    if delay <= model["manual_review_up_to_minutes"]:
        steps = [f"Задержка {delay} мин попадает в диапазон {model['deny_up_to_minutes'] + 1}–{model['manual_review_up_to_minutes']} мин, который в таблице не утверждён."]
        return _result(model_id, model, MANUAL_REVIEW, "BORDERLINE_DELAY", [model["basis"]["threshold"]], steps)
    steps = [f"Задержка {delay} мин не меньше {model['manual_review_up_to_minutes'] + 1} мин.",
             f"Фиксированная компенсация {model['amount']} {model['currency']} (расчётный эквивалент, без конвертации)."]
    return _result(model_id, model, APPROVE, "DELAY_ABOVE_THRESHOLD", [model["basis"]["amount"]],
                   steps, amount=_plain(_number(model["amount"])), currency=model["currency"])


def _expense_based(model_id, model, delay, inputs):
    threshold = model["threshold_minutes"]
    if delay <= threshold:
        steps = [f"Задержка {delay} мин не превышает порог {threshold} мин."]
        return _deny(model_id, model, "DELAY_BELOW_THRESHOLD", model["basis"]["threshold"], steps)

    hours = delay // 60
    expenses = inputs.get("expenses_by_hour") or {}
    partial = inputs.get("partial_hour_expenses") is True or any(int(h) > hours for h in expenses)
    if partial:
        steps = ["Есть расходы за неполный час. Как считать такой час, в таблице не определено."]
        return _result(model_id, model, MANUAL_REVIEW, "PARTIAL_HOUR", [model["basis"]["threshold"]], steps)

    if inputs.get("receipts_present") is not True or not expenses:
        missing = ["receipts_present"] if inputs.get("receipts_present") is not True else ["expenses_by_hour"]
        steps = ["Нужны оригиналы оплаченных счетов и суммы расходов по часам."]
        return _result(model_id, model, NEED_INFO, "MISSING_EXPENSES", [model["basis"]["documents"]], steps, missing=missing)

    hourly_cap = _number(model["hourly_cap"])
    total = Decimal(0)
    steps = [f"Задержка {delay} мин больше порога {threshold} мин, оплачиваются часы с {model['first_paid_hour']}-го."]
    for hour in range(model["first_paid_hour"], hours + 1):
        spent = _number(expenses.get(str(hour), 0))
        counted = min(spent, hourly_cap)
        total += counted
        steps.append(f"Час {hour}: расходы {_plain(spent)}, принято min({_plain(spent)}; {_plain(hourly_cap)}) = {_plain(counted)}.")
    amount = min(total, _number(model["cap"]))
    steps.append(f"Итого {_plain(total)} {model['currency']}.")
    if total > amount:
        steps.append(f"Сумма ограничена лимитом {model['cap']} {model['currency']}.")
    return _result(model_id, model, APPROVE, "DELAY_ABOVE_THRESHOLD", [model["basis"]["amount"]],
                   steps, amount=_plain(amount), currency=model["currency"])


def evaluate_claim(policy_id, inputs, models=None):
    """Возвращает решение по обращению. inputs: поля из eval/payout_cases.json."""
    models = models or load_models()
    if policy_id not in models:
        raise KeyError(f"Неизвестная модель полиса: {policy_id}")
    model = models[policy_id]

    excluded = _check_exclusions(policy_id, model, inputs)
    if excluded:
        return excluded
    if model["mode"] == "LIVE_GUARD":
        return _live_guard(policy_id, model, inputs)

    missing = _missing_documents(policy_id, model, inputs)
    if missing:
        return missing

    delay = int(inputs["delay_minutes"])
    if model["kind"] == "HOURLY":
        return _hourly(policy_id, model, delay)
    if model["kind"] == "FIXED":
        return _fixed(policy_id, model, delay)
    if model["kind"] == "EXPENSE_BASED":
        return _expense_based(policy_id, model, delay, inputs)
    raise ValueError(f"Неизвестный тип выплаты: {model['kind']}")
