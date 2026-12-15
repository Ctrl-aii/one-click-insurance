import json
import unittest
from unittest.mock import patch

from backend.gigachat_client import _agent_answer_error, _trim_unrequested_baggage_discussion, explain_with_tools, grounded_guard_fallback
from backend.server import MvpAssistantRequest, answer_mvp_question


class AssistantTripBenefitTest(unittest.TestCase):
    def setUp(self):
        self.trip = {"origin": "Новосибирск", "destination": "Екатеринбург", "departure_date": "2026-12-25", "flight_number": "S7-1234"}

    def test_preview_context_only_used_for_personal_question(self):
        for question, personal in (("Почему полезна страховка?", False), ("Почему страховка полезна для моей поездки?", True)):
            request = MvpAssistantRequest(question=question, trip_context=self.trip)
            result = answer_mvp_question(request)
            self.assertEqual("Екатеринбург" in result["answer"], personal)

    def test_agent_receives_preview_and_trip_tool(self):
        request = MvpAssistantRequest(question="Почему страховка полезна для моей поездки?", trip_context=self.trip, external_ai_consent=True)
        with patch("backend.server.gigachat_configured", return_value=True), patch("backend.server.gigachat_explain_with_tools", return_value={"answer": "Пояснение", "mode": "GIGACHAT"}) as agent:
            answer_mvp_question(request)
        facts = agent.call_args.kwargs["facts"]
        self.assertTrue(any(item.get("trip_destination") == "Екатеринбург" for item in facts))
        self.assertEqual(agent.call_args.args[1]["get_trip_context"]({})["trip"]["flight_number"], "S7-1234")

    def test_agent_cannot_ignore_personal_context(self):
        question = "Почему страховка полезна для моей поездки?"
        facts = [{"rule_id": "SELECTED-TRIP-CONTEXT", "trip_origin": self.trip["origin"], "trip_destination": self.trip["destination"]}]
        error = _agent_answer_error(question, "Страховка помогает компенсировать расходы при задержке.", [], facts)
        self.assertTrue(error.startswith("Используй данные выбранной поездки"))
        self.assertIn("Екатеринбург", grounded_guard_fallback(question, error, facts=facts))
        self.assertIsNone(_agent_answer_error(question, "Для рейса в Екатеринбург выплата может помочь покрыть часть расходов при задержке.", [], facts))

    def test_agent_cannot_promise_reimbursement_of_specific_expenses(self):
        facts = [{"rule_id": "EVRO-SR-DELAY"}]
        question = "Почему полезна страховка?"
        error = _agent_answer_error(question, "Страховка компенсирует расходы на питание и ночёвку.", [], facts)
        self.assertTrue(error.startswith("Карточки описывают расчёт выплаты"))
        self.assertIn("финансовые потери", grounded_guard_fallback(question, error, facts=facts))

    def test_unrequested_baggage_does_not_displace_benefit_answer(self):
        answer = "Выплата может снизить финансовые потери при задержке. Покрытие багажа не подтверждено."
        self.assertEqual(_trim_unrequested_baggage_discussion("Почему полезна страховка?", answer), "Выплата может снизить финансовые потери при задержке.")
        self.assertEqual(_trim_unrequested_baggage_discussion("Почему полезна страховка багажа?", answer), answer)

    def test_personal_benefit_after_baggage_discussion_stays_on_current_question(self):
        history = [{"role": "user", "content": "А багаж покрывается?"}, {"role": "assistant", "content": "В карточках покрытие багажа не подтверждено."}]
        question = "Почему страховка полезна для моей поездки?"
        facts = [
            {"rule_id": "ALFA-SR-DELAY"},
            {"rule_id": "EVRO-SR-DELAY"},
            {"rule_id": "SELECTED-TRIP-CONTEXT", "trip_origin": self.trip["origin"], "trip_destination": self.trip["destination"], "trip_flight_number": self.trip["flight_number"]},
        ]
        answer = grounded_guard_fallback(question, "В текущих карточках условия страхования багажа не подтверждены.", history, facts=facts)
        self.assertIn("Новосибирск — Екатеринбург", answer)
        self.assertNotIn("багажа", answer)
        self.assertEqual(_trim_unrequested_baggage_discussion(question, "Выплата может помочь при задержке. Покрытие багажа не подтверждено.", history), "Выплата может помочь при задержке.")

    def test_new_question_ignores_unrelated_history_in_model_request(self):
        history = [{"role": "user", "content": "Мой багаж потерялся, что с ним?"}, {"role": "assistant", "content": "Условия багажа не подтверждены."}]
        facts = [{"rule_id": "ALFA-SR-DELAY", "text": "Порог Альфы строго больше 240 минут."}, {"rule_id": "EVRO-SR-DELAY", "text": "Порог Евроинса от 240 минут."}]
        response = {"choices": [{"message": {"role": "assistant", "content": "Доступны АльфаТревел Классик C и Евроинс. Условия задержки различаются."}}]}
        with patch("backend.gigachat_client.access_token", return_value="test-token"), patch("backend.gigachat_client.request_json", return_value=response) as request:
            explain_with_tools("Какие страховки есть?", {"search_project_knowledge": lambda _: {"status": "FOUND", "citations": facts}}, history=history, facts=facts)
        messages = json.loads(request.call_args.args[1])["messages"]
        self.assertNotIn("Мой багаж потерялся", json.dumps(messages, ensure_ascii=False))

    def test_fallback_follows_current_catalog_and_refund_questions(self):
        history = [{"role": "user", "content": "Багаж покрывается?"}]
        facts = [{"rule_id": "ALFA-SR-DELAY"}, {"rule_id": "EVRO-SR-DELAY"}]
        error = "В текущих карточках условия страхования багажа не подтверждены."
        self.assertIn("Альфа", grounded_guard_fallback("Какие страховки есть?", error, history, facts=facts))
        self.assertIn("авиакомпания", grounded_guard_fallback("Как вернуть деньги за билет?", error, history, facts=facts))


if __name__ == "__main__":
    unittest.main()
