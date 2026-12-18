import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from backend import product_api, rasp
from backend.flight_weather import flight_weather_advice, hourly_airport_forecast, weather_factors, weather_level


class FlightWeatherTest(unittest.TestCase):
    def setUp(self):
        day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
        self.trip = {"origin": "Москва", "destination": "Сочи", "departure_date": day,
                     "departure_at": day + "T23:30:00+03:00", "arrival_at": day + "T23:50:00+03:00",
                     "origin_airport": "Шереметьево", "destination_airport": "Сочи",
                     "origin_lat": 55.75, "origin_lon": 37.61, "destination_lat": 43.6, "destination_lon": 39.7}
        self.calls = []

    def forecast(self, url):
        self.calls.append(parse_qs(urlparse(url).query))
        event = datetime.fromisoformat(self.trip["departure_at"])
        first = int(event.timestamp()) // 3600 * 3600 - 4 * 3600
        times = list(range(first, first + 12 * 3600, 3600))
        return {"hourly": {"time": times, "temperature_2m": [-5] * len(times), "wind_gusts_10m": [15] * len(times), "snowfall": [0] * len(times), "visibility": [10000] * len(times)}}

    def locate(self, name, lat, lon):
        return {"latitude": lat + .01, "longitude": lon + .01}

    def test_missing_snow_keeps_each_intersection_and_uncertainty(self):
        day = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        event = day + timedelta(hours=12, minutes=30)
        for snow, skip, expected, level, complete in (
            ([1.6, 0, None, 0, 1.6], None, 1.6, "MEDIUM", False),
            ([1.6, 0, 0, 0, 1.6], None, 1.6, "MEDIUM", True),
            ([None, 0, 0, 0, 1.6], None, 0.8, "UNKNOWN", False),
            ([1.6, 0, 0, 0, None], None, 0.8, "UNKNOWN", False),
            ([1.6, 0, 0, 0, 1.6], 2, 1.6, "MEDIUM", False),
            ([1.6, 0, 0, 0, 1.6], 4, 0.8, "UNKNOWN", False),
            ([None] * 5, None, None, "UNKNOWN", False),
            ([0] * 5, None, 0, "LOW", True),
        ):
            with self.subTest(snow=snow, skip=skip):
                indices = [i for i in range(5) if i != skip]
                data = {"hourly": {
                    "time": [(day + timedelta(hours=11+i)).timestamp() for i in indices],
                    "snowfall": [snow[i] for i in indices], "wind_gusts_10m": [15]*5,
                    "visibility": [10000]*5, "temperature_2m": [20]*5,
                }}
                result = hourly_airport_forecast("Хибины", "", "", event.isoformat(), self.locate("", 1, 2), lambda _: data)
                self.assertEqual((expected, level, complete), (result["metrics"]["snow"], result["risk_level"], result["available"]))

    def test_source_only_returns_requested_dates_in_utc(self):
        day = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)

        def fetch(url):
            args = parse_qs(urlparse(url).query)
            start, end = [datetime.fromisoformat(args[key][0]).replace(tzinfo=timezone.utc) for key in ("start_date", "end_date")]
            self.assertEqual(expected_last, end.date())
            times = list(range(int(start.timestamp()), int((end + timedelta(days=1)).timestamp()), 3600))
            return {"hourly": {"time": times, "snowfall": [0]*len(times), "visibility": [6000]*len(times),
                               "wind_gusts_10m": [44]*len(times), "temperature_2m": [-40]*len(times)}}

        for hour, minute, end_day in ((21, 0, 0), (21, 30, 1), (22, 0, 1), (22, 30, 1), (0, 0, 0)):
            expected_last = (day + timedelta(days=end_day)).date()
            for offset in (-4, 0, 3, 5.5):
                event = day.replace(hour=hour, minute=minute).astimezone(timezone(timedelta(hours=offset)))
                with self.subTest(event=event.isoformat()):
                    result = hourly_airport_forecast("Хибины", "", "", event.isoformat(), self.locate("", 1, 2), fetch)
                    self.assertEqual(("LOW", True), (result["risk_level"], result["available"]))
        last = day + timedelta(days=13, hours=21, minutes=30)
        result = hourly_airport_forecast("Хибины", "", "", last.isoformat(), self.locate("", 1, 2), lambda _: self.fail("over horizon"))
        self.assertEqual(("UNKNOWN", False), (result["risk_level"], result["available"]))

    def test_both_airports_and_offsets_and_midnight_window(self):
        result = flight_weather_advice(self.trip, self.forecast, self.locate)
        self.assertEqual(result["risk"], "low")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0]["latitude"], ["55.76"])
        self.assertEqual(result["airports"][0]["window_end"][11:16], "01:30")
        self.assertNotEqual(result["airports"][0]["window_end"][:10], self.trip["departure_date"])
        self.assertTrue(result["airports"][0]["window_end"].endswith("+03:00"))

    def test_bad_visibility_only_at_arrival_is_elevated(self):
        def fetch(url):
            data = self.forecast(url)
            if float(parse_qs(urlparse(url).query)["latitude"][0]) < 50:
                data["hourly"]["visibility"] = [700] * len(data["hourly"]["time"])
            return data
        result = flight_weather_advice(self.trip, fetch, self.locate)
        self.assertEqual(result["risk"], "high")
        self.assertEqual(result["airports"][1]["risk_level"], "HIGH")
        self.assertEqual(result["airports"][0]["risk_factors"], [])
        self.assertEqual([item["key"] for item in result["airports"][1]["risk_factors"]], ["visibility"])
        self.assertIn("низкая видимость 0,7 км", result["message"])

    def test_only_triggered_factors_explain_risk_at_thresholds(self):
        self.assertEqual(weather_factors(-50, 44.9, .99, 4800), [])
        for metrics, key in (((-5, 45, 0, 10000), "wind"), ((-5, 15, 1, 10000), "snow"), ((-5, 15, 0, 3000), "visibility")):
            with self.subTest(key=key):
                factors = weather_factors(*metrics)
                self.assertEqual([item["key"] for item in factors], [key])
                self.assertEqual(weather_level(*metrics), factors[0]["level"])

    def test_visibility_boundaries(self):
        for value, expected in ((1599, "HIGH"), (1599.9, "HIGH"), (1600, "MEDIUM"), (1600.1, "MEDIUM"), (4799, "MEDIUM"), (4799.9, "MEDIUM"), (4800, "LOW"), (4800.1, "LOW")):
            with self.subTest(visibility=value):
                self.assertEqual(weather_level(-31.4, 15, 0, value), expected)

    def test_wind_and_snow_boundaries(self):
        for value, expected in ((44.9, "LOW"), (45, "MEDIUM"), (69.9, "MEDIUM"), (70, "HIGH")):
            with self.subTest(wind=value):
                self.assertEqual(weather_level(-5, value, 0, 10000), expected)
        for value, expected in ((.99, "LOW"), (1, "MEDIUM"), (2.99, "MEDIUM"), (3, "HIGH")):
            with self.subTest(snow=value):
                self.assertEqual(weather_level(-5, 15, value, 10000), expected)

    def test_temperature_does_not_raise_level_or_hide_scoring_data(self):
        for temperature in (-31.4, -50, 40, None):
            self.assertEqual(weather_level(temperature, 15, 0, 10000), "LOW")
            self.assertEqual(weather_factors(temperature, 15, 0, 10000), [])

    def test_medium_and_missing_temperature_reach_response(self):
        result = flight_weather_advice(self.trip, None, None, "medium")
        self.assertEqual(result["risk"], "medium")
        self.assertEqual(result["risk_level"], "MEDIUM")
        self.assertIn("MEDIUM", result["title"])
        def fetch(url):
            data = self.forecast(url)
            data["hourly"]["temperature_2m"] = []
            return data
        result = flight_weather_advice(self.trip, fetch, self.locate)
        self.assertEqual(result["risk"], "low")
        self.assertIn("Температура недоступна", result["message"])

    def test_outside_window_bad_weather_is_ignored(self):
        def fetch(url):
            data = self.forecast(url)
            data["hourly"]["visibility"][0] = 100
            return data
        self.assertEqual(flight_weather_advice(self.trip, fetch, self.locate)["risk"], "low")

    def test_snowfall_uses_four_hours_without_extra_boundary_hour(self):
        def fetch(url):
            data = self.forecast(url)
            data["hourly"]["snowfall"] = [1] * len(data["hourly"]["time"])
            return data
        result = flight_weather_advice(self.trip, fetch, self.locate)
        self.assertAlmostEqual(result["airports"][0]["metrics"]["snow"], 4)

    def test_airport_lookup_matches_named_airport_instead_of_nearest_one(self):
        rasp.airport_coordinates.cache_clear()
        data = {"stations": [{"title": "Внуково", "lat": 55.6, "lng": 37.2}, {"title": "Шереметьево", "lat": 55.96, "lng": 37.41}]}
        with patch.object(rasp, "request_json", return_value=data) as source:
            self.assertEqual(rasp.airport_coordinates("Шереметьево", 55.75, 37.61)["latitude"], 55.96)
            self.assertEqual(source.call_args.args[1]["distance"], 50)
        rasp.airport_coordinates.cache_clear()

    def test_missing_visibility_and_hours_are_not_low_risk(self):
        for field in ("visibility", "time"):
            def fetch(url):
                data = self.forecast(url)
                data["hourly"][field] = []
                return data
            self.assertEqual(flight_weather_advice(self.trip, fetch, self.locate)["risk"], "unavailable")

    def test_partial_high_risk_is_retained(self):
        def fetch(url):
            if float(parse_qs(urlparse(url).query)["latitude"][0]) > 50:
                raise OSError("offline")
            data = self.forecast(url)
            data["hourly"]["visibility"] = [700] * len(data["hourly"]["time"])
            return data
        result = flight_weather_advice(self.trip, fetch, self.locate)
        self.assertEqual(result["risk"], "high")
        self.assertFalse(result["complete"])
        self.assertEqual(result["status"], "PARTIAL")

    def test_issue16_recommendations_have_distinct_grounded_next_steps(self):
        def fail(*args):
            self.fail("a demo case must not call a live provider")
        texts = {level: flight_weather_advice(self.trip, fail, fail, level)["recommendation"]
                 for level in ("low", "medium", "high", "unavailable")}
        self.assertEqual(len(set(texts.values())), 4)
        checks = {"low": ("не гарантирует вылет", "сравнить условия"),
                  "medium": ("45 км/ч", "не подтверждают задержку", "фактической задержки"),
                  "high": ("75 км/ч", "не гарантируют задержку", "пороги и лимиты"),
                  "unavailable": ("недостаточно", "независимо от прогноза")}
        for level, fragments in checks.items():
            for fragment in fragments:
                self.assertIn(fragment, texts[level])
        partial = flight_weather_advice({**self.trip, "origin_airport": "Unlisted raw label", "arrival_at": None},
                                        fail, fail, "high")
        self.assertIn("неполная", partial["recommendation"])
        self.assertNotIn("Unlisted", partial["recommendation"])
        self.assertNotIn("Прилёт", partial["recommendation"])

    def test_demo_states_do_not_call_sources(self):
        def fail(*args):
            raise AssertionError("external call")
        results = [flight_weather_advice(self.trip, fail, fail, value) for value in ("low", "high", "unavailable")]
        self.assertEqual([r["risk"] for r in results], ["low", "high", "unavailable"])
        self.assertEqual(len({r["title"] for r in results}), 3)
        self.assertTrue(all(r["demo"] for r in results))

    def test_missing_airport_or_time_cannot_use_city_or_daily_fallback(self):
        self.assertEqual(flight_weather_advice(self.trip, self.forecast, lambda *args: None)["risk"], "unavailable")
        self.trip["arrival_at"] = None
        self.assertEqual(flight_weather_advice(self.trip, self.forecast, self.locate)["risk"], "unavailable")
        self.trip["departure_at"] = "2027-01-23T12:00:00"
        self.assertEqual(flight_weather_advice(self.trip, self.forecast, self.locate)["risk"], "unavailable")

    def test_risk_thresholds_match_existing_module(self):
        self.assertEqual(weather_level(-5, 15, 0, 1000), "HIGH")
        self.assertEqual(weather_level(-5, 15, 0, 1600), "MEDIUM")
        self.assertEqual(weather_level(-5, 15, 0, None), "UNKNOWN")

    def test_trip_endpoint_uses_owner_and_airport_forecast(self):
        with patch.object(product_api, "database") as database, patch.object(product_api, "fetch_json", side_effect=self.forecast), patch.object(rasp, "airport_coordinates", side_effect=self.locate):
            database.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = self.trip
            result = product_api.trip_weather("trip", "owner")
            self.assertEqual(result["risk"], "low")
            self.assertEqual(database.return_value.__enter__.return_value.execute.call_args.args[1], ("trip", "owner"))

    def test_assistant_uses_same_flight_windows(self):
        handlers = product_api.build_assistant_tools("owner", self.trip, None, "Какая погода для моей поездки?")
        with patch.object(product_api, "fetch_json", side_effect=self.forecast), patch.object(rasp, "airport_coordinates", side_effect=self.locate):
            result = handlers["get_weather_forecast"]({})
        self.assertEqual(result["source_status"], "LIVE")
        self.assertEqual(len(result["airports"]), 2)
        self.assertIn("интервал", result["citations"][0]["text"])


if __name__ == "__main__":
    unittest.main()
