"""Optional HTTP regression of the same 40 fixed expectations on synthetic policies.

Run from repository root with project test dependencies installed.
Reuses existing ProductApiTest fixtures (isolated SQLite, no external calls).
"""
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_policy_products import ProductApiTest


class HttpCheck(ProductApiTest):
    def runTest(self):
        cases = json.loads(Path(__file__).with_name("policy_40_cases.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 40)
        self.assertEqual(len({case["id"] for case in cases}), 40)
        policy_ids = {}
        for product in ("ALFA-SR", "EVRO-SR"):
            trip_id = self.trip_id
            if product == "EVRO-SR":
                response = self.client.post("/api/v2/trips", headers=self.headers, json={
                    "origin_id": 71, "destination_id": 72,
                    "departure_date": (date.today() + timedelta(days=11)).isoformat(),
                    "flight_number": "SU4321",
                })
                self.assertEqual(response.status_code, 200)
                trip_id = response.json()["id"]
            response = self.client.post(f"/api/v2/trips/{trip_id}/policy",
                                        headers=self.headers, json={"product_id": product})
            self.assertEqual(response.status_code, 200)
            policy_ids[product] = response.json()["id"]
        passed = 0
        for case in cases:
            response = self.client.post(
                f"/api/v2/policies/{policy_ids[case['product_id']]}/claim-preview",
                headers=self.headers, json=case["input"])
            body = response.json()
            fact = {key: body.get(key) for key in case["expected"]}
            ok = response.status_code == 200 and fact == case["expected"]
            passed += ok
            print(json.dumps({"id": case["id"], "http": response.status_code,
                              "actual": fact, "pass": ok}, ensure_ascii=False))
        print(f"{passed}/40 PASS, {40-passed} FAIL")
        self.assertEqual(passed, 40)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.TestSuite([HttpCheck()]))
    sys.exit(0 if result.wasSuccessful() else 1)
