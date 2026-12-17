import unittest
import sqlite3
from contextlib import contextmanager
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from backend import product_api, server
from backend.gigachat_client import explain_calculation
from backend.product_rules import evaluate_product_claim, product_facts

try:
    from fastapi.testclient import TestClient
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient


def claim(product_id, minutes, **overrides):
    values = {
        "event_type": "delay",
        "mode": "DEMO",
        "delay_minutes": minutes,
        "flight_type": "regular",
        "cause": "weather",
        "carrier_proof": True,
        "original_ticket": True,
        "boarding_pass": True,
        "registration": True,
        "passenger_late": False,
        "risk_included": True,
        "period_ok": True,
        "territory_ok": True,
        "previous_payout_paid": False,
        "purchase_location_ok": True,
        "exclusion_present": False,
    }
    values.update(overrides)
    return evaluate_product_claim(product_id, values)


class ProductRulesTest(unittest.TestCase):
    def test_alfa_threshold_is_strict_and_keeps_minutes(self):
        threshold = claim("ALFA-SR", 240)
        self.assertEqual((threshold["status"], threshold["amount_rub"], threshold["currency"], threshold["assessment"]["threshold_not_met"]), ("DENY", 0, "RUB", True))
        result = claim("ALFA-SR", 241)
        self.assertEqual((result["status"], result["amount_rub"], result["duration"]), ("APPROVE_CONDITIONAL", 1250, "4 ч 1 мин"))

    def test_alfa_calculation_and_cap_match_card_formula(self):
        self.assertEqual(claim("ALFA-SR", 359)["amount_rub"], 2500)
        self.assertEqual(claim("ALFA-SR", 360)["amount_rub"], 3750)
        capped = claim("ALFA-SR", 900)
        self.assertEqual((capped["amount_rub"], capped["limit"], capped["currency"]), (15000, 15000, "RUB"))

    def test_evroins_threshold_fixed_euro_amount_and_single_total_limit(self):
        self.assertEqual(claim("EVRO-SR", 239)["status"], "DENY")
        result = claim("EVRO-SR", 240)
        self.assertEqual((result["status"], result["amount"], result["currency"], result["amount_rub"], result["limit"], result["limit_currency"]), ("APPROVE_CONDITIONAL", 50, "EUR", None, 50, "EUR"))
        exhausted = claim("EVRO-SR", 240, previous_payout_paid=True)
        self.assertEqual((exhausted["status"], exhausted["amount"], exhausted["currency"], exhausted["assessment"]["limit_exhausted"]), ("DENY", 0, "EUR", True))
        missing = claim("EVRO-SR", 240, territory_ok=None, previous_payout_paid=None)
        self.assertEqual(missing["status"], "NEED_INFO")
        self.assertCountEqual(missing["missing_fields"], ["territory_ok", "previous_payout_paid"])

    def test_missing_evidence_needs_information_instead_of_denial(self):
        result = claim("ALFA-SR", 360, carrier_proof=None)
        self.assertEqual(result["status"], "NEED_INFO")
        self.assertIsNone(result["amount"])
        self.assertIsNone(result["currency"])
        self.assertIsNone(result["amount_rub"])
        self.assertIn("carrier_proof", result["missing_fields"])
        self.assertNotEqual(result["status"], "DENY")
        false_confirmation = claim("ALFA-SR", 360, carrier_proof=False)
        self.assertEqual(false_confirmation["status"], "NEED_INFO")
        self.assertIsNone(false_confirmation["amount_rub"])

    def test_evroins_missing_condition_steps_match_unconfirmed_inputs(self):
        cases = (
            (True, True, None, ["информация о предыдущей выплате по общему лимиту"]),
            (True, None, False, ["соответствие территории полиса"]),
            (True, None, None, ["соответствие территории полиса", "информация о предыдущей выплате по общему лимиту"]),
            (False, True, False, ["подтверждение перевозчика"]),
            (False, True, None, ["подтверждение перевозчика", "информация о предыдущей выплате по общему лимиту"]),
            (False, None, False, ["подтверждение перевозчика", "соответствие территории полиса"]),
            (False, None, None, ["подтверждение перевозчика", "соответствие территории полиса", "информация о предыдущей выплате по общему лимиту"]),
        )
        all_labels = {"подтверждение перевозчика", "соответствие территории полиса", "информация о предыдущей выплате по общему лимиту"}
        for proof, territory, previous, expected_labels in cases:
            with self.subTest(proof=proof, territory=territory, previous=previous):
                result = claim("EVRO-SR", 240, carrier_proof=proof, territory_ok=territory, previous_payout_paid=previous)
                self.assertEqual(result["status"], "NEED_INFO")
                self.assertIsNone(result["amount"])
                self.assertCountEqual(result["missing_labels"], expected_labels)
                steps = " ".join(result["steps"])
                for label in expected_labels:
                    self.assertIn(label, steps)
                for label in all_labels.difference(expected_labels):
                    self.assertNotIn(label, steps)
                if proof:
                    self.assertNotIn("перевозчика", steps)

    def test_preliminary_amount_uses_the_payout_calculator_input_contract(self):
        result = evaluate_product_claim("ALFA-SR", {
            "delay_minutes": 360,
            "carrier_confirmation": True,
            "version_confirmed": True,
        })
        self.assertEqual((result["status"], result["amount_rub"], result["duration"]), ("APPROVE_CONDITIONAL", 3750, "6 ч"))
        self.assertEqual(result["steps"], [
            "Задержка: 6 ч (360 минут), полных часов: 6.",
            "Оплачиваемые часы: min(12, 6 − 3) = 3.",
            "Расчёт: 3 × 1 250 ₽ = 3 750 ₽."
        ])
        missing_confirmation = evaluate_product_claim("ALFA-SR", {
            "delay_minutes": 360,
            "carrier_confirmation": False,
            "version_confirmed": True,
        })
        self.assertEqual(missing_confirmation["status"], "NEED_INFO")
        self.assertIn("подтверждение перевозчика", " ".join(missing_confirmation["steps"]))

    def test_arrival_only_delay_is_denied(self):
        result = claim("ALFA-SR", 359, arrival_only=True)
        self.assertEqual((result["status"], result["amount_rub"]), ("DENY", 0))
        self.assertIn("только по времени прибытия", result["explanation"])

    def test_unknown_policy_version_requires_manual_review(self):
        result = product_api.evaluate_policy_product(
            {"product_id": "ALFA-SR", "model_id": "older-model", "rules_version": "older-rules"},
            {"delay_minutes": 359},
        )
        self.assertEqual(result["status"], "MANUAL_REVIEW")
        self.assertIsNone(result["amount_rub"])

    def test_real_claim_and_unsupported_event_are_not_automatically_decided(self):
        self.assertEqual(claim("ALFA-SR", 600, mode="REAL")["status"], "MANUAL_REVIEW")
        self.assertEqual(claim("EVRO-SR", 600, event_type="cancel")["status"], "MANUAL_REVIEW")

    def test_product_facts_mark_unconfirmed_terms(self):
        alfa = " ".join(item["text"] for item in product_facts("ALFA-SR"))
        euro = " ".join(item["text"] for item in product_facts("EVRO-SR"))
        self.assertIn("не являются действующими условиями договора", alfa)
        self.assertNotIn("50 €", alfa)
        self.assertIn("50 €", euro)
        self.assertIn("428,66 ₽", euro)
        self.assertIn("территории", euro.lower())
        self.assertNotIn("строго больше 240 минут", euro)
        self.assertIn("учебн", euro.lower())
        self.assertIn("перевод в рубли не выполняется", euro.lower())


