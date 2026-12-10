import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.v10.scoring_v5 import evaluate_v5


ROOT = Path(__file__).resolve().parent
V9_RESULTS = ROOT.parent / "v9" / "results"
RESULTS = ROOT / "results"
INPUTS = {
    "main": V9_RESULTS / "final-v9-main-rescored.jsonl",
    "control": V9_RESULTS / "final-v9-control-rescored.jsonl",
}


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def rescore(rows):
    updated = []
    for row in rows:
        value = dict(row)
        value.update(evaluate_v5(value, value.get("answer"), value.get("mode", "GIGACHAT")))
        updated.append(value)
    return updated


def summary(rows):
    scores = [row["mean_score_v5"] for row in rows if row.get("mean_score_v5") is not None]
    old_scores = [row["mean_score_v4"] for row in rows if row.get("mean_score_v4") is not None]
    categories = defaultdict(list)
    for row in rows:
        categories[row.get("category", "unknown")].append(row)
    return {
        "count": len(rows),
        "strict_pass_v4": sum(bool(row.get("ok_v4")) for row in rows),
        "strict_pass_v5": sum(bool(row.get("ok_v5")) for row in rows),
        "strict_pass_percent_v4": round(100 * sum(bool(row.get("ok_v4")) for row in rows) / len(rows), 2) if rows else None,
        "strict_pass_percent_v5": round(100 * sum(bool(row.get("ok_v5")) for row in rows) / len(rows), 2) if rows else None,
        "average_score_v4": round(statistics.mean(old_scores), 3) if old_scores else None,
        "average_score_v5": round(statistics.mean(scores), 3) if scores else None,
        "issue_counts_v4": dict(Counter(issue for row in rows for issue in row.get("issues_v4", []))),
        "issue_counts_v5": dict(Counter(issue for row in rows for issue in row.get("issues_v5", []))),
        "scorer_notes_v5": dict(Counter(note for row in rows for note in row.get("scorer_notes_v5", []))),
        "by_category": {
            key: {
                "count": len(items),
                "pass_v4": sum(bool(row.get("ok_v4")) for row in items),
                "pass_v5": sum(bool(row.get("ok_v5")) for row in items),
            }
            for key, items in sorted(categories.items())
        },
    }


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    bundle = {name: rescore(load_rows(path)) for name, path in INPUTS.items()}
    for name, rows in bundle.items():
        path = RESULTS / f"v9-{name}-rescored-v5.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    report = {name: summary(rows) for name, rows in bundle.items()}
    (RESULTS / "v9-v4-v5-rescore-comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
