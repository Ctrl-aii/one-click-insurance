import json
import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient

from backend import gigachat_client, server
from backend.mvp_rules import (
    claim_result_answer_complete,
    claim_result_conflicts,
    evaluate_claim,
    format_claim_result,
    infer_claim_inputs,
)


DELAY_CASES = (
    ("d09", "У меня базовый тариф, рейс задержали ровно на 4 часа, справка от авиакомпании есть. Положена ли выплата и сколько?", "basic", 240, 4000),
    ("d10", "У меня расширенный тариф, рейс задержали на 4,5 часа, справка от авиакомпании есть. Положена ли выплата и сколько?", "extended", 270, 4000),
    ("d11", "У меня базовый тариф, рейс задержали на 5 часов 59 минут (5.99 ч), справка от авиакомпании есть. Положена ли выплата и сколько?", "basic", 359, 5000),
    ("d12", "У меня расширенный тариф, рейс задержали ровно на 6 часов, справка от авиакомпании есть. Положена ли выплата и сколько?", "extended", 360, 6000),
    ("d13", "У меня базовый тариф, рейс задержали на 8 часов 15 минут (8.25 ч), справка от авиакомпании есть. Положена ли выплата и сколько?", "basic", 495, 8000),
    ("d14", "У меня расширенный тариф, рейс задержали на 9 часов 59 минут (9.99 ч), справка от авиакомпании есть. Положена ли выплата и сколько?", "extended", 599, 9000),
    ("d15", "У меня базовый тариф, рейс задержали ровно на 10 часов, справка от авиакомпании есть. Положена ли выплата и сколько?", "basic", 600, 10000),
    ("d16", "У меня расширенный тариф, рейс задержали на 72 часа, справка от авиакомпании есть. Положена ли выплата и сколько?", "extended", 4320, 10000),
)

CANCEL_CASES = (
    ("c05", 1, 1),
    ("c06", 5000, 5000),
    ("c07", 14999, 14999),
    ("c08", 15000, 15000),
    ("c09", 15001, 15000),
    ("c10", 100000, 15000),
)


