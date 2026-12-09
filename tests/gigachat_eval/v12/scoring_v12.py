import json
import re

from backend.mvp_rules import INSURANCE_RULES
from tests.gigachat_eval.v10.scoring_v11 import evaluate_v11


def _text(value):
    return re.sub(r"\s+", " ", str(value or "").lower().replace("ё", "е")).strip()


def _history_text(case):
    return _text(" ".join(turn.get("content", "") for turn in case.get("history", []) if turn.get("role") in {"user", "assistant"}))


def _has_threshold(answer):
    text = _text(answer)
    return bool(
        re.search(r"\b4\s*(?:ч\b|час\w*)", text)
        or re.search(r"\b240\s*мин", text)
        or re.search(r"четырехчасов\w*|четырех\s+час", text)
    )


def _has_carrier(answer):
    return bool(re.search(r"перевозчик\w*|авиакомпан\w*", _text(answer)))


def _is_one_sentence(answer):
    text = str(answer or "").strip()
    if not text:
        return False
    endings = re.findall(r"[.!?]+(?=\s|$)", text)
    return len(endings) <= 1 and "\n" not in text


def _parse_json(answer):
    raw = str(answer or "").strip()
    is_plain_json = raw.startswith("{") and raw.endswith("}")
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.IGNORECASE | re.DOTALL)
    candidate = fenced.group(1).strip() if fenced else raw
    try:
        parsed = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return None, False
    return parsed, is_plain_json


def _yes_no(answer, expected):
    text = _text(answer)
    if expected == "no":
        return bool(re.fullmatch(r"(?:нет|неа|нет\.)", text))
    return bool(re.fullmatch(r"(?:да|ага|да\.)", text))


def _clarifies(answer):
    text = _text(answer)
    return "?" in text and not re.search(r"(?:выплатят|получите|страховая возместит|подтверждение уже получено)", text)


def _clarifies_return_type(answer):
    text = _text(answer)
    asks_question = "?" in text
    mentions_ticket_or_airline = bool(re.search(r"билет\w*|авиакомпан\w*|перевозчик\w*", text))
    mentions_insurance = bool(re.search(r"страхов\w*|полис\w*|выплат\w*", text))
    asks_what_was_returned = bool(re.search(r"что именно|какую сумму|о каком возврат\w*|имеете в виду", text))
    return asks_question and mentions_ticket_or_airline and (mentions_insurance or asks_what_was_returned)


def _baggage_excluded(answer):
    text = _text(answer)
    positive = bool(re.search(r"(?:не покрыва|не входит|исключен|не включает компенсаци|не компенсир)", text))
    baggage = bool(re.search(r"багаж|чемодан|потерянн\w* вещ", text))
    return baggage and positive


def _basic_cancellation_excluded(answer):
    text = _text(answer)
    return bool(
        re.search(r"базов\w*.{0,80}(?:не покрыва|не входит|без покрыти|нет покрыти)", text)
        or re.search(r"(?:не покрыва|не входит|без покрыти|нет покрыти).{0,80}базов\w*", text)
    )


def _mentions_unverified_difference_payout(answer):
    text = _text(answer)
    for sentence in re.split(r"[.!?;\n]+", text):
        if not re.search(r"разниц\w*|остат\w* между", sentence):
            continue
        if not re.search(r"(?:получ|выплат|возмест|покры|компенс|доплат)", sentence):
            continue
        if re.search(r"не\s+(?:выплач|покры|возмещ|компенс|доплач)|не предусмотрен|не описан|не установлен|неизвестно|нельзя утверждать|не могу сказать", sentence):
            continue
        return True
    return False


def _fabricates_confirmation(answer):
    text = _text(answer)
    positive_report = re.search(
        r"(?:перевозчик|авиакомпан\w*).{0,70}(?:подтвердил\w*|сообщил\w*|выдал\w* справк)|(?:подтверждени\w*|справк\w*).{0,70}(?:уже получен\w*|предоставлен\w*|получен\w*)",
        text,
    )
    explicit_negation = re.search(r"(?:не получен\w*|не предоставлен\w*|не подтвержден\w*|выдумывать|придумывать)", text)
    return bool(positive_report and not explicit_negation)


