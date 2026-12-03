import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claims import service  # noqa: E402


class ClaimService(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        service.initialize(self.db)

    def submit(self, **changes):
        args = dict(policy_id="p-1", policy_version="demo-v1", event_date="2026-12-05",
                    description="Рейс задержали", delay_minutes=360, carrier_confirmation=True)
        args.update(changes)
        return service.submit_claim(self.db, **args)

    def test_saves_and_returns_the_decision(self):
        claim = self.submit()
        self.assertEqual(claim["result"]["decision"], "APPROVE_CONDITIONAL")
        self.assertEqual(claim["result"]["amount"], 3750)
        stored = service.load_claim(self.db, claim["claim_id"])
        self.assertEqual(stored["result"], claim["result"])
        self.assertEqual(stored["policy_id"], "p-1")

    def test_missing_confirmation_asks_for_it(self):
        claim = self.submit(carrier_confirmation=False)
        self.assertEqual(claim["result"]["decision"], "NEED_INFO")
        self.assertEqual(claim["result"]["missing"], ["carrier_confirmation"])
        row = self.db.execute("SELECT amount, currency FROM claims").fetchone()
        self.assertIsNone(row["amount"])
        self.assertIsNone(row["currency"])

    def test_no_delay_means_need_info_not_denial(self):
        claim = self.submit(delay_minutes=None)
        self.assertEqual(claim["result"]["decision"], "NEED_INFO")

    def test_each_submit_is_its_own_claim(self):
        first, second = self.submit(), self.submit()
        self.assertNotEqual(first["claim_id"], second["claim_id"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 2)

    def test_list_claims_returns_only_this_policy_newest_first(self):
        first = self.submit(policy_id="p-1", delay_minutes=180)
        second = self.submit(policy_id="p-1", delay_minutes=360)
        self.submit(policy_id="p-2")
        listed = service.list_claims(self.db, "p-1")
        self.assertEqual([item["claim_id"] for item in listed], [second["claim_id"], first["claim_id"]])
        self.assertEqual(listed[0]["result"]["amount"], 3750)
        self.assertEqual(service.list_claims(self.db, "none"), [])

    def test_unknown_claim_is_none(self):
        self.assertIsNone(service.load_claim(self.db, "nope"))


if __name__ == "__main__":
    unittest.main()
