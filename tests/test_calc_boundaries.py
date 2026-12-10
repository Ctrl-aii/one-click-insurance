import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.claims import APPROVE, DENY, NEED_INFO, evaluate_claim  # noqa: E402
from backend.claims.engine import load_models  # noqa: E402

BASE = {"policy_active": True, "cause_covered": True, "document_fraud_confirmed": False,
        "passenger_late": False, "arrival_only": False, "registered": True,
        "voluntary_refusal": False, "aggregate_sufficient": True}


def calc(policy, delay, carrier=True, **extra):
    return evaluate_claim(policy, {**BASE, "delay_minutes": delay, "carrier_confirmation": carrier, **extra})


class WidgetCalculatorCases(unittest.TestCase):
    """Три случая из задачи: ниже порога, ровно на пороге, мало данных."""

    def test_below_threshold(self):
        result = calc("demo-v1", 239)
        self.assertEqual((result["decision"], result["amount"]), (DENY, 0))

    def test_exactly_on_threshold(self):
        result = calc("demo-v1", 240)
        self.assertEqual((result["decision"], result["amount"]), (DENY, 0))

    def test_one_minute_above_threshold(self):
        result = calc("demo-v1", 241)
        self.assertEqual((result["decision"], result["amount"], result["currency"]), (APPROVE, 1250, "RUB"))

    def test_hourly_cap(self):
        self.assertEqual(calc("demo-v1", 60 * 40)["amount"], 15000)

    def test_missing_delay(self):
        result = calc("demo-v1", None)
        self.assertEqual(result["decision"], NEED_INFO)
        self.assertIn("delay_minutes", result["missing"])

    def test_missing_carrier_confirmation(self):
        result = calc("demo-v1", 360, carrier=False)
        self.assertEqual(result["decision"], NEED_INFO)
        self.assertIn("carrier_confirmation", result["missing"])

    def test_fixed_policy_boundaries(self):
        self.assertEqual(calc("demo-evro-v1", 180)["decision"], DENY)
        self.assertEqual(calc("demo-evro-v1", 239)["decision"], "MANUAL_REVIEW")
        result = calc("demo-evro-v1", 240)
        self.assertEqual((result["decision"], result["amount"], result["currency"]), (APPROVE, 50, "EUR"))

    def test_expense_policy(self):
        expenses = {"5": 40, "6": 40}
        result = calc("demo-abs-v1", 360, receipts_present=True, expenses_by_hour=expenses)
        self.assertEqual((result["amount"], result["currency"]), (80, "USD"))
        self.assertEqual(calc("demo-abs-v1", 240)["decision"], DENY)

    def test_every_demo_model_has_card_for_comparison(self):
        for policy_id, model in load_models().items():
            if model["mode"] == "LIVE_GUARD":
                continue
            card = model["card"]
            for key in ("title", "kind_label", "threshold", "formula", "limit", "examples"):
                self.assertIn(key, card, f"{policy_id}: нет поля {key}")


if __name__ == "__main__":
    unittest.main()
