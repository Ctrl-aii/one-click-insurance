import json
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.gigachat_eval.v10 import token_budget


class TokenBudgetTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent / "gigachat_eval" / "v10" / "results"
        root.mkdir(exist_ok=True)
        prefix = f"budget-test-{self._testMethodName}"
        self.ledger = root / f"{prefix}.jsonl"
        self.status = root / f"{prefix}.json"
        self.ledger.unlink(missing_ok=True)
        self.status.unlink(missing_ok=True)
        self.patches = [
            patch.object(token_budget, "LEDGER", self.ledger),
            patch.object(token_budget, "STATUS", self.status),
            patch.object(token_budget, "STARTING_UPPER_BOUND", 0),
            patch.object(token_budget, "DEVELOPMENT_LIMIT", 100),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.ledger.unlink(missing_ok=True)
        self.status.unlink(missing_ok=True)

    def test_settled_usage_replaces_reservation(self):
        call_id = token_budget.reserve("run", "case", "config", {"max_tokens": 10})
        self.assertGreater(token_budget.current_usage()["newly_tracked_tokens"], 10)
        token_budget.settle(call_id, {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}, "ответ")
        self.assertEqual(token_budget.current_usage()["newly_tracked_tokens"], 7)
        self.assertEqual(json.loads(self.status.read_text(encoding="utf-8"))["total_upper_bound_tokens"], token_budget.STARTING_UPPER_BOUND + 7)

    def test_unknown_usage_keeps_request_reservation(self):
        call_id = token_budget.reserve("run", "case", "config", {"max_tokens": 10})
        reserved = token_budget.current_usage()["newly_tracked_tokens"]
        token_budget.settle_unknown(call_id, TimeoutError())
        self.assertEqual(token_budget.current_usage()["newly_tracked_tokens"], reserved)
        self.assertEqual(json.loads(self.ledger.read_text(encoding="utf-8").splitlines()[-1])["usage_method"], "conservative_estimate_request_failed")

    def test_request_payload_bytes_are_parsed_before_reservation(self):
        call_id = token_budget.reserve("run", "case", "config", b'{"max_tokens": 10, "messages": []}')
        event = json.loads(self.ledger.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(call_id, event["call_id"])
        self.assertEqual(10, event["output_upper_bound_tokens"])

    def test_budget_guard_rejects_call_that_would_reduce_final_reserve(self):
        with patch.object(token_budget, "DEVELOPMENT_LIMIT", 20):
            with self.assertRaises(RuntimeError):
                token_budget.reserve("run", "case", "config", {"max_tokens": 10})


if __name__ == "__main__":
    unittest.main()
