import unittest
from datetime import date
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from backend import product_api
from backend.product_rules import PRODUCTS
from backend.weather_advice import weather_advice


class WeatherAdviceTest(unittest.TestCase):
    def test_scenarios_change_recommendation_without_changing_products(self):
        before = repr(PRODUCTS)
        results = [weather_advice("Москва", "2026-12-22", scenario=value) for value in ("low", "high", "unavailable")]
        self.assertEqual(len({item["recommendation"] for item in results}), 3)
        self.assertIn("снегопад", results[1]["message"])
        self.assertIn("нельзя", results[2]["message"])
        self.assertTrue(all(item["demo"] for item in results))
        self.assertEqual(before, repr(PRODUCTS))

    def test_trip_forecast_uses_departure_coordinates(self):
        trip = {"origin": "Москва", "departure_date": date.today().isoformat(), "origin_lat": 55.75, "origin_lon": 37.61, "destination_lat": 62.03, "destination_lon": 129.73}
        daily = {"time": [trip["departure_date"]], "temperature_2m_min": [-12], "wind_gusts_10m_max": [75], "snowfall_sum": [5]}
        with patch.object(product_api, "database") as database, patch.object(product_api, "fetch_json", return_value={"daily": daily}) as fetch:
            database.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = trip
            result = product_api.trip_weather("trip", "owner")
            query = parse_qs(urlparse(fetch.call_args.args[0]).query)
            self.assertEqual(query["latitude"], ["55.75"])
            self.assertEqual(result["risk"], "high")
            self.assertFalse(result["demo"])
            self.assertEqual(database.return_value.__enter__.return_value.execute.call_args.args[1], ("trip", "owner"))

    def test_unavailable_source_does_not_imply_low_risk(self):
        result = weather_advice("Москва", "2026-12-22")
        self.assertEqual(result["risk"], "unavailable")
        self.assertEqual(result["status"], "UNAVAILABLE")
