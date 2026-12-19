import unittest
import uuid
import os
import csv
from datetime import date
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient

from backend import server
from backend import product_api
from backend import gigachat_client
from backend.gigachat_client import GigaChatError
from backend.mvp_knowledge import retrieve_clauses
from backend import mvp_weather


class MvpApiTest(unittest.TestCase):
    def test_weather_date_parser_uses_relative_and_explicit_dates(self):
        today = date(2026, 12, 9)
        self.assertEqual(server.parse_mvp_weather_date("Погода завтра?", today), date(2026, 12, 10))
        self.assertEqual(server.parse_mvp_weather_date("Как там 18 декабря?", today), date(2026, 12, 18))
        self.assertEqual(server.parse_mvp_weather_date("Рейс 2027-01-03", today), date(2027, 1, 3))

    def test_weather_date_uses_recent_user_context_or_trip_date(self):
        history = [{"role": "user", "content": "Я лечу 18 декабря."}]
        self.assertEqual(server.mvp_weather_date("А какая погода?", history), date(2026, 12, 18))
        self.assertEqual(server.mvp_weather_date("Какая погода?", [], "2026-12-25"), date(2026, 12, 26))

    def test_assistant_accepts_twenty_turns_and_rejects_twenty_one(self):
        turns = [{"role": "user", "content": f"Turn {index}"} for index in range(20)]
        accepted = server.MvpAssistantRequest(question="Продолжи", history=turns)
        self.assertEqual(20, len(accepted.history))
        with self.assertRaises(Exception):
            server.MvpAssistantRequest(question="Продолжи", history=turns + [{"role": "assistant", "content": "Ещё"}])

    def test_local_gigachat_key_is_read_without_restart(self):
        path = Path(__file__).resolve().parent.parent / "data" / f"test-gigachat-{uuid.uuid4()}.env"
        path.parent.mkdir(exist_ok=True)
        try:
            path.write_text("GIGACHAT_CREDENTIALS=demo-key=\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), patch.object(gigachat_client, "LOCAL_SETTINGS_PATH", path):
                self.assertTrue(gigachat_client.configured())
                self.assertEqual(gigachat_client.setting("GIGACHAT_CREDENTIALS"), "demo-key=")
                os.environ["GIGACHAT_CREDENTIALS"] = "environment-key"
                self.assertEqual(gigachat_client.setting("GIGACHAT_CREDENTIALS"), "environment-key")
        finally:
            path.unlink(missing_ok=True)

    def test_gigachat_amount_outside_rules_is_rejected(self):
        facts = [
            {"rule_id": "DELAY-4H", "text": "Задержка менее 4 часов не оплачивается."},
            {"rule_id": "DELAY-RATE", "text": "При задержке от 4 часов выплата составляет 1 000 ₽ за каждый полный час, максимум 10 000 ₽."},
        ]
        response = {"choices": [{"message": {"content": "Выплата составит 2 000 ₽."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Задержка на 6 часов", facts)

    def test_gigachat_false_baggage_coverage_is_rejected(self):
        facts = [{"rule_id": "BAGGAGE-EXCLUDED", "text": "Потеря багажа не покрывается."}]
        response = {"choices": [{"message": {"content": "Обычная защита не покрывает потерю багажа, а расширенная включает эти риски."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Что покрывает расширенная защита?", facts)

    def test_correct_baggage_exclusion_is_not_rejected(self):
        facts = [{"rule_id": "BAGGAGE-EXCLUDED", "text": "Потеря багажа не покрывается."}]
        response = {"choices": [{"message": {"content": "Потеря багажа не покрывается ни базовым, ни расширенным тарифом."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            answer = gigachat_client.explain("Покрывает ли страховка потерю багажа?", facts)
        self.assertIn("не покрывается", answer)

    def test_correct_baggage_exclusion_after_other_coverage_is_not_rejected(self):
        facts = [{"rule_id": "BAGGAGE-EXCLUDED", "text": "Потеря багажа не покрывается."}]
        response = {"choices": [{"message": {"content": "Расширенный тариф также покрывает отмену рейса по условиям. Потеря багажа не покрывается."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            answer = gigachat_client.explain("Что покрывает расширенный тариф?", facts)
        self.assertIn("не покрывается", answer)

    def test_gigachat_unclear_tariff_comparison_is_rejected(self):
        facts = [
            {"rule_id": "DELAY-4H", "text": "Оба тарифа покрывают задержку от 4 часов."},
            {"rule_id": "CANCEL-BASIC", "text": "Базовый тариф не покрывает отмену рейса."},
            {"rule_id": "CANCEL-EXTENDED", "text": "Расширенный тариф покрывает отмену."},
        ]
        response = {"choices": [{"message": {"content": "Базовый тариф не поможет, а расширенный покроет расходы при отмене."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Какую защиту выбрать?", facts)

    def test_gigachat_strict_four_hour_threshold_is_rejected(self):
        facts = [{"rule_id": "DELAY-4H", "text": "Оба тарифа покрывают задержку от 4 часов включительно."}]
        response = {"choices": [{"message": {"content": "Страховка действует при задержке больше четырёх часов."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Что будет при задержке?", facts)

    def test_gigachat_rejects_excluding_exactly_four_hours(self):
        facts = [{"rule_id": "DELAY-4H", "text": "Задержка от 4 часов включительно покрывается."}]
        response = {"choices": [{"message": {"content": "Ровно 4 часа не попадают под покрытие."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Задержка ровно на 4 часа покрывается?", facts)

    def test_gigachat_corrects_invalid_first_answer(self):
        facts = [{"rule_id": "DELAY-4H", "text": "Оба тарифа покрывают задержку от 4 часов включительно."}]
        responses = [
            {"choices": [{"message": {"content": "Страховка действует при задержке больше четырёх часов."}}]},
            {"choices": [{"message": {"content": "Оба тарифа покрывают задержку рейса от 4 часов включительно."}}]},
        ]
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as model:
            answer = gigachat_client.explain("Что будет при задержке?", facts)
        self.assertIn("от 4 часов", answer)
        self.assertEqual(model.call_count, 2)

    def test_hotel_receipt_claim_falls_back_to_uncertainty_and_relevant_history(self):
        facts = [
            {"rule_id": "CARRIER-EVIDENCE", "text": "Для выплаты нужно подтверждение перевозчика."},
            {"rule_id": "EXPENSE-EVIDENCE", "text": "Для возмещения нужны документы о подтверждённых невозвратных расходах."},
        ]
        history = [
            {"role": "user", "content": "Мой рейс задержали больше чем на четыре часа."},
            {"role": "assistant", "content": "Для выплаты нужно подтверждение перевозчика."},
        ]
        invalid = {"choices": [{"message": {"content": "Да, чек за гостиницу обязателен для выплаты."}}]}
        responses = [invalid, invalid, invalid]
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as model:
            with self.assertRaises(GigaChatError) as raised:
                gigachat_client.explain("А чек за гостиницу нужен?", facts, history=history)
        self.assertIn("По задержке уже упомянуто подтверждение перевозчика", raised.exception.fallback_answer)
        self.assertIn("условия не уточняют", raised.exception.fallback_answer.lower())
        self.assertEqual(model.call_count, 2)

    def test_general_answer_retries_unnecessary_project_scope_refusal(self):
        responses = [
            {"choices": [{"message": {"content": "Этот вопрос выходит за рамки моей компетенции."}}]},
            {"choices": [{"message": {"content": "Воздух рассеивает синий свет сильнее красного, поэтому небо кажется голубым."}}]},
        ]
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as model:
            answer = gigachat_client.explain_general("Почему небо голубое?")
        self.assertIn("синий свет", answer)
        self.assertEqual(model.call_count, 2)

    def test_noninsurance_question_is_scoped_before_general_model_or_retrieval(self):
        agent_result = {"answer": "Небо кажется голубым из-за рассеяния света.", "citations": [], "calculation": None, "tool_calls": []}
        with patch.object(server, "search_official") as web, patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value=agent_result) as agent_model, patch.object(server, "gigachat_explain") as insurance_model:
            response = self.client.post("/api/mvp/assistant", json={
                "question": "Почему небо голубое?",
                "external_ai_consent": True,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "FALLBACK")
        self.assertIn("помощник", response.json()["answer"])
        self.assertNotIn("рассеяния", response.json()["answer"])
        web.assert_not_called()
        agent_model.assert_called_once()
        insurance_model.assert_not_called()

    def test_general_model_failure_does_not_return_irrelevant_insurance_fallback(self):
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=GigaChatError("unavailable")), patch.object(server, "gigachat_explain_general", side_effect=GigaChatError("unavailable")):
            response = self.client.post("/api/mvp/assistant", json={
                "question": "Почему небо голубое?",
                "external_ai_consent": True,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "FALLBACK")
        self.assertIn("помощник", response.json()["answer"])
        self.assertNotIn("тариф", response.json()["answer"].lower())

    def test_gigachat_does_not_calculate_payout_without_rule_engine(self):
        facts = [
            {"rule_id": "DELAY-4H", "text": "Задержка покрывается от 4 часов."},
            {"rule_id": "DELAY-RATE", "text": "Ставка 1 000 ₽ за полный час, максимум 10 000 ₽."},
        ]
        response = {"choices": [{"message": {"content": "При задержке на 4 часа выплата составит 10 000 ₽."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Что будет при задержке на 4 часа?", facts)

    def test_gigachat_cannot_replace_rule_engine_amount_with_limit(self):
        facts = [{"rule_id": "DELAY-RATE", "text": "Ставка 1 000 ₽ за полный час, максимум 10 000 ₽."}]
        result = {"status": "ELIGIBLE", "amount_rub": 4000}
        response = {"choices": [{"message": {"content": "По вашему случаю выплата составит 10 000 ₽."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Сколько выплатят по моему случаю?", facts, result)

    def test_gigachat_does_not_assign_cancellation_to_both_plans(self):
        facts = [
            {"rule_id": "CANCEL-BASIC", "text": "Базовый тариф не покрывает отмену рейса."},
            {"rule_id": "CANCEL-EXTENDED", "text": "Расширенный тариф покрывает отмену рейса."},
        ]
        response = {"choices": [{"message": {"content": "Для отмены рейса по любому из тарифов нужны документы от авиакомпании."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Какие документы нужны при отмене рейса?", facts)

    def test_gigachat_names_both_cancellation_documents(self):
        facts = [
            {"rule_id": "CARRIER-EVIDENCE", "text": "Нужно подтверждение отмены от перевозчика."},
            {"rule_id": "EXPENSE-EVIDENCE", "text": "Нужны документы о невозвратных расходах."},
        ]
        response = {"choices": [{"message": {"content": "Понадобятся документы о невозвратных расходах."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain("Какие документы нужны при отмене рейса?", facts)

    def test_weather_advice_corrects_unconfirmed_delay(self):
        weather = {"city": "Санкт-Петербург", "date": "08.12.2026", "temperature": 1, "wind": 55, "snow": 0, "assessment": "Есть погодные факторы."}
        responses = [
            {"choices": [{"message": {"content": "Ветер до 55 км/ч задержит рейс. Проверьте статус у авиакомпании."}}]},
            {"choices": [{"message": {"content": "Ветер до 55 км/ч может осложнить вылет, но по прогнозу нельзя подтвердить задержку. Проверьте статус у авиакомпании."}}]},
        ]
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", side_effect=responses) as model:
            answer = gigachat_client.explain_weather("Может ли задержаться рейс?", weather)
        self.assertIn("нельзя подтвердить", answer)
        self.assertEqual(model.call_count, 2)

    def test_weather_advice_rejects_snow_when_forecast_has_none(self):
        weather = {"city": "Санкт-Петербург", "date": "08.12.2026", "temperature": 1, "wind": 55, "snow": 0, "assessment": "Есть погодные факторы."}
        response = {"choices": [{"message": {"content": "Ожидается снег и ветер до 55 км/ч."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain_weather("Какая завтра погода?", weather)

    def test_weather_advice_does_not_swap_route_weather(self):
        weather = {"city": "Санкт-Петербург", "date": "08.12.2026", "temperature": 1, "wind": 55, "snow": 0, "assessment": "Есть погодные факторы.", "level": "CAUTION", "origin": {"city": "Екатеринбург", "temperature": -10, "wind": 34, "snow": 0, "level": "LOW"}}
        response = {"choices": [{"message": {"content": "В Екатеринбурге сильный ветер, а в Санкт-Петербурге погода благоприятная. По прогнозу нельзя подтвердить задержку. Проверьте статус у авиакомпании."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            with self.assertRaises(GigaChatError):
                gigachat_client.explain_weather("Из Екатеринбурга в Питер, задержат рейс?", weather)

    def test_gigachat_keeps_requested_list_format(self):
        facts = [{"rule_id": "HELP-SEARCH", "text": "Выберите города и дату."}]
        response = {"choices": [{"message": {"content": "1. Выберите города. 2. Укажите дату."}}]}
        with patch.object(gigachat_client, "access_token", return_value="demo-token"), patch.object(gigachat_client, "request_json", return_value=response):
            answer = gigachat_client.explain("Перечисли шаги: как выбрать билет?", facts)
        self.assertIn("1.", answer)

    def test_delay_documents_do_not_include_cancellation_expenses(self):
        clauses = retrieve_clauses("Какие документы нужны при задержке рейса?")
        rule_ids = {item["rule_id"] for item in clauses}
        self.assertIn("CARRIER-EVIDENCE", rule_ids)
        self.assertNotIn("EXPENSE-EVIDENCE", rule_ids)

    def test_baggage_question_does_not_send_other_coverage_rules(self):
        clauses = retrieve_clauses("Покрывает ли страховка потерю багажа?")
        rule_ids = {item["rule_id"] for item in clauses}
        self.assertIn("BAGGAGE-EXCLUDED", rule_ids)
        self.assertNotIn("DELAY-4H", rule_ids)
        self.assertNotIn("CANCEL-EXTENDED", rule_ids)

    def test_basic_tariff_coverage_question_does_not_retrieve_prices(self):
        clauses = retrieve_clauses("Что покрывает базовый тариф?", "basic")
        rule_ids = {item["rule_id"] for item in clauses}
        self.assertIn("DELAY-4H", rule_ids)
        self.assertIn("CANCEL-BASIC", rule_ids)
        self.assertNotIn("BASIC-PREMIUM", rule_ids)
        self.assertNotIn("CANCEL-EXTENDED", rule_ids)

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.object(server.model_budget, "admit", return_value=True))
        cls.original_database = server.DATABASE
        cls.database = Path(__file__).resolve().parent.parent / "data" / f"test-mvp-{uuid.uuid4()}.sqlite3"
        server.DATABASE = cls.database
        cls.client_context = TestClient(server.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        server.DATABASE = cls.original_database
        cls.database.unlink(missing_ok=True)

    def test_forecast_keeps_source_status(self):
        with patch.object(server, "airport_weather", return_value={"source_status": "NOT_YET_AVAILABLE", "forecast_place": "Аэропорт Якутск (YKS)"}) as weather:
            response = self.client.get("/api/mvp/forecast", params={"flight_id": "S7-3007", "departure_date": "2026-12-25"})
            future = self.client.get("/api/mvp/forecast", params={"flight_id": "S7-3007", "departure_date": "2026-12-24"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source_status"], "NOT_YET_AVAILABLE")
        self.assertEqual(response.json()["forecast_place"], "Аэропорт Якутск (YKS)")
        self.assertEqual(response.json()["flight_data_status"], "SIMULATED")
        self.assertEqual(future.status_code, 200)
        self.assertEqual(weather.call_args.args[0], date(2026, 12, 25))

    def test_forecast_risk_scenarios_are_reproducible_and_explain_the_signal(self):
        expected = {
            "low": "Низкий риск задержки",
            "medium": "Есть риск задержки",
            "high": "Высокий риск задержки",
        }
        for scenario, label in expected.items():
            with self.subTest(scenario=scenario):
                response = self.client.get("/api/forecast", params={
                    "flight_id": "S7-3007",
                    "departure_date": "2026-12-25",
                    "scenario": scenario,
                })
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["risk_label"], label)
                self.assertTrue(result["signal"])
                self.assertTrue(result["recommendation"])

    def test_assistant_compatibility_route_uses_flight_weather_and_calculation_context(self):
        policy = self.client.post("/api/mvp/policies", json={
            "booking_id": f"assistant-context-{uuid.uuid4()}",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "basic",
            "consent": True,
        }).json()
        weather = {
            "source_status": "LIVE",
            "forecast_place": "Аэропорт Якутск (YKS)",
            "forecast_valid_for": "2026-12-25",
            "forecasted_at": "2026-12-13T10:00:00+09:00",
            "risk_level": "MEDIUM",
            "risk_label": "Есть погодные факторы для проверки",
            "signal": "Порывы ветра до 50 км/ч.",
            "recommendation": "Это ориентир, а не статус рейса.",
            "source_url": "https://open-meteo.com/en/docs",
        }
        payload = {
            "question": "Объясни расчёт задержки моего рейса и прогноз погоды",
            "policy_id": policy["policy_id"],
            "event_type": "delay",
            "delay_minutes": 359,
            "carrier_confirmed": True,
            "external_ai_consent": True,
        }
        def fake_agent(question, handlers, history=None, facts=None, claim_result=None, **kwargs):
            knowledge = handlers["search_project_knowledge"]({"query": question})
            forecast = handlers["get_weather_forecast"]({"city": "Якутск", "date": "2026-12-26"})
            answer = "По учебным правилам задержка 5 ч 59 мин даёт 5 000 ₽ при лимите 10 000 ₽. " + forecast["message"] + " Погодный прогноз не подтверждает задержку конкретного рейса. Это не решение страховщика."
            return {"answer": answer, "citations": [*facts, *knowledge.get("citations", []), *forecast.get("citations", [])], "calculation": claim_result, "tool_calls": [{"name": "search_project_knowledge", "arguments": {"query": question}}, {"name": "get_weather_forecast", "arguments": {"city": "Якутск", "date": "2026-12-26"}}], "tool_statuses": [{"name": "get_weather_forecast", "status": forecast["status"], "source_status": forecast["source_status"]}]}

        with patch.object(server, "airport_weather", return_value=weather), patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client.post("/api/assistant", json=payload)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["mode"], "GIGACHAT")
        self.assertIn("docs/mvp-terms.md", result["source"])
        self.assertEqual(result["claim_result"]["amount_rub"], 5000)
        self.assertIn("порывы ветра до 50 км/ч", result["answer"].lower())
        self.assertIn("не подтверждает задержку", result["answer"].lower())
        self.assertIn("TRIP-CONTEXT", str(response.json()["citations"]))
        self.assertIn("WEATHER-STATUS", [item["rule_id"] for item in response.json()["citations"]])
        self.assertIn("S7-3007", str(model.call_args.args[1]["get_trip_context"]({})))

    def test_policy_requires_consent_and_is_idempotent_per_booking(self):
        payload = {
            "booking_id": "demo-booking-123456",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "extended",
            "consent": False,
        }
        self.assertEqual(self.client.post("/api/mvp/policies", json=payload).status_code, 422)
        payload["consent"] = True
        first = self.client.post("/api/mvp/policies", json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["created"])
        self.assertEqual(first.json()["premium_rub"], 790)
        second = self.client.post("/api/mvp/policies", json=payload)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.json()["created"])
        self.assertEqual(first.json()["policy_id"], second.json()["policy_id"])
        payload["plan_id"] = "basic"
        self.assertEqual(self.client.post("/api/mvp/policies", json=payload).status_code, 409)

    def test_claim_preview_uses_versioned_rules_and_citations(self):
        policies = {}
        for plan_id in ("basic", "extended"):
            created = self.client.post("/api/mvp/policies", json={
                "booking_id": f"claim-booking-{plan_id}",
                "flight_id": "S7-3007",
                "departure_date": "2026-12-25",
                "plan_id": plan_id,
                "consent": True,
            })
            self.assertEqual(created.status_code, 200)
            policies[plan_id] = created.json()["policy_id"]

        cases = [
            ("basic", "delay", 3.9, 0, True, False, "BELOW_THRESHOLD", 0, "DELAY-4H"),
            ("basic", "delay", 4, 0, True, False, "ELIGIBLE", 4000, "DELAY-RATE"),
            ("extended", "delay", 12, 0, True, False, "ELIGIBLE", 10000, "DELAY-RATE"),
            ("extended", "delay", 6, 0, False, False, "INSUFFICIENT_EVIDENCE", 0, "CARRIER-EVIDENCE"),
            ("basic", "cancel", 0, 20000, True, True, "NOT_COVERED", 0, "CANCEL-BASIC"),
            ("extended", "cancel", 0, 20000, True, True, "ELIGIBLE", 15000, "CANCEL-EXTENDED"),
            ("extended", "cancel", 0, 1000, True, False, "INSUFFICIENT_EVIDENCE", 0, "EXPENSE-EVIDENCE"),
            ("extended", "baggage", 0, 0, True, False, "NOT_COVERED", 0, "BAGGAGE-EXCLUDED"),
        ]
        for plan_id, event_type, hours, expenses, confirmed, documents, status, amount, rule_id in cases:
            with self.subTest(plan_id=plan_id, event_type=event_type, hours=hours, status=status):
                response = self.client.post("/api/mvp/claims/preview", json={
                    "policy_id": policies[plan_id],
                    "event_type": event_type,
                    "delay_hours": hours,
                    "expenses_rub": expenses,
                    "carrier_confirmed": confirmed,
                    "expense_documents": documents,
                })
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["status"], status)
                self.assertEqual(result["amount_rub"], amount)
                self.assertEqual(result["policy_version"], "mvp-demo-v1")
                self.assertIn(rule_id, [item["rule_id"] for item in result["citations"]])
                self.assertTrue(result["citations"])

    def test_exact_delay_minutes_drive_threshold_and_full_hour_calculation(self):
        policy = self.client.post("/api/mvp/policies", json={
            "booking_id": "minute-boundary-booking",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "basic",
            "consent": True,
        }).json()
        expected = [(239, "BELOW_THRESHOLD", 0), (240, "ELIGIBLE", 4000), (299, "ELIGIBLE", 4000), (300, "ELIGIBLE", 5000), (720, "ELIGIBLE", 10000)]
        for minutes, status, amount in expected:
            with self.subTest(minutes=minutes):
                response = self.client.post("/api/mvp/claims/preview", json={
                    "policy_id": policy["policy_id"],
                    "event_type": "delay",
                    "delay_minutes": minutes,
                    "carrier_confirmed": True,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], status)
                self.assertEqual(response.json()["amount_rub"], amount)
                self.assertEqual(response.json()["assessment"]["delay_minutes"], minutes)
                self.assertEqual(response.json()["source_status"], "SIMULATED")

    def test_claim_submission_persists_exact_delay_minutes(self):
        policy = self.client.post("/api/mvp/policies", json={
            "booking_id": "minute-persist-booking",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "basic",
            "consent": True,
        }).json()
        response = self.client.post("/api/mvp/claims", json={
            "submission_id": "minute-persist-claim-1",
            "policy_id": policy["policy_id"],
            "event_type": "delay",
            "delay_minutes": 240,
            "carrier_confirmed": True,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["delay_minutes"], 240)
        self.assertEqual(response.json()["preview_amount_rub"], 4000)

    def test_claim_submission_is_rechecked_saved_and_idempotent(self):
        policy = self.client.post("/api/mvp/policies", json={
            "booking_id": "claim-submission-booking",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "extended",
            "consent": True,
        }).json()
        payload = {
            "submission_id": "claim-submission-1",
            "policy_id": policy["policy_id"],
            "event_type": "delay",
            "delay_hours": 6,
            "carrier_confirmed": False,
            "comment": "Учебная проверка",
        }
        self.assertEqual(self.client.post("/api/mvp/claims", json=payload).status_code, 422)
        payload["carrier_confirmed"] = True
        first = self.client.post("/api/mvp/claims", json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["created"])
        self.assertEqual(first.json()["preview_amount_rub"], 6000)
        self.assertEqual(first.json()["status"], "RECEIVED")
        claim_id = first.json()["claim_id"]
        stored = self.client.get(f"/api/mvp/claims/{claim_id}")
        self.assertEqual(stored.status_code, 200)
        self.assertEqual(stored.json()["policy_id"], policy["policy_id"])
        second = self.client.post("/api/mvp/claims", json=payload)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.json()["created"])
        self.assertEqual(second.json()["claim_id"], claim_id)
        payload["comment"] = "Другой текст"
        self.assertEqual(self.client.post("/api/mvp/claims", json=payload).status_code, 409)

    def test_forty_reference_events(self):
        policies = {}
        for plan_id in ("basic", "extended"):
            policies[plan_id] = self.client.post("/api/mvp/policies", json={
                "booking_id": f"forty-events-{plan_id}",
                "flight_id": "S7-3007",
                "departure_date": "2026-12-25",
                "plan_id": plan_id,
                "consent": True,
            }).json()["policy_id"]
        path = Path(__file__).parent / "mvp_40_cases.csv"
        with path.open(encoding="utf-8", newline="") as handle:
            cases = list(csv.DictReader(handle))
        self.assertEqual(len(cases), 40)
        for case in cases:
            with self.subTest(case=case["id"]):
                response = self.client.post("/api/mvp/claims/preview", json={
                    "policy_id": policies[case["plan"]],
                    "event_type": case["event"],
                    "delay_hours": float(case["hours"]),
                    "expenses_rub": int(case["expenses"]),
                    "carrier_confirmed": case["carrier"] == "true",
                    "expense_documents": case["documents"] == "true",
                })
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["status"], case["expected_status"])
                self.assertEqual(result["amount_rub"], int(case["expected_amount"]))
                self.assertIn(case["rule_id"], [item["rule_id"] for item in result["citations"]])

    def test_assistant_uses_sources_and_falls_back(self):
        policy = self.client.post("/api/mvp/policies", json={
            "booking_id": "assistant-booking-extended",
            "flight_id": "S7-3007",
            "departure_date": "2026-12-25",
            "plan_id": "extended",
            "consent": True,
        }).json()
        payload = {
            "question": "Покрывает ли полис отмену рейса?",
            "policy_id": policy["policy_id"],
            "event_type": "cancel",
            "carrier_confirmed": False,
            "expense_documents": False,
            "external_ai_consent": False,
        }
        agent_result = {"answer": "Ответ модели", "citations": [], "calculation": None, "tool_calls": []}
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value=agent_result) as model:
            local = self.client.post("/api/mvp/assistant", json=payload)
            self.assertEqual(local.status_code, 200)
            self.assertEqual(local.json()["mode"], "LOCAL")
            self.assertEqual(local.json()["claim_result"]["status"], "INSUFFICIENT_EVIDENCE")
            self.assertTrue(local.json()["citations"])
            model.assert_not_called()

            payload["external_ai_consent"] = True
            remote = self.client.post("/api/mvp/assistant", json=payload)
            self.assertEqual(remote.status_code, 200)
            self.assertEqual(remote.json()["mode"], "GIGACHAT")
            self.assertEqual(remote.json()["answer"], "Ответ модели")
            sent_facts = model.call_args.kwargs["facts"]
            self.assertNotIn(policy["policy_id"], str(sent_facts))

        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=GigaChatError("unavailable")):
            fallback = self.client.post("/api/mvp/assistant", json=payload)
            self.assertEqual(fallback.status_code, 200)
            self.assertEqual(fallback.json()["mode"], "FALLBACK")
            self.assertTrue(fallback.json()["citations"])

        with patch.object(server, "gigachat_configured", return_value=False):
            unknown = self.client.post("/api/mvp/assistant", json={"question": "Зелёный квадрат на странице", "external_ai_consent": True})
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(unknown.json()["citations"], [])
        self.assertIn("помощник",unknown.json()["answer"])

    def test_failed_current_assistant_uses_current_product_help_not_legacy_tariffs(self):
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=GigaChatError("unavailable")):
            response = self.client.post("/api/mvp/assistant", json={
                "question": "Как оформить страховку на билет?",
                "external_ai_consent": True,
            })

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual("FALLBACK", result["mode"])
        self.assertIn("Оплата не проводится", result["answer"])
        rule_ids = {item["rule_id"] for item in result["citations"]}
        self.assertIn("HELP-PURCHASE", rule_ids)
        self.assertIn("HELP-PRODUCT-CHOICE", rule_ids)
        self.assertNotIn("CANCEL-EXTENDED", rule_ids)
        self.assertNotIn("DELAY-4H", rule_ids)

    def test_assistant_status_reports_frozen_runtime_without_requesting_gigachat(self):
        with patch.object(server, "gigachat_configured", return_value=True) as configured:
            response = self.client.get("/api/mvp/assistant/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"gigachat_configured": True, "runtime_version": "v13-agent-tools"})
        configured.assert_called_once_with()

    def test_hotel_receipt_question_uses_insurance_answerer_and_skips_web_search(self):
        history = [
            {"role": "user", "content": "Мой рейс задержали больше чем на четыре часа."},
            {"role": "assistant", "content": "Для выплаты нужно подтверждение перевозчика."},
        ]
        with patch.object(server, "search_official") as web, patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value={"answer": "Условия не уточняют, нужен ли именно чек за гостиницу.", "citations": [], "calculation": None, "tool_calls": []}) as insurance_model, patch.object(server, "gigachat_explain_general") as general_model:
            response = self.client.post("/api/mvp/assistant", json={
                "question": "А чек за гостиницу нужен?",
                "history": history,
                "external_ai_consent": True,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "GIGACHAT")
        web.assert_not_called()
        insurance_model.assert_called_once()
        self.assertIn("search_project_knowledge", insurance_model.call_args.args[1])
        general_model.assert_not_called()

    def test_short_threshold_followup_uses_dialogue_context_and_current_product_facts(self):
        history = [
            {"role": "user", "content": "Задержка была ровно 4 часа."},
            {"role": "assistant", "content": "Порог начинается от 4 часов включительно."},
        ]
        answer = "Для Евроинса порог от 240 минут включительно достигнут, для Альфы нужно строго больше 240 минут. Это только проверка порога, остальные условия выплаты не проверены."
        agent_result = {"answer": answer, "citations": [], "calculation": None, "tool_calls": []}
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value=agent_result) as agent_model, patch.object(server, "gigachat_explain_general") as general_model:
            response = self.client.post("/api/mvp/assistant", json={
                "question": "То есть ровно четыре подходит? Ответь по нашему разговору.",
                "history": history,
                "external_ai_consent": True,
            })

        self.assertEqual(response.status_code, 200)
        self.assertEqual("GIGACHAT", response.json()["mode"])
        self.assertIn("ALFA-SR-DELAY", {item["rule_id"] for item in agent_model.call_args.kwargs["facts"]})
        self.assertIn("EVRO-SR-DELAY", {item["rule_id"] for item in agent_model.call_args.kwargs["facts"]})
        general_model.assert_not_called()

    def test_assistant_preserves_fallback_mode_from_tool_agent(self):
        result = {"answer": "Проверенные данные недоступны.", "mode": "FALLBACK", "citations": [], "calculation": None, "tool_calls": []}
        with patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value=result):
            response = self.client.post("/api/mvp/assistant", json={
                "question": "Какие пороги задержки у карточек?",
                "external_ai_consent": True,
            })

        self.assertEqual("FALLBACK", response.json()["mode"])

    def test_past_cancellation_question_is_not_routed_to_live_status_lookup(self):
        with patch.object(server, "search_official") as web, patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", return_value={"answer": "Базовый тариф не покрывает отмену.", "citations": [], "calculation": None, "tool_calls": []}) as insurance_model:
            response = self.client.post("/api/mvp/assistant", json={
                "question": "Мой рейс отменили. Какие документы нужны? Базовый тариф же тоже выплатит?",
                "external_ai_consent": True,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "GIGACHAT")
        web.assert_not_called()
        insurance_model.assert_called_once()

    def test_assistant_explains_four_hour_boundary_without_inventing_amount(self):
        response = self.client.post("/api/mvp/assistant", json={"question": "Что будет при задержке ровно на 4 часа?"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("достигают порога Евроинса", response.json()["answer"])
        self.assertIn("не порога Альфы", response.json()["answer"])
        below = self.client.post("/api/mvp/assistant", json={"question": "Что будет при задержке на 3 часа?"})
        self.assertIn("порог ни одной", below.json()["answer"])

    def test_assistant_does_not_invent_current_flight_delay_cause(self):
        def fake_agent(question, handlers, **kwargs):
            found = handlers["search_official_information"]({"query": question})
            return {"answer": "Не удалось найти актуальное подтверждение причины в официальных источниках. Проверьте табло аэропорта или сообщения авиакомпании.", "citations": found.get("citations", []), "calculation": None, "tool_calls": [{"name": "search_official_information", "arguments": {"query": question}}], "tool_statuses": [{"name": "search_official_information", "status": found["status"], "source_status": found["source_status"]}]}

        with patch.object(server, "search_official", return_value=[]), patch.object(product_api, "search_official", return_value=[]), patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client.post("/api/mvp/assistant", json={"question": "Какая причина задержки рейса в Сочи сегодня?", "external_ai_consent": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source_status"], "UNAVAILABLE")
        self.assertIn("не удалось найти актуальное подтверждение", response.json()["answer"].lower())
        model.assert_called_once()

    def test_assistant_does_not_invent_specific_flight_status(self):
        def fake_agent(question, handlers, **kwargs):
            found = handlers["search_official_information"]({"query": question})
            return {"answer": "Не удалось подтвердить актуальный статус. Проверьте табло аэропорта или сообщение перевозчика.", "citations": found.get("citations", []), "calculation": None, "tool_calls": [{"name": "search_official_information", "arguments": {"query": question}}], "tool_statuses": [{"name": "search_official_information", "status": found["status"], "source_status": found["source_status"]}]}

        with patch.object(server, "search_official", return_value=[]), patch.object(product_api, "search_official", return_value=[]), patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client.post("/api/mvp/assistant", json={"question": "Какой статус рейса DP 404 сегодня?", "external_ai_consent": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["source_status"], "UNAVAILABLE")
        self.assertIn("не удалось", response.json()["answer"].lower())
        model.assert_called_once()

    def test_assistant_explains_basic_tariff_coverage(self):
        with patch.object(server, "gigachat_configured", return_value=False):
            response = self.client.post("/api/mvp/assistant", json={"question": "Что покрывает базовый тариф?"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("задержку от 4 часов", response.json()["answer"])
        self.assertNotIn("390", response.json()["answer"])

    def test_assistant_receives_current_weather_status(self):
        place = {"name": "Якутск", "latitude": 62.03, "longitude": 129.73}
        daily = {"daily": {"time": ["2026-12-26"], "temperature_2m_min": [-31], "wind_gusts_10m_max": [54], "snowfall_sum": [1.5]}}

        def fake_agent(question, handlers, **kwargs):
            result = handlers["get_weather_forecast"]({"city": "Якутск", "date": "2026-12-26"})
            return {"answer": result["message"], "citations": result.get("citations", []), "calculation": None, "tool_calls": [{"name": "get_weather_forecast", "arguments": {"city": "Якутск", "date": "2026-12-26"}}], "tool_statuses": [{"name": "get_weather_forecast", "status": result["status"], "source_status": result["source_status"]}]}

        with patch.object(product_api, "resolve_question_city", return_value=place), patch.object(product_api, "fetch_json", return_value=daily), patch.object(server, "gigachat_configured", return_value=True), patch.object(server, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client.post("/api/mvp/assistant", json={"question": "Будет ли задержка из-за мороза 26 декабря?", "external_ai_consent": True})
        self.assertEqual(response.json()["mode"], "GIGACHAT")
        self.assertIn("WEATHER-FORECAST", [item["rule_id"] for item in response.json()["citations"]])
        self.assertEqual(response.json()["tool_calls"][0]["arguments"]["date"], "2026-12-26")
        self.assertEqual(response.json()["tool_statuses"][0]["source_status"], "LIVE")
        self.assertEqual(response.json()["flight_data_status"], "SIMULATED")

    def test_assistant_weather_uses_requested_date_and_never_claims_flight_status(self):
        weather = mvp_weather.unavailable("NOT_YET_AVAILABLE", date(2026, 12, 18), "2026-12-09T10:00:00+09:00")
        with patch.object(server, "airport_weather", return_value=weather) as lookup, patch.object(server, "gigachat_configured", return_value=False):
            response = self.client.post("/api/mvp/assistant", json={"question": "Какая погода ожидается 18 декабря в Якутске?"})
        self.assertEqual(lookup.call_args.args[0], date(2026, 12, 18))
        self.assertEqual(response.json()["flight_data_status"], "SIMULATED")
        self.assertNotIn("рейс задержан", response.json()["answer"].lower())

    def test_weather_window_and_severe_conditions(self):
        arrival = date(2026, 12, 26)
        with patch.object(mvp_weather, "fetch_open_meteo") as fetch:
            later = mvp_weather.airport_weather(arrival, today=date(2026, 12, 7))
            self.assertEqual(later["source_status"], "NOT_YET_AVAILABLE")
            fetch.assert_not_called()
            fetch.return_value = {"hourly": {
                "time": ["2026-12-26T03:00", "2026-12-26T04:00"],
                "temperature_2m": [-37, -36],
                "wind_gusts_10m": [25, 30],
                "visibility": [1200, 900],
                "snowfall": [0, 0],
            }}
            current = mvp_weather.airport_weather(arrival, today=date(2026, 12, 20))
            self.assertEqual(current["source_status"], "LIVE")
            past = mvp_weather.airport_weather(arrival, today=date(2026, 12, 27))
            self.assertEqual(past["source_status"], "UNAVAILABLE")
            self.assertIn("прошедшую дату", past["recommendation"])
            self.assertEqual(current["risk_level"], "HIGH")
            self.assertNotIn("%", current["signal"] + current["recommendation"])


if __name__ == "__main__":
    unittest.main()