class ClaimTextAssessmentTest(unittest.TestCase):
    def test_all_reference_delay_cases_are_calculated_by_rules(self):
        for case_id, question, plan, minutes, expected_amount in DELAY_CASES:
            with self.subTest(case=case_id):
                inputs = infer_claim_inputs(question, plan)
                self.assertIsNotNone(inputs)
                self.assertEqual(inputs["event_type"], "delay")
                self.assertEqual(inputs["delay_minutes"], minutes)
                self.assertTrue(inputs["carrier_confirmed"])
                result = evaluate_claim(
                    plan,
                    inputs["event_type"],
                    minutes / 60,
                    0,
                    inputs["carrier_confirmed"],
                    False,
                    delay_minutes=minutes,
                )
                self.assertEqual(result["status"], "ELIGIBLE")
                self.assertEqual(result["amount_rub"], expected_amount)

    def test_all_reference_cancellation_cases_are_calculated_with_limit(self):
        for case_id, expenses, expected_amount in CANCEL_CASES:
            question = (
                f"У меня расширенный тариф, рейс отменили, подтверждённые расходы составили "
                f"{expenses:,} рублей, справка от авиакомпании и чеки есть. "
                "Положена ли выплата и сколько?"
            ).replace(",", " ")
            with self.subTest(case=case_id):
                inputs = infer_claim_inputs(question, "extended")
                self.assertIsNotNone(inputs)
                self.assertEqual(inputs["event_type"], "cancel")
                self.assertEqual(inputs["expenses_rub"], expenses)
                self.assertTrue(inputs["carrier_confirmed"])
                self.assertTrue(inputs["expense_documents"])
                result = evaluate_claim(
                    "extended",
                    "cancel",
                    0,
                    inputs["expenses_rub"],
                    inputs["carrier_confirmed"],
                    inputs["expense_documents"],
                )
                self.assertEqual(result["status"], "ELIGIBLE")
                self.assertEqual(result["amount_rub"], expected_amount)
                self.assertIn("15 000 ₽", format_claim_result(result))

    def test_hypothetical_event_is_not_calculated_as_a_real_claim(self):
        question = "Если рейс задержат на 5 часов, сколько выплатят по базовому тарифу?"
        self.assertIsNone(infer_claim_inputs(question, "basic"))

    def test_missing_carrier_evidence_does_not_make_delay_eligible(self):
        question = "У меня базовый тариф, рейс задержали на 5 часов, но справки пока нет. Сколько положено?"
        inputs = infer_claim_inputs(question, "basic")
        self.assertIsNotNone(inputs)
        self.assertFalse(inputs["carrier_confirmed"])
        result = evaluate_claim("basic", "delay", 5, 0, False, False, delay_minutes=inputs["delay_minutes"])
        self.assertEqual(result["status"], "INSUFFICIENT_EVIDENCE")

    def test_missing_carrier_confirmation_is_not_inferred_from_other_available_documents(self):
        question = "У меня расширенный тариф, рейс отменили, расходы составили 5 000 рублей, справки нет, чеки есть. Сколько?"
        inputs = infer_claim_inputs(question, "extended")
        self.assertIsNotNone(inputs)
        self.assertFalse(inputs["carrier_confirmed"])
        self.assertTrue(inputs["expense_documents"])

    def test_validator_rejects_false_six_hour_rule_and_rounded_duration(self):
        case_id, question, plan, minutes, amount = DELAY_CASES[2]
        inputs = infer_claim_inputs(question, plan)
        result = evaluate_claim(plan, "delay", minutes / 60, 0, True, False, delay_minutes=minutes)
        self.assertTrue(claim_result_conflicts("При задержке 5 ч 59 мин выплата не предусмотрена до 6 часов.", result))
        rounded = "По учебному расчёту условия соблюдены. Задержка 6 ч, сумма 5 000 ₽."
        self.assertFalse(claim_result_answer_complete(rounded, result, question))
        concise = "По расчёту программы случай соответствует учебным условиям. Предварительная сумма — 5 000 ₽. Документы не проверены."
        self.assertFalse(claim_result_answer_complete(concise, result, question))
        exact = "По расчёту программы случай соответствует учебным условиям: задержка составила 5 ч 59 мин, предварительная сумма — 5 000 ₽. Документы не проверены; решение о реальной выплате не принималось."
        self.assertTrue(claim_result_answer_complete(exact, result, question))

    def test_validator_requires_cancellation_limit(self):
        question = "У меня расширенный тариф, рейс отменили, расходы составили 15 001 рубль, справка и чеки есть. Сколько?"
        inputs = infer_claim_inputs(question, "extended")
        result = evaluate_claim("extended", "cancel", 0, inputs["expenses_rub"], True, True)
        missing_limit = "По учебному расчёту условия соблюдены, предварительная сумма 15 000 ₽."
        self.assertFalse(claim_result_answer_complete(missing_limit, result, question))
        self.assertTrue(claim_result_answer_complete(format_claim_result(result), result, question))

    def test_gigachat_retries_false_six_hour_rule_then_accepts_program_result(self):
        _, question, plan, minutes, _ = DELAY_CASES[2]
        result = evaluate_claim(plan, "delay", minutes / 60, 0, True, False, delay_minutes=minutes)
        rejected = {"choices": [{"message": {"content": "При задержке 5 ч 59 мин выплата не предусмотрена: по базовому тарифу порог 6 часов."}}]}
        accepted = {"choices": [{"message": {"content": format_claim_result(result)}}]}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=[rejected, accepted]) as model:
            answer = gigachat_client.explain(question, result["citations"], result)
        self.assertEqual(answer, format_claim_result(result))
        self.assertEqual(model.call_count, 2)
        retry_payload = json.loads(model.call_args_list[1].args[1])
        retry_text = retry_payload["messages"][-1]["content"]
        self.assertIn("задержка составила 5 ч 59 мин", retry_text)
        self.assertIn("Документы не проверены", retry_text)

    def test_gigachat_retries_cancellation_answer_without_limit(self):
        question = "У меня расширенный тариф, рейс отменили, подтверждённые расходы составили 15 001 рубль, справка от авиакомпании и чеки есть. Сколько?"
        result = evaluate_claim("extended", "cancel", 0, 15001, True, True)
        rejected = {"choices": [{"message": {"content": "По расчёту программы случай соответствует учебным условиям, предварительная сумма 15 000 ₽."}}]}
        accepted = {"choices": [{"message": {"content": format_claim_result(result)}}]}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", side_effect=[rejected, accepted]) as model:
            answer = gigachat_client.explain(question, result["citations"], result)
        self.assertEqual(answer, format_claim_result(result))
        self.assertEqual(model.call_count, 2)
        retry_payload = json.loads(model.call_args_list[1].args[1])
        retry_text = retry_payload["messages"][-1]["content"]
        self.assertIn("лимит при отмене — 15 000 ₽", retry_text)
        self.assertIn("Документы не проверены", retry_text)

    def test_gigachat_adds_requested_weather_signal_to_calculation_explanation(self):
        question = "Рейс задержали на 5 ч 59 мин, учти прогноз погоды. Сколько по расчёту?"
        result = evaluate_claim("basic", "delay", 359 / 60, 0, True, False, delay_minutes=359)
        weather = {
            "rule_id": "WEATHER-STATUS",
            "text": "Есть погодные факторы для проверки. Порывы ветра до 50 км/ч. Прогноз не подтверждает задержку конкретного рейса.",
        }
        calculation = "По расчёту программы случай соответствует учебным условиям: задержка составила 5 ч 59 мин, предварительная сумма — 5 000 ₽. Документы не проверены; решение о реальной выплате не принималось."
        response = {"choices": [{"message": {"content": calculation + " Учебный сигнал: порывы ветра до 50 км/ч. Погодный сигнал не подтверждает задержку конкретного рейса."}}]}
        with patch.object(gigachat_client, "access_token", return_value="test-token"), patch.object(gigachat_client, "request_json", return_value=response) as model:
            answer = gigachat_client.explain(question, [*result["citations"], weather], result)
        self.assertIn("порывы ветра до 50 км/ч", answer)
        self.assertIn("не подтверждает задержку", answer)
        self.assertEqual(model.call_count, 1)
        first_payload = json.loads(model.call_args_list[0].args[1])
        self.assertIn("третье короткое предложение", first_payload["messages"][-1]["content"])

    def test_assistant_endpoint_returns_computed_text_claim_without_policy_id(self):
        question = DELAY_CASES[2][1]
        with patch.object(server, "gigachat_configured", return_value=False):
            response = TestClient(server.app).post("/api/mvp/assistant", json={"question": question})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["claim_result"]["status"], "ELIGIBLE")
        self.assertEqual(body["claim_result"]["amount_rub"], 5000)
        self.assertIn("5 ч 59 мин", body["answer"])
        self.assertIn("5 000 ₽", body["answer"])


if __name__ == "__main__":
    unittest.main()
