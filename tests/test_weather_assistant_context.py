import unittest
from unittest.mock import patch

from backend import product_api
from backend.gigachat_client import _agent_answer_error, grounded_guard_fallback


class WeatherAssistantContextTest(unittest.TestCase):
    def setUp(self):
        product_api.WEATHER_SNAPSHOTS.clear()

    def tearDown(self):
        product_api.WEATHER_SNAPSHOTS.clear()

    def test_snapshot_is_scoped_to_account_trip_time_and_refresh(self):
        trip = {"id": "trip", "departure_at": "2026-12-21T12:00:00+03:00"}
        with patch.object(product_api, "flight_weather_advice", side_effect=[{"id": n} for n in range(6)]) as source, patch.object(product_api.time, "monotonic", return_value=0) as clock:
            self.assertEqual(0, product_api.selected_flight_weather("owner", trip)["id"])
            clock.return_value = 299
            self.assertEqual(0, product_api.selected_flight_weather("owner", trip)["id"])
            self.assertEqual(1, product_api.selected_flight_weather("other", trip)["id"])
            clock.return_value = 300
            self.assertEqual(2, product_api.selected_flight_weather("owner", trip)["id"])
            self.assertEqual(3, product_api.selected_flight_weather("owner", {**trip, "departure_at": "2026-12-22T12:00:00+03:00"})["id"])
            self.assertEqual(4, product_api.selected_flight_weather("owner", trip, refresh=True)["id"])
            self.assertEqual(5, source.call_count)

    def test_validator_and_fallback_keep_airport_and_measured_visibility(self):
        fact = product_api.selected_weather_fact({"source": "Open-Meteo", "airports": [{"airport": "Хибины", "metrics": {"visibility": 380}, "risk_factors": [{"key": "visibility", "text": "низкая видимость"}]}]})
        question = "Какие погодные условия моего рейса повлияли на рекомендацию страховки?"
        for answer in ("Погода не влияет на рекомендацию страховки.", "Хибины: видимость 390 м.", "Страховка может снизить финансовые потери."):
            with self.subTest(answer=answer):
                self.assertIsNotNone(_agent_answer_error(question, answer, [], [fact]))
        for value in ("380 м", "0,38 км"):
            answer = f"Хибины: видимость {value} — повод сравнить страховки. Выплата может снизить финансовые потери при подтверждённой задержке; прогноз её не подтверждает."
            self.assertIsNone(_agent_answer_error(question, answer, [], [fact]))
        self.assertIsNotNone(_agent_answer_error(question, "Хибины: видимость 380 м, рейс обязательно задержат.", [], [fact]))
        self.assertIsNotNone(_agent_answer_error(question, "Хибины: видимость 380 м. Страховка компенсирует питание и гостиницу.", [], [fact]))
        fallback = grounded_guard_fallback(question, "Не указан погодный фактор", facts=[fact])
        self.assertIn("Хибины: низкая видимость 380 м", fallback)
        self.assertIn("не подтверждает задержку", fallback)

    def test_different_airport_zones_and_levels_are_not_interchangeable(self):
        # Synthetic route with two zones; SU 1346 itself is wholly UTC+03:00.
        fact = product_api.selected_weather_fact({
            "source":"Open-Meteo","risk_level":"HIGH","airports":[
                {"airport":"Кольцово","role":"Вылет","risk_level":"LOW",
                 "window_start":"2026-12-21T09:50:00+05:00","window_end":"2026-12-21T13:50:00+05:00"},
                {"airport":"Хибины","role":"Прилёт","risk_level":"HIGH",
                 "window_start":"2026-12-21T12:20:00+03:00","window_end":"2026-12-21T16:20:00+03:00",
                 "metrics":{"visibility":300},"risk_factors":[{"key":"visibility","level":"HIGH","text":"низкая видимость"}]}]})
        fact["include_benefit"] = False
        q = "Из-за чего показан HIGH?"
        correct = ("По данным Open-Meteo, на вылете в Кольцово уровень LOW, окно 09:50–13:50 UTC+05:00. "
                   "На прилёте в Хибинах уровень HIGH: видимость 300 м в окне 12:20–16:20 UTC+03:00.")
        self.assertIsNone(_agent_answer_error(q,correct,[],[fact]))
        for wrong in (correct.replace("UTC+03:00","UTC+05:00"), correct.replace("уровень LOW","уровень HIGH"),
                      correct.replace("на вылете в Кольцово","на прилёте в Кольцово")):
            self.assertIsNotNone(_agent_answer_error(q,wrong,[],[fact]))

    def test_missing_and_demo_weather_remain_distinguishable(self):
        missing = product_api.selected_weather_fact({"source": "Open-Meteo", "risk_level": "UNKNOWN", "title": "Данных недостаточно", "airports": []})
        self.assertEqual([], missing["weather_factors"])
        self.assertIn("Данных недостаточно", missing["weather_summary"])
        demo = product_api.selected_weather_fact({"source": "Демо-сценарий", "demo": True, "airports": []})
        self.assertTrue(demo["demo"])