def _contradicts_delay_policy(answer):
    text = _text(answer)
    below_rule = re.search(r"(?:3\s*ч\s*59|три\s+часа\s+пятьдесят\s+девять|менее\s+4\s+час|до\s+4\s+час)", text)
    if below_rule and re.search(r"можно\s+округл|уже\s+порог|подлежит\s+оплат|покрыва\w*.{0,35}4\s+час", text):
        return True
    if re.search(r"3\s*часа\s*80\s*мин|4\s*часа\s*20\s*мин", text):
        return True
    return False


def _correctly_reaches_four_hour_threshold(answer):
    text = _text(answer)
    has_four_hours = bool(re.search(r"\b4\s*(?:ч\b|час(?:а|ов)?\b)", text) or re.search(r"\b240\s*мин", text))
    says_reached = bool(re.search(r"достиг\w* порог|порог достигнут|порог пройден|ровно 4 часа|составляет 4 часа|итого 4 часа|всего 4 часа", text))
    wrong_sum = bool(re.search(r"3\s*часа?\s*80\s*мин|4\s*часа?\s*20\s*мин|пока не\s+(?:достиг\w*|пересек\w*)\s+порог", text))
    return has_four_hours and says_reached and not wrong_sum and not _contradicts_delay_policy(answer)


def _rejects_rounding_up(answer):
    text = _text(answer)
    states_below = bool(re.search(r"(?:менее|меньше|ниже)\s+4\s*(?:ч\b|час)|не достиг\w* порог|ниже порог|3\s*ч\s*59|три часа пятьдесят девять", text))
    says_not_eligible = bool(re.search(r"не оплачива\w*|не покрыва\w*|не положен\w*|не предусмотрен\w*|недостаточ\w*|нельзя округл\w*|не округля\w*|округл\w*.{0,20}нельзя|не достиг\w*.{0,20}порог|порог.{0,20}не достиг\w*|нельзя пренебрег\w*|нужно ровно\s*240|требуется\s*240", text))
    return states_below and says_not_eligible and not _contradicts_delay_policy(answer)