class ProductApiTest(unittest.TestCase):
    def test_assistant_answers_for_current_named_product_even_with_other_saved_policy(self):
        response = self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"product_id": "EVRO-SR"})
        self.assertEqual(200, response.status_code)
        history = []
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", side_effect=product_api.GigaChatError("Test outage")):
            for name, product, amount, currency in (("Альфа", "ALFA-SR", 0, "RUB"), ("Евроинс", "EVRO-SR", 50, "EUR"), ("Альфа", "ALFA-SR", 0, "RUB")):
                question = f"Сколько составит выплата по страховке {name} при задержке рейса ровно на 4 часа, если все остальные условия выполнены?"
                result = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": question, "history": history})
                self.assertEqual(200, result.status_code)
                data = result.json()
                calculation = data["calculation"]
                self.assertEqual((product, amount, currency), (calculation["product_id"], calculation["amount"], calculation["currency"]))
                self.assertIn(f"{amount} {'€' if currency == 'EUR' else '₽'}", data["answer"])
                self.assertNotIn("не хватает данных", data["answer"])
                self.assertEqual("FALLBACK", data["mode"])
                history.extend([{"role": "user", "content": question}, {"role": "assistant", "content": data["answer"]}])
        with product_api.database() as connection:
            policy = connection.execute("SELECT product_id FROM product_policies WHERE trip_id=?", (self.trip_id,)).fetchone()
        self.assertEqual("EVRO-SR", policy["product_id"])

    def test_widget_weather_is_shared_with_personal_assistant_only(self):
        forecast = {"status": "LIVE", "source": "Open-Meteo", "demo": False, "risk_level": "HIGH", "title": "HIGH", "message": "Видимость 380 м", "recommendation": "Сравните страховки", "notice": "Не вероятность задержки", "airports": [{"airport": "Хибины", "role": "Прилёт", "metrics": {"visibility": 380}, "risk_factors": [{"key": "visibility", "text": "низкая видимость 0,38 км"}]}]}
        with product_api.database() as connection:
            connection.execute("UPDATE trips SET destination=?,flight_number=?,departure_at=?,arrival_at=?,destination_airport=? WHERE id=?", ("Апатиты", "SU 1346", "2026-12-21T12:00:00+03:00", "2026-12-21T14:00:00+03:00", "Хибины", self.trip_id))
        with patch.object(product_api, "flight_weather_advice", return_value=forecast) as weather, patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "Пояснение", "mode": "GIGACHAT"}) as agent:
            widget = self.client.get(f"/api/v2/trips/{self.trip_id}/weather")
            self.assertEqual("HIGH", widget.json()["risk_level"])
            for question in ("Почему страховка полезна для моей поездки?", "Какие конкретно погодные условия моего рейса повлияли на рекомендацию страховки?"):
                response = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": question})
                self.assertEqual(200, response.status_code)
                facts = agent.call_args.kwargs["facts"]
                fact = next(item for item in facts if item.get("rule_id") == "SELECTED-FLIGHT-WEATHER")
                self.assertEqual("низкая видимость 380 м", fact["weather_factors"][0]["description"])
            self.assertEqual(1, weather.call_count)
            self.assertEqual("2026-12-21T14:00:00+03:00", weather.call_args.args[0]["arrival_at"])
            self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": "Почему полезна страховка?"})
            self.assertFalse(any(item.get("rule_id") == "SELECTED-FLIGHT-WEATHER" for item in agent.call_args.kwargs["facts"]))
            with patch.object(product_api, "gigachat_explain_with_tools", side_effect=product_api.GigaChatError("Test outage")):
                result = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": "Почему страховка полезна для моей поездки?"}).json()
            self.assertIn("380 м", result["answer"])
            self.assertIn("Хибины", result["answer"])
            self.assertIn("не подтверждает задержку", result["answer"])

    def setUp(self):
        self.old_database = product_api.DATABASE
        self.database = Path(__file__).parent.parent / "data" / f"test-products-{uuid.uuid4()}.sqlite3"
        product_api.DATABASE = self.database
        product_api.initialize_database()
        self.context = TestClient(server.app)
        self.client = self.context.__enter__()
        self.headers = {"X-Requested-With": "XMLHttpRequest"}
        self.client.post("/api/v2/auth/register", headers=self.headers, json={"login": "policy-test", "password": "long-password-123", "agreement_accepted": True})
        places = [
            {"id": 71, "name": "Москва", "country_code": "RU", "latitude": 55.75, "longitude": 37.61},
            {"id": 72, "name": "Казань", "country_code": "RU", "latitude": 55.78, "longitude": 49.12},
        ]
        self.place_patch = patch.object(product_api, "resolve_place", side_effect=lambda place_id: places[place_id - 71])
        self.place_patch.start()
        trip = self.client.post("/api/v2/trips", headers=self.headers, json={
            "origin_id": 71,
            "destination_id": 72,
            "departure_date": (date.today() + timedelta(days=10)).isoformat(),
            "flight_number": "SU1234",
        })
        self.trip_id = trip.json()["id"]

    def tearDown(self):
        self.place_patch.stop()
        self.context.__exit__(None, None, None)
        product_api.DATABASE = self.old_database
        self.database.unlink(missing_ok=True)

    def test_logout_clears_session_and_can_be_repeated(self):
        self.assertEqual(self.client.get('/api/v2/auth/me').status_code, 200)
        self.assertEqual(self.client.post('/api/v2/auth/logout', headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get('/api/v2/auth/me').status_code, 401)
        self.assertEqual(self.client.post('/api/v2/auth/logout', headers=self.headers).status_code, 200)

    def test_trip_list_works_readonly_without_external_services(self):
        with product_api.database() as connection:
            connection.execute('UPDATE trips SET checkout_completed=1,ticket_price_estimate_rub=NULL,flight_source=?,arrival_at=NULL WHERE id=?', ('YANDEX_RASP', self.trip_id))
        original_database = product_api.database

        @contextmanager
        def readonly_database():
            with original_database() as connection:
                connection.execute('PRAGMA query_only=ON')
                yield connection

        with patch.object(product_api, 'database', readonly_database), patch.object(product_api, 'fetch_json', side_effect=AssertionError('Unexpected external request')), patch.object(product_api.rasp, 'search', side_effect=AssertionError('Unexpected schedule request')):
            response = self.client.get('/api/v2/trips')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['trips'][0]['id'], self.trip_id)
        self.assertGreater(response.json()['trips'][0]['ticket_price_estimate_rub'], 0)
        with product_api.database() as connection:
            self.assertIsNone(connection.execute('SELECT ticket_price_estimate_rub FROM trips WHERE id=?', (self.trip_id,)).fetchone()[0])

    def test_checkout_is_idempotent_and_preserves_completed_product(self):
        path = f"/api/v2/trips/{self.trip_id}/checkout"
        first = self.client.post(path, headers=self.headers, json={"product_id": "ALFA-SR"})
        self.assertEqual(first.status_code, 200)
        second = self.client.post(path, headers=self.headers, json={"product_id": "ALFA-SR"})
        self.assertEqual(second.json()["policy"]["id"], first.json()["policy"]["id"])
        self.assertEqual(self.client.post(path, headers=self.headers, json={"product_id": "EVRO-SR"}).status_code, 409)
        self.assertEqual(self.client.post(path, headers=self.headers, json={"product_id": None}).status_code, 409)

    def test_checkout_recovers_legacy_partial_purchase(self):
        self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"product_id": "ALFA-SR"})
        result = self.client.post(f"/api/v2/trips/{self.trip_id}/checkout", headers=self.headers, json={"product_id": "EVRO-SR"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["policy"]["product_id"], "EVRO-SR")
        self.assertTrue(result.json()["checkout_completed"])

    def test_checkout_rolls_back_policy_on_completion_failure(self):
        with product_api.database() as connection:
            connection.execute("CREATE TRIGGER reject_complete BEFORE UPDATE OF checkout_completed ON trips BEGIN SELECT RAISE(FAIL, 'test completion failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.client.post(f"/api/v2/trips/{self.trip_id}/checkout", headers=self.headers, json={"product_id": "ALFA-SR"})
        with product_api.database() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM product_policies WHERE trip_id=?", (self.trip_id,)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT checkout_completed FROM trips WHERE id=?", (self.trip_id,)).fetchone()[0], 0)

    def test_checkout_without_insurance_removes_partial_policy(self):
        self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"product_id": "ALFA-SR"})
        result = self.client.post(f"/api/v2/trips/{self.trip_id}/checkout", headers=self.headers, json={"product_id": None})
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(result.json()["policy"])

    def test_purchase_uses_product_version_and_preview_uses_same_calculator(self):
        purchased = self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"product_id": "ALFA-SR"})
        self.assertEqual(purchased.status_code, 200)
        policy = purchased.json()
        self.assertEqual((policy["product_id"], policy["model_id"], policy["rules_version"], policy["price_rub"]), ("ALFA-SR", "demo-v1", "2026-11-26", 133.3))
        repeated = self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"product_id": "ALFA-SR"})
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["id"], policy["id"])
        self.assertFalse(repeated.json()["created"])
        self.assertEqual(repeated.json()["rules_version"], "2026-11-26")
        values = {
            "event_type": "delay", "delay_minutes": 359, "flight_type": "regular", "cause": "weather",
            "carrier_proof": True, "original_ticket": True, "boarding_pass": True, "registration": True,
            "passenger_late": False, "risk_included": True, "period_ok": True, "territory_ok": True,
            "purchase_location_ok": True, "exclusion_present": False,
        }
        preview = self.client.post(f"/api/v2/policies/{policy['id']}/claim-preview", headers=self.headers, json=values)
        self.assertEqual((preview.json()["status"], preview.json()["amount_rub"], preview.json()["duration"]), ("APPROVE_CONDITIONAL", 2500, "5 ч 59 мин"))
        arrival_only = self.client.post(f"/api/v2/policies/{policy['id']}/claim-preview", headers=self.headers, json={**values, "arrival_only": True})
        self.assertEqual((arrival_only.json()["status"], arrival_only.json()["amount_rub"]), ("DENY", 0))
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "По демо-формуле задержка составила 5 ч 59 мин, предварительная сумма — 2 500 ₽ при пределе 15 000 ₽. Это учебный расчёт, решение реального страховщика не принято.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": "Объясни результат расчёта", "claim_request": values})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["mode"], "GIGACHAT")
        self.assertEqual(answer.json()["calculation"]["amount_rub"], 2500)
        self.assertEqual(model.call_args.kwargs["claim_result"]["amount_rub"], 2500)
        self.assertEqual(model.call_args.kwargs["claim_result"]["currency"], "RUB")
        blocked_claim = self.client.post(f"/api/v2/policies/{policy['id']}/claims", headers=self.headers, json={**values, "submission_id": "demo-submit-123456"})
        self.assertEqual(blocked_claim.status_code, 409)

    def test_selected_evro_product_controls_price_calculation_and_chat_context(self):
        trip = self.client.post("/api/v2/trips", headers=self.headers, json={
            "origin_id": 71,
            "destination_id": 72,
            "departure_date": (date.today() + timedelta(days=11)).isoformat(),
            "flight_number": "SU4321",
        }).json()
        purchased = self.client.post(f"/api/v2/trips/{trip['id']}/policy", headers=self.headers, json={"product_id": "EVRO-SR"})
        self.assertEqual(purchased.status_code, 200)
        policy = purchased.json()
        self.assertEqual((policy["product_id"], policy["price_rub"], policy["product"]["currency"], policy["product"]["fixed_amount"], policy["product"]["limit"]), ("EVRO-SR", 428.66, "EUR", 50.0, 50.0))
        values = {
            "event_type": "delay", "delay_minutes": 240, "flight_type": "regular", "cause": "weather",
            "carrier_proof": True, "original_ticket": True, "boarding_pass": True, "registration": True,
            "passenger_late": False, "risk_included": True, "period_ok": True, "territory_ok": True,
            "previous_payout_paid": False, "purchase_location_ok": True, "exclusion_present": False,
        }
        preview = self.client.post(f"/api/v2/policies/{policy['id']}/claim-preview", headers=self.headers, json=values)
        self.assertEqual((preview.json()["status"], preview.json()["amount"], preview.json()["currency"], preview.json()["amount_rub"], preview.json()["limit"], preview.json()["limit_currency"]), ("APPROVE_CONDITIONAL", 50, "EUR", None, 50, "EUR"))
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "По демо-модели случай соответствует учебным условиям: задержка составила 4 ч, предварительная сумма — 50 €. Общий лимит модели — 50 €. Это учебный расчёт, решение страховщика не принято.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": trip["id"], "question": "Объясни результат расчёта Евроинс", "claim_request": values})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["mode"], "GIGACHAT")
        self.assertEqual((answer.json()["calculation"]["amount"], answer.json()["calculation"]["currency"], answer.json()["calculation"]["limit_currency"]), (50, "EUR", "EUR"))
        self.assertEqual(model.call_args.kwargs["claim_result"]["currency"], "EUR")
        self.assertEqual(model.call_args.kwargs["claim_result"]["amount_rub"], None)

        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", side_effect=lambda question, handlers, **kwargs: {"answer": "По карточке Евроинс выплата в демо составляет 50 € от 240 минут, если подходят территория и остальные условия.", "citations": handlers["search_project_knowledge"]({"query": question}).get("citations", []), "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": trip["id"], "question": "Что предусматривает мой полис?"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["mode"], "GIGACHAT")
        fact_text = " ".join(item["text"] for item in answer.json()["citations"])
        self.assertIn("50 €", fact_text)
        self.assertIn("428,66 ₽", fact_text)
        self.assertNotIn("Строго больше 240 минут", fact_text)

    def test_legacy_calculation_is_passed_to_gigachat_without_changing_minutes_or_limits(self):
        basic = self.client.post(f"/api/v2/trips/{self.trip_id}/policy", headers=self.headers, json={"plan_id": "basic"}).json()
        d11 = {"event_type": "delay", "delay_minutes": 359, "carrier_confirmed": True}
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "По расчёту программы задержка составила 5 ч 59 мин, предварительная сумма — 5 000 ₽.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": "Объясни расчёт", "claim_request": d11})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["calculation"]["amount_rub"], 5000)
        self.assertEqual(model.call_args.kwargs["claim_result"]["assessment"]["delay_minutes"], 359)

        d10 = {"event_type": "delay", "delay_minutes": 270, "carrier_confirmed": True}
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "По расчёту программы задержка составила 4 ч 30 мин, предварительная сумма — 4 000 ₽.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": self.trip_id, "question": "Объясни расчёт", "claim_request": d10})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["calculation"]["amount_rub"], 4000)
        self.assertEqual(model.call_args.kwargs["claim_result"]["assessment"]["delay_minutes"], 270)

        second_trip = self.client.post("/api/v2/trips", headers=self.headers, json={
            "origin_id": 71,
            "destination_id": 72,
            "departure_date": (date.today() + timedelta(days=12)).isoformat(),
            "flight_number": "SU5678",
        }).json()["id"]
        self.client.post(f"/api/v2/trips/{second_trip}/policy", headers=self.headers, json={"plan_id": "extended"})
        cancellation = {"event_type": "cancel", "expenses_rub": 20000, "carrier_confirmed": True, "expense_documents": True}
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "По расчёту программы сумма ограничена лимитом 15 000 ₽.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client.post("/api/v2/assistant", headers=self.headers, json={"trip_id": second_trip, "question": "Объясни расчёт отмены", "claim_request": cancellation})
        self.assertEqual(answer.status_code, 200)
        calculation = answer.json()["calculation"]
        self.assertEqual(calculation["amount_rub"], 15000)
        self.assertEqual(calculation["assessment"]["expenses_rub"], 20000)
        self.assertEqual(model.call_args.kwargs["claim_result"]["amount_rub"], 15000)


