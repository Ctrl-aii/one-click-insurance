"""Regression cases for the same-number flight selection and city service boundaries."""
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import HTTPException
from backend import product_api as api


class DirectSelectionTest(TestCase):
    def setUp(self):
        day = date.today() + timedelta(days=1)
        self.body = api.TripInput(origin_id=1, destination_id=2, departure_date=day,
                                  flight_number="SU 1346", schedule_selected=True)
        self.early = dict(number="SU 1346", origin_airport="SVO", destination_airport="KVK",
                          departure=f"{day}T11:50:00+03:00", arrival=f"{day}T14:20:00+03:00", carrier="SU")
        self.late = dict(self.early, departure=f"{day}T18:10:00+03:00", arrival=f"{day}T20:40:00+03:00")
        self.key = api.direct_option_id(self.late, 1, 2)
        self.selection = self.body.model_copy(update={"direct_id": self.key})

    def test_exact_flight_survives_reordering(self):
        for rows in ([self.early, self.late], [self.late, self.early]):
            self.assertEqual(api.match_direct_option(rows, self.selection, "SU1346"), self.late)

    def test_no_substitution_after_schedule_change(self):
        for rows in ([self.early], [dict(self.late, origin_airport="DME")], []):
            with self.assertRaises(HTTPException) as rejection:
                api.match_direct_option(rows, self.selection, "SU1346")
            self.assertEqual(rejection.exception.status_code, 409)

    def test_legacy_number_only_unambiguous_or_rejected(self):
        self.assertEqual(api.match_direct_option([self.late, dict(self.late)], self.body, "SU1346"), self.late)
        self.assertIsNone(api.match_direct_option([], self.body, "SU1346"))
        with self.assertRaises(HTTPException) as rejection:
            api.match_direct_option([self.early, self.late], self.body, "SU1346")
        self.assertEqual(rejection.exception.status_code, 409)

    def test_geocoder_unavailability_is_not_invalid_city(self):
        for exc, code in ((TimeoutError(), 503), (ValueError("invalid upstream JSON"), 503),
                          (HTTPError('', 429, '', {}, None), 503), (HTTPError('', 404, '', {}, None), 422)):
            with self.subTest(exc=exc), patch.object(api, "fetch_json", side_effect=exc), self.assertRaises(HTTPException) as err:
                api.resolve_place(1)
            self.assertEqual(err.exception.status_code, code)
        for payload, code in (({"id": 5}, 422), ({"id": 1, "country_code": "RU", "name": "Москва"}, 503), ([], 503)):
            with self.subTest(payload=payload), patch.object(api, "fetch_json", return_value=payload), self.assertRaises(HTTPException) as err:
                api.resolve_place(1)
            self.assertEqual(err.exception.status_code, code)
