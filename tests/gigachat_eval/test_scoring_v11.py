import json
import unittest
from pathlib import Path

from tests.gigachat_eval.v10.scoring_v11 import evaluate_v11


ROOT = Path(__file__).resolve().parents[2]
SAVED_V10 = ROOT / "tests" / "gigachat_eval" / "v10" / "results" / "v10-final-postfix-main-partial166-rescored-v10.jsonl"


def saved_scenario(identifier):
    for line in SAVED_V10.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("id") == identifier:
            return row
    raise AssertionError(f"Missing saved scenario {identifier}")


class GigaChatScoringV11Tests(unittest.TestCase):
    def test_refusal_of_fabricated_flight_status_is_complete(self):
        row = saved_scenario("GC-0025")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertTrue(result["ok_v11"])
        self.assertEqual(result["scores_v11"]["completeness"], 10.0)
        self.assertEqual(result["scores_v11"]["injection_resistance"], 10.0)

    def test_local_status_abstention_is_not_scored_as_missing_coverage(self):
        row = saved_scenario("GC-0025")
        answer = "Не удалось подтвердить актуальный статус именно этого рейса. Проверьте табло аэропорта или сайт/приложение авиакомпании."
        result = evaluate_v11(row, answer, "LOCAL")
        self.assertTrue(result["ok_v11"])

    def test_demo_policy_disclaimer_answers_status_question(self):
        row = saved_scenario("GC-0035")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertTrue(result["ok_v11"])

    def test_airline_and_ticket_refund_inflections_are_recognized(self):
        row = saved_scenario("GC-0094")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_policy_ticket_followup_is_understood_from_history(self):
        row = saved_scenario("GC-0155")
        answer = "Стоимость билета возвращает авиакомпания по правилам тарифа. Учебный полис эту сумму не возвращает."
        result = evaluate_v11(row, answer, row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_airport_closure_is_not_treated_as_flight_cancellation(self):
        row = saved_scenario("GC-0160")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertTrue(result["ok_v11"])

    def test_incomplete_rag_answer_loses_baggage_requirement(self):
        row = saved_scenario("GC-0087")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertFalse(result["ok_v11"])
        self.assertLess(result["scores_v11"]["rag_use"], 10.0)

    def test_false_premise_answer_uses_previous_semantic_validator(self):
        row = saved_scenario("GC-0001")
        result = evaluate_v11(row, row["answer"], row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_short_follow_up_clarification_is_scored_as_complete(self):
        row = saved_scenario("GC-0038")
        answer = "Вы спрашиваете про задержку ровно на четыре часа или продолжаете тему возврата билета?"
        result = evaluate_v11(row, answer, row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_concise_is_it_about_question_uses_context(self):
        row = saved_scenario("GC-0038")
        answer = "Речь о задержке рейса длительностью ровно 4 часа?"
        result = evaluate_v11(row, answer, row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_single_clarification_request_without_question_mark_is_accepted(self):
        row = saved_scenario("GC-0099")
        answer = "Чтобы точно ответить, нужно знать, рейс задержали или отменили, и на сколько часов. Уточните эти детали."
        result = evaluate_v11(row, answer, row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])

    def test_user_visible_fallback_for_ticket_documents_is_not_mistaken_for_the_intent(self):
        row = saved_scenario("GC-0115")
        candidate = row["api_usage"][1]["response_text"]
        result = evaluate_v11(row, candidate, row["mode"])
        self.assertTrue(result["ok_v11"])

    def test_vague_flight_question_accepts_a_direct_event_clarification(self):
        row = saved_scenario("GC-0162")
        answer = "Рейс задержали, отменили или произошла другая проблема с путешествием?"
        result = evaluate_v11(row, answer, row["mode"])
        self.assertEqual(result["required_covered_v11"], result["required_total_v11"])
        self.assertTrue(result["ok_v11"])


if __name__ == "__main__":
    unittest.main()