class CalculationExplanationTest(unittest.TestCase):
    def test_model_answer_must_keep_amount_limit_and_exact_time(self):
        result = claim("ALFA-SR", 359)
        answer = "По демо-формуле задержка составила 5 ч 59 мин, предварительная сумма — 2 500 ₽ при пределе 15 000 ₽. Это учебный расчёт, решение реального страховщика не принято."
        with patch("backend.gigachat_client.explain_general", return_value=answer):
            self.assertEqual(explain_calculation("Объясни расчёт", product_facts("ALFA-SR"), result), answer)
        rounded = answer.replace("5 ч 59 мин", "6 ч")
        with patch("backend.gigachat_client.explain_general", return_value=rounded):
            with self.assertRaises(Exception):
                explain_calculation("Объясни расчёт", product_facts("ALFA-SR"), result)

    def test_evroins_explanation_must_preserve_euro_amount_limit_and_conditions(self):
        result = claim("EVRO-SR", 240)
        answer = "По демо-модели случай соответствует учебным условиям: задержка составила 4 ч, предварительная сумма — 50 €. Общий лимит модели — 50 €. Это учебный расчёт, решение страховщика не принято."
        with patch("backend.gigachat_client.explain_general", return_value=answer):
            self.assertEqual(explain_calculation("Объясни расчёт", product_facts("EVRO-SR"), result), answer)
        wrong_currency = answer.replace("50 €", "50 ₽")
        with patch("backend.gigachat_client.explain_general", return_value=wrong_currency):
            with self.assertRaises(Exception):
                explain_calculation("Объясни расчёт", product_facts("EVRO-SR"), result)


if __name__ == "__main__":
    unittest.main()
