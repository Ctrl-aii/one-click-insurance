import unittest
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

try:
    from fastapi.testclient import TestClient
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient

from backend import product_api, server


class ProductApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_database = product_api.DATABASE
        cls.database = Path(__file__).parent.parent / "data" / f"test-product-{uuid.uuid4()}.sqlite3"
        product_api.DATABASE = cls.database
        cls.client_a_context = TestClient(server.app)
        cls.client_a = cls.client_a_context.__enter__()
        cls.client_b_context = TestClient(server.app)
        cls.client_b = cls.client_b_context.__enter__()
        cls.headers = {"X-Requested-With": "XMLHttpRequest"}

    @classmethod
    def tearDownClass(cls):
        cls.client_a_context.__exit__(None, None, None)
        cls.client_b_context.__exit__(None, None, None)
        product_api.DATABASE = cls.original_database
        cls.database.unlink(missing_ok=True)

    def test_accounts_trips_and_policies_are_isolated(self):
        self.assertEqual(self.client_a.get("/api/v2/trips").status_code, 401)
        first = self.client_a.post("/api/v2/auth/register", headers=self.headers, json={"login": "first-user", "password": "long-password-123", "agreement_accepted": True})
        self.assertEqual(first.status_code, 200)
        second = self.client_b.post("/api/v2/auth/register", headers=self.headers, json={"login": "second-user", "password": "another-password-123", "agreement_accepted": True})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self.client_a.get("/api/v2/auth/me").json()["login"], "first-user")
        self.assertEqual(self.client_a.post("/api/v2/trips", json={}).status_code, 403)

        places = [
            {"id": 1, "name": "Москва", "country_code": "RU", "latitude": 55.75, "longitude": 37.61},
            {"id": 2, "name": "Казань", "country_code": "RU", "latitude": 55.78, "longitude": 49.12},
        ]
        def timetable(origin, destination, day):
            return [dict(number="SU1234", departure=f"{day}T08:00:00+03:00", arrival=f"{day}T10:00:00+03:00",
                         origin_airport="Шереметьево", destination_airport="Казань", carrier="Учебный перевозчик")]
        with patch.object(product_api, "resolve_place", side_effect=lambda place_id: places[place_id - 1]), \
             patch.object(product_api.rasp, "configured", return_value=True), patch.object(product_api.rasp, "search", side_effect=timetable):
            trip_response = self.client_a.post("/api/v2/trips", headers=self.headers, json={
                "origin_id": 1, "destination_id": 2,
                "departure_date": (date.today() + timedelta(days=20)).isoformat(),
                "flight_number": "SU1234",
            })
        self.assertEqual(trip_response.status_code, 200)
        trip_id = trip_response.json()["id"]
        self.assertEqual(len(self.client_a.get("/api/v2/trips").json()["trips"]), 1)
        self.assertEqual(len(self.client_b.get("/api/v2/trips").json()["trips"]), 0)
        self.assertEqual(self.client_b.post(f"/api/v2/trips/{trip_id}/policy", headers=self.headers, json={"plan_id": "basic"}).status_code, 404)

        policy = self.client_a.post(f"/api/v2/trips/{trip_id}/policy", headers=self.headers, json={"plan_id": "basic"})
        self.assertEqual(policy.status_code, 200)
        policy_id = policy.json()["id"]
        self.assertFalse(self.client_a.post(f"/api/v2/trips/{trip_id}/policy", headers=self.headers, json={"plan_id": "basic"}).json()["created"])
        self.assertEqual(self.client_b.post(f"/api/v2/policies/{policy_id}/claim-preview", headers=self.headers, json={"event_type": "delay", "delay_hours": 4}).status_code, 404)
        preview = self.client_a.post(f"/api/v2/policies/{policy_id}/claim-preview", headers=self.headers, json={"event_type": "delay", "delay_hours": 4, "carrier_confirmed": True})
        self.assertEqual(preview.json()["amount_rub"], 4000)
        below_threshold = self.client_a.post(f"/api/v2/policies/{policy_id}/claim-preview", headers=self.headers, json={"event_type": "delay", "delay_minutes": 239, "carrier_confirmed": True})
        exact_threshold = self.client_a.post(f"/api/v2/policies/{policy_id}/claim-preview", headers=self.headers, json={"event_type": "delay", "delay_minutes": 240, "carrier_confirmed": True})
        self.assertEqual(below_threshold.json()["status"], "BELOW_THRESHOLD")
        self.assertEqual(exact_threshold.json()["amount_rub"], 4000)
        claim_input = {"submission_id": "claim-send-123456", "event_type": "delay", "delay_hours": 4, "carrier_confirmed": True}
        claim = self.client_a.post(f"/api/v2/policies/{policy_id}/claims", headers=self.headers, json=claim_input)
        self.assertEqual(claim.status_code, 200)
        self.assertEqual(claim.json()["status"], "RECEIVED")
        again = self.client_a.post(f"/api/v2/policies/{policy_id}/claims", headers=self.headers, json=claim_input)
        self.assertEqual(again.json()["id"], claim.json()["id"])
        self.assertFalse(again.json()["created"])
        changed = self.client_a.post(f"/api/v2/policies/{policy_id}/claims", headers=self.headers, json={**claim_input, "delay_hours": 5})
        self.assertEqual(changed.status_code, 409)
        with patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", return_value={"answer": "Оба тарифа покрывают задержку, а расширенный ещё и отмену.", "citations": [], "calculation": None, "tool_calls": []}) as model:
            answer = self.client_a.post("/api/v2/assistant", headers=self.headers, json={"external_ai_consent": True, "trip_id": trip_id, "question": "Какую защиту выбрать?"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["mode"], "GIGACHAT")
        self.assertIn("search_project_knowledge", model.call_args.args[1])
        self.assertNotIn("first-user", str(model.call_args.kwargs["facts"]))
        self.assertEqual(self.client_b.post("/api/v2/assistant", headers=self.headers, json={"trip_id": trip_id, "question": "Какая защита?"}).status_code, 404)
        self.assertEqual(self.client_a.post("/api/v2/auth/logout", headers=self.headers).status_code, 200)
        self.assertEqual(self.client_a.get("/api/v2/trips").status_code, 401)
        self.assertEqual(self.client_a.post("/api/v2/auth/login", headers=self.headers, json={"login": "first-user", "password": "long-password-123"}).status_code, 200)
        self.assertEqual(len(self.client_a.get("/api/v2/trips").json()["trips"]), 1)

    def test_unselected_knowledge_search_uses_both_current_products_not_legacy_tariffs(self):
        handlers = product_api.build_assistant_tools("", None, None, "Что покрывает базовый тариф?")
        result = handlers["search_project_knowledge"]({"query": "Что покрывает базовый тариф?"})
        rule_ids = {item["rule_id"] for item in result["citations"]}
        self.assertIn("ALFA-SR-DELAY", rule_ids)
        self.assertIn("EVRO-SR-DELAY", rule_ids)
        self.assertNotIn("DELAY-4H", rule_ids)
        self.assertNotIn("CANCEL-BASIC", rule_ids)

    def test_selected_product_knowledge_search_stays_with_selected_card(self):
        handlers = product_api.build_assistant_tools(
            "", None, {"product_id": "EVRO-SR"}, "Что покрывает выбранная карточка?"
        )
        result = handlers["search_project_knowledge"]({"query": "Что покрывает выбранная карточка?"})
        rule_ids = {item["rule_id"] for item in result["citations"]}
        self.assertIn("EVRO-SR-DELAY", rule_ids)
        self.assertNotIn("ALFA-SR-DELAY", rule_ids)

    def test_city_selection_rejects_foreign_location(self):
        with patch.object(product_api, "fetch_json", return_value={"id": 99, "name": "Берлин", "country_code": "DE", "latitude": 52.52, "longitude": 13.41}):
            with self.assertRaises(Exception) as context:
                product_api.resolve_place(99)
        self.assertEqual(context.exception.status_code, 422)

    def test_city_suggestions_show_full_region_type(self):
        items = {"results": [
            {"id": 1, "name": "Челябинск", "admin1": "Челябинская", "country_code": "RU", "latitude": 55.16, "longitude": 61.40},
            {"id": 2, "name": "Тюмень", "admin1": "Тюменская", "country_code": "RU", "latitude": 57.15, "longitude": 65.53},
            {"id": 3, "name": "Пермь", "admin1": "Пермский", "country_code": "RU", "latitude": 58.01, "longitude": 56.23},
        ]}
        with patch.object(product_api, "fetch_json", return_value=items), patch.object(product_api.rasp, "configured", return_value=True), patch.object(product_api.rasp, "has_airport", return_value=True):
            result = self.client_a.get("/api/v2/places", params={"q": "чел"}).json()
        self.assertEqual([place["region"] for place in result["places"]], ["Челябинская область", "Тюменская область", "Пермский край"])

    def test_schedule_selection_is_checked_on_server(self):
        self.client_a.post("/api/v2/auth/login", headers=self.headers, json={"login": "first-user", "password": "long-password-123"})
        future = (date.today() + timedelta(days=10)).isoformat()
        params = {"origin_id": 1, "destination_id": 2, "departure_date": future}
        with patch.object(product_api.rasp, "configured", return_value=False):
            without_key = self.client_a.get("/api/v2/flights", params=params)
        self.assertEqual(without_key.json()["status"], "UNAVAILABLE")
        places = [
            {"id": 1, "name": "Москва", "country_code": "RU", "latitude": 55.75, "longitude": 37.61},
            {"id": 2, "name": "Казань", "country_code": "RU", "latitude": 55.78, "longitude": 49.12},
        ]
        options = [{"number": "SU 1234", "departure": future + "T10:00:00+03:00", "arrival": future + "T11:30:00+03:00", "carrier": "Аэрофлот", "origin_airport": "Шереметьево", "destination_airport": "Казань"}]
        with patch.object(product_api, "resolve_place", side_effect=lambda place_id: places[place_id - 1]), patch.object(product_api.rasp, "configured", return_value=True), patch.object(product_api.rasp, "search", return_value=options):
            found = self.client_a.get("/api/v2/flights", params=params)
            self.assertEqual(found.json()["flights"][0]["number"], "SU 1234")
            selected = self.client_a.post("/api/v2/trips", headers=self.headers, json={**params, "flight_number": "SU1234", "schedule_selected": True})
            self.assertEqual(selected.status_code, 200)
            self.assertEqual(selected.json()["flight_source"], "YANDEX_RASP")
            invalid = self.client_a.post("/api/v2/trips", headers=self.headers, json={**params, "flight_number": "SU9999", "schedule_selected": True})
            self.assertEqual(invalid.status_code, 422)

    def test_insurance_is_chosen_during_checkout(self):
        places = [
            {"id": 11, "name": "Москва", "country_code": "RU", "latitude": 55.75, "longitude": 37.61},
            {"id": 12, "name": "Санкт-Петербург", "country_code": "RU", "latitude": 59.93, "longitude": 30.33},
        ]
        future = (date.today() + timedelta(days=8)).isoformat()
        with TestClient(server.app) as client:
            with patch.object(product_api, "resolve_place", side_effect=lambda place_id: places[place_id - 11]), patch.object(product_api.rasp, "configured", return_value=True), patch.object(product_api.rasp, "search", return_value=[{"number": "SU 6", "departure": future + "T10:00:00+03:00", "arrival": future + "T11:30:00+03:00", "origin_airport": "Шереметьево", "destination_airport": "Пулково"}]):
                public_search = client.get("/api/v2/flights", params={"origin_id": 11, "destination_id": 12, "departure_date": future})
                self.assertEqual(public_search.status_code, 200)
                self.assertEqual(public_search.json()["flights"][0]["number"], "SU 6")
                self.assertEqual(client.post("/api/v2/auth/register", headers=self.headers, json={"login": "checkout-user", "password": "long-password-123", "agreement_accepted": True}).status_code, 200)
                draft = client.post("/api/v2/trips", headers=self.headers, json={"origin_id": 11, "destination_id": 12, "departure_date": future, "flight_number": "SU6", "schedule_selected": True}).json()
                self.assertFalse(draft["checkout_completed"])
                policy = client.post(f"/api/v2/trips/{draft['id']}/policy", headers=self.headers, json={"plan_id": "basic"})
                self.assertEqual(policy.status_code, 200)
                finished = client.post(f"/api/v2/trips/{draft['id']}/complete", headers=self.headers)
                self.assertTrue(finished.json()["checkout_completed"])
                saved = client.get("/api/v2/trips").json()["trips"]
                self.assertTrue(next(item for item in saved if item["id"] == draft["id"])["checkout_completed"])
                blocked = client.post(f"/api/v2/trips/{draft['id']}/policy", headers=self.headers, json={"plan_id": "extended"})
                self.assertEqual(blocked.status_code, 409)
                uninsured = client.post("/api/v2/trips", headers=self.headers, json={"origin_id": 11, "destination_id": 12, "departure_date": future, "flight_number": "SU6", "schedule_selected": True}).json()
                self.assertEqual(client.post(f"/api/v2/trips/{uninsured['id']}/complete", headers=self.headers).status_code, 200)
                self.assertIsNone(next(item for item in client.get("/api/v2/trips").json()["trips"] if item["id"] == uninsured["id"])["policy_id"])

    def test_flight_delay_question_uses_weather_instead_of_insurance_rules(self):
        future = date.today() + timedelta(days=1)
        months = ["", "января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
        question = f"лечу в омск {future.day} {months[future.month]} могут ли быть какие-либо задержки?"

        def fake_json(url):
            if "geocoding-api" in url:
                if parse_qs(urlsplit(url).query)["name"][0].casefold() != "омск":
                    return {"results": []}
                return {"results": [{"name": "Омск", "country_code": "RU", "latitude": 54.99, "longitude": 73.37}]}
            return {"daily": {"time": [future.isoformat()], "temperature_2m_min": [-12], "wind_gusts_10m_max": [28], "snowfall_sum": [0.2]}}

        with patch.object(product_api, "fetch_json", side_effect=fake_json), patch.object(product_api, "gigachat_configured", return_value=False):
            response = self.client_a.post("/api/v2/assistant/flight-advice", headers=self.headers, json={"external_ai_consent": True, "question": question})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["source_status"], "LIVE")
        self.assertIn("Омск", result["answer"])
        self.assertIn("конкретного рейса", result["answer"])
        self.assertNotIn("₽", result["answer"])
        self.assertNotIn("страхов", result["answer"].lower())
        with patch.object(product_api, "fetch_json", side_effect=fake_json), patch.object(product_api, "gigachat_configured", return_value=False):
            inflected = self.client_a.post("/api/v2/assistant/flight-advice", headers=self.headers, json={"external_ai_consent": True, "question": "Какая погода в Омске завтра, могут ли задержать рейс?"})
        self.assertEqual(inflected.json()["source_status"], "LIVE")
        self.assertIn("Омск", inflected.json()["answer"])

    def test_flight_advice_uses_gigachat_and_resolves_piter_alias(self):
        future = date.today() + timedelta(days=1)
        place = {"name": "Санкт-Петербург", "country_code": "RU", "latitude": 59.93, "longitude": 30.33}
        daily = {"daily": {"time": [future.isoformat()], "temperature_2m_min": [-6], "wind_gusts_10m_max": [32], "snowfall_sum": [0.14]}}

        def fake_json(url):
            if "geocoding-api" in url:
                self.assertEqual(parse_qs(urlsplit(url).query)["name"][0], "Санкт-Петербург")
                return {"results": [place]}
            return daily

        def fake_agent(question, handlers, **kwargs):
            weather = handlers["get_weather_forecast"]({"city": "Питер", "date": future.isoformat()})
            return {"answer": weather["message"], "citations": weather.get("citations", []), "calculation": None, "tool_calls": [{"name": "get_weather_forecast", "arguments": {"city": "Питер", "date": future.isoformat()}}]}

        with patch.object(product_api, "fetch_json", side_effect=fake_json), patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client_a.post("/api/v2/assistant/flight-advice", headers=self.headers, json={"external_ai_consent": True, "question": "Лечу в Питер завтра, возможна задержка или отмена?"})
        result = response.json()
        self.assertEqual(result["mode"], "GIGACHAT")
        self.assertEqual(result["city"], "Санкт-Петербург")
        self.assertIn("get_weather_forecast", model.call_args.args[1])
        self.assertEqual(model.call_args.kwargs["function_names"], list(model.call_args.args[1]))

    def test_flight_advice_checks_both_cities_in_question(self):
        future = date.today() + timedelta(days=1)

        def fake_json(url):
            query = parse_qs(urlsplit(url).query)
            if "geocoding-api" in url:
                city = query["name"][0]
                self.assertIn(city, ("Екатеринбург", "Санкт-Петербург"))
                latitude = 56.83 if city == "Екатеринбург" else 59.93
                return {"results": [{"name": city, "country_code": "RU", "latitude": latitude, "longitude": 60.6 if city == "Екатеринбург" else 30.33}]}
            origin = float(query["latitude"][0]) == 56.83
            return {"daily": {"time": [future.isoformat()], "temperature_2m_min": [-10 if origin else 1], "wind_gusts_10m_max": [34 if origin else 55], "snowfall_sum": [0.2 if origin else 0]}}

        def fake_agent(question, handlers, **kwargs):
            destination = handlers["get_weather_forecast"]({"city": "Санкт-Петербург", "date": future.isoformat()})
            origin = handlers["get_weather_forecast"]({"city": "Екатеринбург", "date": future.isoformat()})
            return {"answer": destination["message"] + " " + origin["message"], "citations": [*destination.get("citations", []), *origin.get("citations", [])], "calculation": None, "tool_calls": [{"name": "get_weather_forecast", "arguments": {"city": "Санкт-Петербург", "date": future.isoformat()}}, {"name": "get_weather_forecast", "arguments": {"city": "Екатеринбург", "date": future.isoformat()}}]}

        with patch.object(product_api, "fetch_json", side_effect=fake_json), patch.object(product_api, "gigachat_configured", return_value=True), patch.object(product_api, "gigachat_explain_with_tools", side_effect=fake_agent) as model:
            response = self.client_a.post("/api/v2/assistant/flight-advice", headers=self.headers, json={"external_ai_consent": True, "question": "Лечу из еката в питер завтра, может быть задержка?"})
        self.assertEqual(response.json()["mode"], "GIGACHAT")
        self.assertEqual([call["arguments"]["city"] for call in response.json()["tool_calls"]], ["Санкт-Петербург", "Екатеринбург"])
        self.assertEqual(len([item for item in response.json()["citations"] if item["rule_id"] == "WEATHER-FORECAST"]), 2)


if __name__ == "__main__":
    unittest.main()
