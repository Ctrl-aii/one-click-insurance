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

    def test_trip_without_schedule_does_not_use_whole_day_as_flight_forecast(self):
        trip = {"origin": "Москва", "departure_date": date.today().isoformat(), "origin_lat": 55.75, "origin_lon": 37.61, "destination_lat": 62.03, "destination_lon": 129.73}
        with patch.object(product_api, "database") as database, patch.object(product_api, "fetch_json") as fetch:
            database.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = trip
            result = product_api.trip_weather("trip", "owner")
            fetch.assert_not_called()
            self.assertEqual(result["risk"], "unavailable")
            self.assertEqual(database.return_value.__enter__.return_value.execute.call_args.args[1], ("trip", "owner"))

    def test_unavailable_source_does_not_imply_low_risk(self):
        result = weather_advice("Москва", "2026-12-22")
        self.assertEqual(result["risk"], "unavailable")
        self.assertEqual(result["status"], "UNAVAILABLE")
