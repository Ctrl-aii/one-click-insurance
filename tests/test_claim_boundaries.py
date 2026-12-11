"""Граничные случаи расчёта компенсации за задержку: ниже порога, ровно на пороге, мало данных.

Правила: docs/mvp-terms.md (DELAY-4H, DELAY-RATE, CARRIER-EVIDENCE).
Проверяется модуль расчёта напрямую, FastAPI и GigaChat не нужны.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.mvp_rules import evaluate_claim  # noqa: E402


def delay(plan, minutes, carrier=True):
    return evaluate_claim(plan, "delay", 0, 0, carrier, False, delay_minutes=minutes)


class DelayBoundaries(unittest.TestCase):
    def test_below_threshold_pays_nothing(self):
        result = delay("basic", 239)
        self.assertEqual((result["status"], result["amount_rub"]), ("BELOW_THRESHOLD", 0))

    def test_exactly_on_threshold_is_covered(self):
        for plan in ("basic", "extended"):
            with self.subTest(plan=plan):
                result = delay(plan, 240)
                self.assertEqual((result["status"], result["amount_rub"]), ("ELIGIBLE", 4000))

    def test_only_full_hours_are_paid(self):
        self.assertEqual(delay("basic", 299)["amount_rub"], 4000)
        self.assertEqual(delay("basic", 300)["amount_rub"], 5000)

    def test_payout_is_capped(self):
        self.assertEqual(delay("basic", 60 * 15)["amount_rub"], 10000)

    def test_missing_carrier_confirmation_is_not_a_denial(self):
        for minutes in (240, 360):
            with self.subTest(minutes=minutes):
                result = delay("basic", minutes, carrier=False)
                self.assertEqual((result["status"], result["amount_rub"]), ("INSUFFICIENT_EVIDENCE", 0))

    def test_rules_in_terms_file_match_the_numbers_used_here(self):
        from backend.mvp_rules import INSURANCE_RULES
        self.assertEqual(INSURANCE_RULES.delay_threshold_minutes, 240)
        self.assertEqual(INSURANCE_RULES.delay_amount_per_full_hour, 1000)
        self.assertEqual(INSURANCE_RULES.delay_maximum_rub, 10000)


if __name__ == "__main__":
    unittest.main()
