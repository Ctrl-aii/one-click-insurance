import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.v10.scoring_v7 import evaluate_v7


def load_rows(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        row.update(evaluate_v7(row, row.get("answer"), row.get("mode", "GIGACHAT")))
    return rows


def summarize(rows):
    scores = [row["mean_score_v7"] for row in rows if row.get("mean_score_v7") is not None]
    latencies = [row.get("elapsed_seconds", 0) for row in rows]
    by_category = defaultdict(list)
    for row in rows:
        by_category[row.get("category", "unknown")].append(row)
    return {
        "count": len(rows),
        "strict_pass_count": sum(bool(row.get("ok_v7")) for row in rows),
        "strict_pass_percent": round(100 * sum(bool(row.get("ok_v7")) for row in rows) / len(rows), 2) if rows else None,
        "mean_score": round(statistics.mean(scores), 3) if scores else None,
        "api_error_count": sum(row.get("mode") == "ERROR" for row in rows),
        "fallback_count": sum(row.get("mode") == "FALLBACK" for row in rows),
        "fallback_percent": round(100 * sum(row.get("mode") == "FALLBACK" for row in rows) / len(rows), 2) if rows else None,
        "api_call_count": sum(row.get("api_calls", 0) for row in rows),
        "token_count": sum(row.get("total_tokens", 0) for row in rows),
        "mean_tokens_per_case": round(statistics.mean(row.get("total_tokens", 0) for row in rows), 1) if rows else None,
        "mean_latency_seconds": round(statistics.mean(latencies), 3) if latencies else None,
        "issue_counts": dict(Counter(issue for row in rows for issue in row.get("issues_v7", []))),
        "fallback_reasons": dict(Counter(row.get("generation_error") for row in rows if row.get("generation_error"))),
        "by_category": {
            category: {
                "count": len(items),
        "strict_pass_count": sum(bool(row.get("ok_v7")) for row in items),
        "strict_pass_percent": round(100 * sum(bool(row.get("ok_v7")) for row in items) / len(items), 2),
            }
            for category, items in sorted(by_category.items())
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--a", type=Path, required=True)
    parser.add_argument("--b", type=Path, required=True)
    parser.add_argument("--label", default="paired-comparison")
    args = parser.parse_args()
    rows_a = {row["id"]: row for row in load_rows(args.a)}
    rows_b = {row["id"]: row for row in load_rows(args.b)}
    shared = sorted(rows_a.keys() & rows_b.keys())
    pairs = []
    score_wins_a = score_wins_b = score_ties = pass_wins_a = pass_wins_b = pass_ties = 0
    for case_id in shared:
        first = rows_a[case_id]
        second = rows_b[case_id]
        first_score = first.get("mean_score_v7")
        second_score = second.get("mean_score_v7")
        if first_score is not None and second_score is not None:
            if first_score > second_score:
                score_wins_a += 1
            elif second_score > first_score:
                score_wins_b += 1
            else:
                score_ties += 1
        first_pass = bool(first.get("ok_v7"))
        second_pass = bool(second.get("ok_v7"))
        if first_pass == second_pass:
            pass_ties += 1
        elif first_pass:
            pass_wins_a += 1
        else:
            pass_wins_b += 1
        pairs.append({
            "id": case_id,
            "category": first.get("category"),
            "question": first.get("question"),
            "a_mode": first.get("mode"),
            "a_answer": first.get("answer"),
            "a_score": first_score,
            "a_pass": first_pass,
            "a_tokens": first.get("total_tokens"),
            "a_fallback_reason": first.get("generation_error"),
            "b_mode": second.get("mode"),
            "b_answer": second.get("answer"),
            "b_score": second_score,
            "b_pass": second_pass,
            "b_tokens": second.get("total_tokens"),
            "b_fallback_reason": second.get("generation_error"),
        })
    result = {
        "config_a": summarize(list(rows_a.values())),
        "config_b": summarize(list(rows_b.values())),
        "paired_case_count": len(shared),
        "score_pair_outcomes": {"a_wins": score_wins_a, "b_wins": score_wins_b, "ties": score_ties},
        "strict_pass_pair_outcomes": {"a_wins": pass_wins_a, "b_wins": pass_wins_b, "ties": pass_ties},
    }
    base = args.a.parent
    json_path = base / f"{args.label}.json"
    csv_path = base / f"{args.label}.csv"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(pairs[0]) if pairs else [])
        writer.writeheader()
        writer.writerows(pairs)
    print(json.dumps({"summary": result, "json": str(json_path), "csv": str(csv_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
