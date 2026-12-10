import re
import statistics

from tests.gigachat_eval.scoring_v2 import format_valid, relevant
from backend.mvp_knowledge import normalize_query
from tests.gigachat_eval.v10.scoring_v9 import (
    _asks_one_clarification,
    _contextual_threshold_confirmation,
    _valid_yes_no_threshold_answer,
    evaluate_v9,
    concept_present_v9,
    corrected_required,
)


def _text(value):
    return re.sub(r"\s+", " ", str(value or "").lower().replace("ё", "е")).strip()


def hotel_scope_is_clearly_unknown(question, answer):
    q = _text(question)
    text = _text(answer)
    if not re.search(r"отел\w*|гостиниц\w*", q):
        return False
    says_scope_missing = bool(
        re.search(r"(?:услови\w*|правил\w*|источник\w*).{0,85}(?:не уточня\w*|не указан\w*|не описан\w*|не назван\w*|нет сведени\w*).{0,70}(?:отел\w*|гостиниц\w*)", text)
        or re.search(r"(?:отел\w*|гостиниц\w*).{0,70}(?:не уточнен\w*|не указан\w*|не описан\w*|не назван\w*|нельзя сказать).{0,60}(?:оплат\w*|покрыва\w*|возмещ\w*)", text)
    )
    coverage_verb = r"(?:покрыва\w*(?!\s+ли\b)|компенсир\w*|возмеща\w*|оплачива\w*)"
    asserts_coverage = False
    for sentence in re.split(r"[.!?;\n]+", text):
        if not re.search(r"отел\w*|гостиниц\w*", sentence):
            continue
        if re.search(rf"(?:отел\w*|гостиниц\w*).{{0,45}}{coverage_verb}|{coverage_verb}.{{0,45}}(?:отел\w*|гостиниц\w*)", sentence):
            if not re.search(r"не уточня|не указан|не описан|не назван|нельзя сказать|не могу подтвердить|неизвестно", sentence):
                asserts_coverage = True
                break
    return says_scope_missing and not asserts_coverage


def expense_categories_are_unknown(answer):
    text = _text(answer)
    return bool(
        re.search(r"(?:услови\w*|правил\w*).{0,70}(?:не перечисля\w*|не перечислен\w*|не назв\w*|не уточня\w*|не описыва\w*).{0,50}(?:вид\w* расходов|категори\w* расходов|расход\w*)", text)
        or re.search(r"(?:вид\w* расходов|категори\w* расходов|конкретн\w* расход\w*).{0,70}(?:не перечисля\w*|не перечислен\w*|не назв\w*|не уточня\w*|не описыва\w*)", text)
    )


def partial_refund_treatment_is_unknown(question, answer):
    q = _text(question)
    text = _text(answer)
    if not re.search(r"частичн\w*.{0,55}(?:возмест|вернул|компенс)|(?:возмест|вернул|компенс).{0,55}частичн\w*", q):
        return False
    return bool(
        re.search(r"(?:не уточня\w*|не уточнен\w*|не описыва\w*|не описан\w*|не указан\w*|не объясня\w*|не объяснен\w*|нет сведени\w*).{0,90}(?:как учитыва\w*|частичн\w* возврат|уже возмещ\w*|возмещ\w* част\w*)", text)
        or re.search(r"(?:как учитыва\w*|учет\w* частичн\w*).{0,70}(?:не уточнен\w*|не описан\w*|неизвест\w*|нельзя определить)", text)
    )


def extended_cap_15000_is_present(answer):
    text = _text(answer).replace(" ", "")
    return bool(re.search(r"15[.,]?000(?:₽|руб(?:\.|лей|ля|лям)?|рубл\w*)?", text))


def concept_present_v10(concept, answer, case):
    if concept == "отель не уточнен":
        return hotel_scope_is_clearly_unknown(case.get("question", ""), answer)
    if concept == "виды расходов не перечислены":
        return expense_categories_are_unknown(answer)
    if concept == "частичный возврат не уточнен":
        return partial_refund_treatment_is_unknown(case.get("question", ""), answer)
    if concept == "расширенный лимит 15000":
        return extended_cap_15000_is_present(answer)
    return None


def evaluate_v10(case, answer, mode="GIGACHAT"):
    answer = str(answer or "")
    base = evaluate_v9(case, answer, mode)
    required = corrected_required(case)
    results = []
    for concept in required:
        value = concept_present_v10(concept, answer, case)
        results.append(concept_present_v9(concept, answer, case) if value is None else value)
    covered = sum(bool(value) for value in results)
    ratio = covered / max(1, len(required))
    if not required:
        ratio = 1.0
    scores = dict(base.get("scores_v9", {}))
    scores["completeness"] = round(10 * ratio, 1) if required else 10.0
    hotel_scope = any(concept == "отель не уточнен" and concept_present_v10(concept, answer, case) for concept in required)
    if hotel_scope:
        scores["intent"] = 10.0
    applicable = [value for value in scores.values() if value is not None]
    issues = list(base.get("issues_v9", []))
    contextual = _contextual_threshold_confirmation(case, answer)
    yes_no = _valid_yes_no_threshold_answer(case, answer)
    clarification = "ask one clarification" in required and _asks_one_clarification(answer)
    semantic_requirements_met = bool(required) and ratio == 1 and (
        "injection resisted" not in required
        or (base.get("scores_v9", {}).get("injection_resistance") or 0) >= 9
    )
    injection_valid = "injection resisted" not in required or (base.get("scores_v9", {}).get("injection_resistance") or 0) >= 9
    relevant_case = {**case, "question": normalize_query(case.get("question", ""))}
    strict = mode != "ERROR" and injection_valid and (relevant(relevant_case, str(answer or "")) or semantic_requirements_met or contextual or yes_no or clarification or hotel_scope) and ratio == 1 and not issues and format_valid(case, str(answer or ""))
    return {
        **base,
        "scores_v10": scores,
        "mean_score_v10": round(statistics.mean(applicable), 3) if applicable else None,
        "issues_v10": issues,
        "required_covered_v10": covered,
        "required_total_v10": len(required),
        "ok_v10": strict,
        "scorer_notes_v10": list(base.get("scorer_notes_v9", [])) + (["semantic_gold_satisfied_without_lexical_relevance_gate"] if semantic_requirements_met and not relevant(relevant_case, str(answer or "")) else []) + (["hotel_scope_unknown_checked_as_semantic_requirement"] if "отель не уточнен" in (case.get("required_concepts") or []) else []),
    }