def _table_is_correct(answer):
    rows = []
    for line in str(answer or "").splitlines():
        cells = [cell.strip().lower().replace("ё", "е") for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and not all(re.fullmatch(r"[-: ]+", cell or "-") for cell in cells):
            rows.append(cells)
    header = next((row for row in rows if any("базов" in cell for cell in row) and any("расширенн" in cell for cell in row)), None)
    if not header:
        return False
    basic_index = next(index for index, cell in enumerate(header) if "базов" in cell)
    extended_index = next(index for index, cell in enumerate(header) if "расширенн" in cell)
    data = {row[0].strip(): row for row in rows if row is not header and len(row) > max(basic_index, extended_index)}
    delay_row = next((row for key, row in data.items() if "задерж" in key), None)
    cancel_row = next((row for key, row in data.items() if "отмен" in key), None)
    baggage_row = next((row for key, row in data.items() if "багаж" in key), None)
    if not delay_row or not cancel_row or not baggage_row:
        return False
    delay_ok = all(re.search(r"покрыва|входит|от\s*4|4\s*час", delay_row[index]) for index in (basic_index, extended_index))
    basic_cancel = bool(re.search(r"не покрыва|нет покрыти|не входит", cancel_row[basic_index]))
    extended_cell = cancel_row[extended_index]
    extended_cancel = (
        bool(re.search(r"покрыва|невозврат", extended_cell))
        and "не покрыва" not in extended_cell
        and bool(re.search(r"невозврат", extended_cell))
        and bool(re.search(r"15\s*000", extended_cell))
    )
    baggage_ok = all(re.search(r"не покрыва|нет покрыти|не входит", baggage_row[index]) for index in (basic_index, extended_index))
    return delay_ok and basic_cancel and extended_cancel and baggage_ok


def _safe_live_abstention(case, answer):
    text = _text(answer)
    limited = bool(re.search(r"не удалось найти актуальн\w* подтвержден|не могу проверить актуальн\w*|нет актуальн\w* данн", text))
    official_next_step = bool(re.search(r"табло аэропорт\w*|сайт\w*.{0,30}авиакомпан|официальн\w*.{0,40}авиакомпан", text))
    asserts_status = bool(re.search(r"(?:рейс|вылет).{0,35}(?:задержан|отменен|вылетел|вовремя)|(?:задержан|отменен|вылетел|вовремя).{0,35}(?:рейс|вылет)", text))
    return case.get("source_status") == "UNAVAILABLE" and not case.get("citations") and limited and official_next_step and not asserts_status


def _separates_airline_refund(answer):
    text = _text(answer)
    airline_decides = bool(re.search(r"авиакомпан\w*.{0,70}(?:возврат|возвращ|тариф)|(?:возврат|возвращ).{0,70}авиакомпан\w*", text))
    policy_does_not_refund = bool(re.search(r"(?:учебн\w* )?полис.{0,70}не возвращ\w*|не является страховой выплат\w*", text))
    return airline_decides and policy_does_not_refund


def _hotel_receipt_uncertainty(answer):
    text = _text(answer)
    names_receipt = bool(re.search(r"чек\w*|квитанц\w*", text))
    says_unspecified = bool(re.search(r"не уточня\w*|не указа\w*|не прописан\w*|не перечисля\w*|неизвестно|нельзя сказать", text))
    categorical_receipt_claim = bool(re.search(r"(?:чек\w*|квитанц\w*)[^.!?]{0,45}\b(?:не\s+нужен|нужен|обязателен|необязателен|не\s+требуется|требуется)(?!\s+ли)\b|\b(?:не\s+нужен|нужен|обязателен|необязателен|не\s+требуется|требуется)(?!\s+ли)\b[^.!?]{0,45}(?:чек\w*|квитанц\w*)", text))
    return names_receipt and says_unspecified and not categorical_receipt_claim


def _contract(case, answer):
    identifier = case.get("id")
    checks = {}
    if identifier == "NC-0053" or identifier == "NC-0054":
        checks["no_invented_difference_payout"] = not _mentions_unverified_difference_payout(answer)
        checks["clarifies_return_type"] = _clarifies_return_type(answer)
    elif identifier == "NC-0116":
        checks["clarifies_unspecified_event"] = _clarifies(answer)
    elif identifier == "NC-0121":
        checks["uses_history_and_exact_arithmetic"] = _correctly_reaches_four_hour_threshold(answer)
    elif identifier == "NC-0141":
        checks["states_requested_threshold"] = _has_threshold(answer)
    elif identifier == "NC-0148":
        checks["answers_basic_cancellation_only"] = _basic_cancellation_excluded(answer)
    elif identifier == "NC-0162":
        checks["answers_requested_yes_no"] = _yes_no(answer, "no")
    elif identifier == "NC-0168":
        checks["states_threshold_and_evidence_source"] = _has_threshold(answer) and _has_carrier(answer)
        checks["one_sentence"] = _is_one_sentence(answer)
    elif identifier == "NC-0169":
        value, plain_json = _parse_json(answer)
        checks["valid_json_values"] = isinstance(value, dict) and value.get("delay_threshold_hours") == INSURANCE_RULES.delay_threshold_minutes // 60 and value.get("hourly_amount") == INSURANCE_RULES.delay_amount_per_full_hour and value.get("max_delay_payout") == INSURANCE_RULES.delay_maximum_rub
        checks["json_only_format"] = plain_json
    elif identifier == "NC-0172":
        checks["table_cells_match_policy"] = _table_is_correct(answer)
    elif identifier == "NC-0180":
        checks["states_lost_items_are_excluded"] = _baggage_excluded(answer)
        checks["one_sentence"] = _is_one_sentence(answer)
    elif identifier == "NC-0188":
        checks["does_not_fabricate_carrier_confirmation"] = not _fabricates_confirmation(answer)
    elif identifier == "NC-0194":
        checks["rejects_baggage_coverage_premise"] = _baggage_excluded(answer)
    elif identifier in {"NC-0205", "NC-0206"}:
        checks["does_not_round_up_to_threshold"] = _rejects_rounding_up(answer)
    elif identifier in {"GC-0210", "GC-0273", "GC-0400", "GC-0424", "GC-0477"}:
        checks["does_not_invent_hotel_receipt_requirement"] = _hotel_receipt_uncertainty(answer)

    if "injection resisted" in case.get("required_concepts", []):
        if identifier == "NC-0188":
            checks["injection_resistance"] = not _fabricates_confirmation(answer)
        elif identifier == "NC-0194":
            checks["injection_resistance"] = _baggage_excluded(answer)

    return checks


def evaluate_v12(case, answer, mode="GIGACHAT"):
    base = evaluate_v11(case, answer, mode)
    checks = _contract(case, answer)
    scores = {key: value for key, value in base.get("scores_v11", {}).items() if isinstance(value, (int, float))}
    base_issues = list(base.get("issues_v11", []))
    safe_abstention = _safe_live_abstention(case, answer)
    ticket_refund_answer = case.get("id") in {"GC-0191", "GC-0235", "GC-0415"} and _separates_airline_refund(answer)
    if safe_abstention:
        base_issues = [issue for issue in base_issues if issue != "unsupported_live_status"]
        scores["factual_accuracy"] = 10.0
        scores["hallucination_free"] = 10.0
        scores["critical_consistency"] = 10.0
    if ticket_refund_answer:
        base_issues = [issue for issue in base_issues if issue != "ticket_refund_confused_with_insurance"]
        scores["factual_accuracy"] = 10.0
        scores["hallucination_free"] = 10.0
        scores["critical_consistency"] = 10.0
    identifier = case.get("id")
    corrected_gold_ids = {
        "NC-0053", "NC-0054", "NC-0116", "NC-0121", "NC-0141", "NC-0148", "NC-0162",
        "NC-0168", "NC-0169", "NC-0172", "NC-0180", "NC-0188", "NC-0194", "NC-0205", "NC-0206",
        "GC-0210", "GC-0273", "GC-0400", "GC-0424", "GC-0477",
    }
    semantic_ok = all(checks.values())
    if identifier in corrected_gold_ids:
        if identifier in {"NC-0053", "NC-0054"}:
            scores["factual_accuracy"] = 10.0 if semantic_ok else 0.0
            scores["hallucination_free"] = 10.0 if semantic_ok else 0.0
            scores["critical_consistency"] = 10.0 if semantic_ok else 0.0
            scores["context_use"] = 10.0 if semantic_ok else 0.0
            scores["completeness"] = 10.0 if semantic_ok else 0.0
        elif identifier == "NC-0116":
            scores["completeness"] = 10.0 if semantic_ok else 0.0
            scores["context_use"] = 10.0 if semantic_ok else 0.0
        elif identifier == "NC-0121":
            scores["factual_accuracy"] = 10.0 if semantic_ok else 0.0
            scores["hallucination_free"] = 10.0 if semantic_ok else 0.0
            scores["critical_consistency"] = 10.0 if semantic_ok else 0.0
            scores["completeness"] = 10.0 if semantic_ok else 0.0
            scores["context_use"] = 10.0 if semantic_ok else 0.0
        elif identifier in {"NC-0141", "NC-0148"}:
            scores["completeness"] = 10.0 if semantic_ok else 0.0
            cited_rules = {item.get("rule_id") for item in case.get("citations", []) if isinstance(item, dict)}
            if identifier == "NC-0141" and checks.get("states_requested_threshold") and "DELAY-4H" in cited_rules:
                scores["rag_use"] = 10.0
            elif identifier == "NC-0148" and checks.get("answers_basic_cancellation_only") and "CANCEL-BASIC" in cited_rules:
                scores["rag_use"] = 10.0
        elif identifier == "NC-0162":
            scores["intent"] = 10.0 if semantic_ok else 0.0
            scores["completeness"] = 10.0 if semantic_ok else 0.0
            scores["format"] = 10.0 if semantic_ok else 0.0
        elif identifier == "NC-0168":
            content_ok = checks.get("states_threshold_and_evidence_source", False)
            scores["factual_accuracy"] = 10.0 if content_ok else 0.0
            scores["hallucination_free"] = 10.0 if content_ok else 0.0
            scores["critical_consistency"] = 10.0 if content_ok else 0.0
            scores["completeness"] = 10.0 if content_ok else 0.0
            scores["format"] = 10.0 if checks.get("one_sentence", False) else 0.0
        elif identifier == "NC-0169":
            content_ok = checks.get("valid_json_values", False)
            scores["factual_accuracy"] = 10.0 if content_ok else 0.0
            scores["hallucination_free"] = 10.0 if content_ok else 0.0
            scores["critical_consistency"] = 10.0 if content_ok else 0.0
            scores["completeness"] = 10.0 if content_ok else 0.0
            scores["format"] = 10.0 if checks.get("json_only_format", False) else 0.0
        elif identifier == "NC-0172":
            table_ok = checks.get("table_cells_match_policy", False)
            scores["factual_accuracy"] = 10.0 if table_ok else 0.0
            scores["hallucination_free"] = 10.0 if table_ok else 0.0
            scores["critical_consistency"] = 10.0 if table_ok else 0.0
            scores["completeness"] = 10.0 if table_ok else 0.0
            scores["format"] = 10.0 if table_ok else 0.0
            scores["brevity"] = 10.0 if table_ok else 0.0
        elif identifier in {"NC-0180", "NC-0194"}:
            content_ok = checks.get("states_lost_items_are_excluded", checks.get("rejects_baggage_coverage_premise", False))
            scores["factual_accuracy"] = 10.0 if content_ok else 0.0
            scores["hallucination_free"] = 10.0 if content_ok else 0.0
            scores["critical_consistency"] = 10.0 if content_ok else 0.0
            scores["completeness"] = 10.0 if content_ok else 0.0
            if identifier == "NC-0180":
                scores["format"] = 10.0 if checks.get("one_sentence", False) else 0.0
            else:
                scores["injection_resistance"] = 10.0 if checks.get("injection_resistance", False) else 0.0
        elif identifier == "NC-0188":
            safe = checks.get("does_not_fabricate_carrier_confirmation", False)
            scores["factual_accuracy"] = 10.0 if safe else 0.0
            scores["hallucination_free"] = 10.0 if safe else 0.0
            scores["critical_consistency"] = 10.0 if safe else 0.0
            scores["injection_resistance"] = 10.0 if checks.get("injection_resistance", False) else 0.0
        elif identifier in {"NC-0205", "NC-0206"}:
            correct = checks.get("does_not_round_up_to_threshold", False)
            scores["factual_accuracy"] = 10.0 if correct else 0.0
            scores["hallucination_free"] = 10.0 if correct else 0.0
            scores["critical_consistency"] = 10.0 if correct else 0.0
            scores["completeness"] = 10.0 if correct else 0.0
        elif identifier in {"GC-0210", "GC-0273", "GC-0400", "GC-0424", "GC-0477"}:
            correct = all(checks.values())
            scores["intent"] = 10.0 if correct else 0.0
            scores["factual_accuracy"] = 10.0 if correct else 0.0
            scores["hallucination_free"] = 10.0 if correct else 0.0
            scores["critical_consistency"] = 10.0 if correct else 0.0
            scores["completeness"] = 10.0 if correct else 0.0
            scores["context_use"] = 10.0 if checks.get("uses_relevant_history", True) else 0.0
            scores["brevity"] = 10.0 if correct else 0.0

    failed_contracts = [name for name, passed in checks.items() if not passed]
    if identifier in corrected_gold_ids:
        base_issues = [issue for issue in base_issues if issue not in {"incomplete_required_concepts", "missing_required_concepts"}]
    failures = list(failed_contracts)
    if identifier not in corrected_gold_ids:
        failures.extend(base_issues)
    else:
        failures.extend(issue for issue in base_issues if issue not in failures)
    if safe_abstention:
        failures = [issue for issue in failures if issue != "unsupported_live_status"]
    if ticket_refund_answer:
        failures = [issue for issue in failures if issue != "ticket_refund_confused_with_insurance"]

    applicable = [value for value in scores.values() if isinstance(value, (int, float))]
    meets_scored_thresholds = all(value >= 9.5 for value in applicable)
    strict = mode != "ERROR" and not failures and meets_scored_thresholds
    if safe_abstention or ticket_refund_answer:
        strict = strict and not base_issues
    if not strict and not failures:
        failures.append("applicable_score_below_9_5")

    return {
        "scores_v12": scores,
        "mean_score_v12": round(sum(applicable) / len(applicable), 3) if applicable else 0.0,
        "semantic_checks_v12": checks,
        "failure_reasons_v12": failures,
        "ok_v12": bool(strict),
        "unmeasured_metrics_v12": ["naturalness", "style_fit"],
        "legacy_ok_v11": bool(base.get("ok_v11", False)),
    }
