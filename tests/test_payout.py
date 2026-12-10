import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.claims import APPROVE, DENY, MANUAL_REVIEW, NEED_INFO, evaluate_claim  # noqa: E402

CASES = json.loads((ROOT / "eval" / "payout_cases.json").read_text(encoding="utf-8"))["cases"]
FULL = {
    "policy_active": True, "version_confirmed": True, "flight_regular": True,
    "territory_eligible": True, "period_eligible": True, "cause_covered": True,
    "carrier_confirmation": True, "arrival_only": False, "passenger_late": False,
    "registered": True, "voluntary_refusal": False, "event_known": False,
    "receipts_present": True, "aggregate_sufficient": True,
}


class EtalonCases(unittest.TestCase):
    def test_all_48_cases_match_the_workbook(self):
        self.assertEqual(len(CASES), 48)
        for case in CASES:
            with self.subTest(case=case["id"]):
                got = evaluate_claim(case["policy_id"], case["inputs"])
                want = case["expected"]
                self.assertEqual(got["decision"], want["decision"])
                self.assertEqual(got["amount"], want["amount"])
                self.assertEqual(got["currency"], want["currency"])

    def test_every_answer_has_steps_and_a_limitation(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                got = evaluate_claim(case["policy_id"], case["inputs"])
                self.assertTrue(got["steps"])
                self.assertTrue(got["limitation"])

    def test_money_decisions_carry_a_basis(self):
        for case in CASES:
            got = evaluate_claim(case["policy_id"], case["inputs"])
            if got["decision"] == APPROVE:
                with self.subTest(case=case["id"]):
                    self.assertTrue(got["basis"])


class Rules(unittest.TestCase):
    def claim(self, policy, **changes):
        return evaluate_claim(policy, {**FULL, **changes})

    def test_hourly_threshold_is_strict(self):
        self.assertEqual(self.claim("demo-v1", delay_minutes=240)["decision"], DENY)
        self.assertEqual(self.claim("demo-v1", delay_minutes=241)["amount"], 1250)

    def test_hourly_cap(self):
        self.assertEqual(self.claim("demo-v1", delay_minutes=5000)["amount"], 15000)

    def test_fixed_borderline_range_goes_to_manual_review(self):
        self.assertEqual(self.claim("demo-evro-v1", delay_minutes=181)["decision"], MANUAL_REVIEW)
        self.assertEqual(self.claim("demo-evro-v1", delay_minutes=239)["decision"], MANUAL_REVIEW)
        self.assertEqual(self.claim("demo-evro-v1", delay_minutes=240)["amount"], 50)

    def test_expenses_are_capped_per_hour_and_in_total(self):
        got = self.claim("demo-abs-v1", delay_minutes=360, expenses_by_hour={"5": 40, "6": 90})
        self.assertEqual(got["amount"], 102.5)
        got = self.claim("demo-abs-v1", delay_minutes=720, expenses_by_hour={str(h): 100 for h in range(5, 13)})
        self.assertEqual(got["amount"], 500)

    def test_expenses_before_the_fifth_hour_are_not_paid(self):
        got = self.claim("demo-abs-v1", delay_minutes=360, expenses_by_hour={"3": 80, "5": 10})
        self.assertEqual(got["amount"], 10)

    def test_no_delay_data_asks_for_it_instead_of_denying(self):
        got = evaluate_claim("demo-v1", {**FULL, "delay_minutes": None, "carrier_confirmation": None})
        self.assertEqual(got["decision"], NEED_INFO)
        self.assertEqual(got["missing"], ["delay_minutes", "carrier_confirmation"])
        self.assertIsNone(got["amount"])

    def test_unconfirmed_delay_is_asked_before_it_is_judged(self):
        got = self.claim("demo-v1", delay_minutes=60, carrier_confirmation=False)
        self.assertEqual(got["decision"], NEED_INFO)

    def test_commercial_policy_never_gets_an_automatic_amount(self):
        for policy in ("ALFA-SR", "EVRO-SR", "ABS-SR"):
            with self.subTest(policy=policy):
                got = self.claim(policy, delay_minutes=600)
                self.assertEqual(got["decision"], MANUAL_REVIEW)
                self.assertIsNone(got["amount"])

    def test_unknown_policy_is_an_error(self):
        with self.assertRaises(KeyError):
            evaluate_claim("no-such-policy", FULL)


if __name__ == "__main__":
    unittest.main()
