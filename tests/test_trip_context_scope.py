import json
import unittest
from unittest.mock import patch

from backend import gigachat_client, product_api
from backend.mvp_knowledge import asks_for_trip_specific_context, local_trip_answer


class TripContextScopeTest(unittest.TestCase):
    def test_general_questions_do_not_use_selected_trip(self):
        history = [{"role": "user", "content": "Какой у меня рейс?"}]
        for question in ("Какие есть страховки?", "Почему полезна страховка?", "Какую страховку выбрать?", "Почему рейсы задерживают?", "Какая погода в Сочи?", "Что делать при задержке рейса?"):
            self.assertFalse(asks_for_trip_specific_context(question, history), question)

    def test_explicit_and_contextual_flight_questions_use_selected_trip(self):
        history = [{"role": "user", "content": "Когда вылет моего рейса?"}]
        for question in ("Какой у меня рейс?", "Когда вылет моего рейса?", "Почему задержали мой рейс?", "Какая страховка подойдет для моей поездки?", "Погода в аэропорту вылета", "А какая погода там?"):
            self.assertTrue(asks_for_trip_specific_context(question, history), question)
        self.assertFalse(asks_for_trip_specific_context("Статус рейса SU123 из Москвы"))
        self.assertFalse(asks_for_trip_specific_context("Я лечу из Москвы в Сочи, какая страховка подойдет?"))

    def test_trip_tool_and_data_follow_question_scope(self):
        trip = {"origin": "Москва", "destination": "Якутск", "departure_date": "2026-12-25", "flight_number": "S7-3007"}
        for question, expected in (("Почему полезна страховка?", False), ("Какой у меня рейс?", True)):
            handlers = product_api.build_assistant_tools("", trip, None, question)
            payloads = []

            def response(url, data, headers):
                payloads.append(json.loads(data))
                return {"choices": [{"message": {"role": "assistant", "content": "Страховка может помочь компенсировать расходы." if not expected else "Ваш рейс S7-3007."}}]}

            with patch.object(gigachat_client, "access_token", return_value="test"), patch.object(gigachat_client, "request_json", side_effect=response):
                gigachat_client.explain_with_tools(question, handlers)
            names = {item["name"] for item in payloads[0]["functions"]}
            self.assertEqual("get_trip_context" in names, expected)
            self.assertNotIn("find_my_trips", names)
            result = handlers["get_trip_context"]({})
            self.assertEqual(result["status"] == "FOUND", expected)

    def test_saved_trips_are_available_when_requested(self):
        handlers = product_api.build_assistant_tools("", None, None, "Какие у меня поездки?")
        with patch.object(gigachat_client, "access_token", return_value="test"), patch.object(gigachat_client, "request_json", return_value={"choices": [{"message": {"content": "Поездки можно посмотреть в разделе «Мои поездки»."}}]}) as request:
            gigachat_client.explain_with_tools("Какие у меня поездки?", handlers)
        payload = json.loads(request.call_args.args[1])
        self.assertIn("find_my_trips", {item["name"] for item in payload["functions"]})

    def test_local_flight_answer_uses_only_requested_trip(self):
        trip = {"origin": "Москва", "destination": "Якутск", "departure_date": "2026-12-25", "flight_number": "S7-3007"}
        self.assertIn("S7-3007", local_trip_answer("Какой у меня рейс?", trip))
        self.assertIsNone(local_trip_answer("Почему полезна страховка?", trip))
        self.assertIn("не проверен", local_trip_answer("Почему мой рейс задержан?", trip))


if __name__ == "__main__":
    unittest.main()
