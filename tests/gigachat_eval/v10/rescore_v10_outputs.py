import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.v10.scoring_v10 import evaluate_v10


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


def wilson(successes, count):
    if not count:
        return [0.0, 0.0]
    z = 1.959963984540054
    proportion = successes / count
    denominator = 1 + z * z / count
    center = (proportion + z * z / (2 * count)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / count + z * z / (4 * count * count)) / denominator
    return [round(100 * (center - margin), 2), round(100 * (center + margin), 2)]


def rescore(source, dataset=None):
    rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = None
    dataset_hash = None
    if dataset:
        cases = {row["id"]: row for row in (json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines() if line.strip())}
        row_ids = {row["id"] for row in rows}
        if row_ids != set(cases):
            raise ValueError(f"Dataset IDs do not match output IDs: output={len(row_ids)}, dataset={len(cases)}")
        dataset_hash = hashlib.sha256(dataset.read_bytes()).hexdigest()
    for row in rows:
        runtime = {key: row.get(key) for key in ("answer", "mode", "citations", "claim_result") if key in row}
        if cases is not None:
            row.update(cases[row["id"]])
            row.update(runtime)
        row.update(evaluate_v10(row, row.get("answer"), row.get("mode", "GIGACHAT")))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = RESULTS / f"{source.stem}-rescored-v10-{stamp}.jsonl"
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    scores = [row["mean_score_v10"] for row in rows if row.get("mean_score_v10") is not None]
    categories = defaultdict(lambda: {"count": 0, "strict_pass": 0})
    for row in rows:
        category = categories[row.get("category", "unknown")]
        category["count"] += 1
        category["strict_pass"] += bool(row.get("ok_v10"))
    successes = sum(bool(row.get("ok_v10")) for row in rows)
    count = len(rows)
    summary = {
        "source": str(source),
        "dataset": str(dataset) if dataset else None,
        "dataset_sha256": dataset_hash,
        "rescored_output": str(output),
        "count": len(rows),
        "scorer": "v10",
        "strict_pass": successes,
        "strict_pass_percent": round(100 * successes / max(1, count), 2),
        "strict_pass_wilson_95_percent": wilson(successes, count),
        "mean_score": round(statistics.mean(scores), 3) if scores else None,
        "api_errors": sum(row.get("mode") == "ERROR" for row in rows),
        "fallbacks": sum(row.get("mode") == "FALLBACK" for row in rows),
        "api_calls": sum(row.get("api_calls", 0) for row in rows),
        "tokens": sum(row.get("total_tokens", 0) for row in rows),
        "issue_counts": dict(Counter(issue for row in rows for issue in row.get("issues_v10", []))),
        "by_category": {key: {"count": value["count"], "strict_pass": value["strict_pass"], "pass_percent": round(100 * value["strict_pass"] / max(1, value["count"]), 2)} for key, value in categories.items()},
    }
    summary_path = output.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--dataset", type=Path)
    args = parser.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    for source in args.inputs:
        rescore(source, args.dataset)


if __name__ == "__main__":
    main()
