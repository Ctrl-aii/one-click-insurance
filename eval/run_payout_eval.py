"""Прогон эталонных кейсов T01–T48 через движок расчёта.

Запуск из корня репозитория:
    python eval/run_payout_eval.py

Сверяются решение, сумма и валюта. Оценки «основание верно», «объяснение
достоверно» и «ответ понятен» из листа «Проверка RAT» ставит проверяющий,
скрипт их не заменяет.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.claims import evaluate_claim  # noqa: E402

CASES = ROOT / "eval" / "payout_cases.json"
BASE_SET = "BASE"
GOAL = 36


def run():
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    rows = []
    for case in cases:
        got = evaluate_claim(case["policy_id"], case["inputs"])
        want = case["expected"]
        same = (
            got["decision"] == want["decision"]
            and got["amount"] == want["amount"]
            and got["currency"] == want["currency"]
        )
        rows.append((case, got, same))
    return rows


def main():
    rows = run()
    for case, got, same in rows:
        mark = "PASS" if same else "FAIL"
        want = case["expected"]
        print(f"{case['id']} {mark} {case['policy_id']:<13} ожидали {want['decision']} {want['amount']} {want['currency']} | получили {got['decision']} {got['amount']} {got['currency']}")
    base = [same for case, _, same in rows if case["set"] == BASE_SET]
    extra = [same for case, _, same in rows if case["set"] != BASE_SET]
    print()
    print(f"Базовые T01–T40: верно {sum(base)} из {len(base)} (цель — не меньше {GOAL})")
    print(f"Дополнительные T41–T48: верно {sum(extra)} из {len(extra)}")
    return 0 if all(base) and all(extra) else 1


if __name__ == "__main__":
    sys.exit(main())
