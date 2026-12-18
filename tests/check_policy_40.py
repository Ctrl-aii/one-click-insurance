"""Run the 40 fixed expectations against the current repository calculator."""
import json
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.product_rules import evaluate_product_claim

def main():
    cases = json.loads((Path(__file__).with_name("policy_40_cases.json")).read_text(encoding="utf-8"))
    assert len(cases) == len({c["id"] for c in cases}) == 40
    assert len({(c["product_id"], json.dumps(c["input"], sort_keys=True)) for c in cases}) == 40
    failed = 0
    for case in cases:
        actual = evaluate_product_claim(case["product_id"], case["input"])
        expected = case["expected"]
        fact = {k: actual[k] for k in expected}
        ok = fact == expected
        failed += not ok
        print(json.dumps({"id": case["id"], "actual": fact, "pass": ok}, ensure_ascii=False))
    print(f"{40-failed}/40 PASS, {failed} FAIL")
    return int(bool(failed))

if __name__ == "__main__":
    sys.exit(main())
