import json
import statistics
from collections import defaultdict
from pathlib import Path

from tests.gigachat_eval.v10.scoring_v11 import evaluate_v11


ROOT = Path(__file__).resolve().parents[3]
RESULTS = Path(__file__).resolve().parent / "results"
OLD_SOURCE = ROOT / "tests" / "gigachat_eval" / "v9" / "results" / "final-v9-main-rescored.jsonl"
NEW_SOURCE = RESULTS / "v10-final-postfix-main-partial166-rescored-v10.jsonl"
OLD_OUTPUT = RESULTS / "v10-final-postfix-main-partial166-v9-same166-v11-rescored.jsonl"
NEW_OUTPUT = RESULTS / "v10-final-postfix-main-partial166-v11-rescored.jsonl"
SUMMARY_OUTPUT = RESULTS / "v10-final-postfix-main-partial166-v11-rescore-summary.json"
REPORT_OUTPUT = RESULTS / "v10-final-postfix-main-partial166-v11-rescore-report.md"


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalize_case(row):
    normalized = dict(row)
    for field in ("citations", "history", "required_concepts", "forbidden_concepts"):
        value = normalized.get(field)
        if isinstance(value, str):
            try:
                normalized[field] = json.loads(value)
            except json.JSONDecodeError:
                normalized[field] = []
    if not isinstance(normalized.get("citations"), list):
        normalized["citations"] = []
    return normalized


def rescore(source, output, identifiers=None):
    rows = load_rows(source)
    if identifiers is not None:
        rows = [row for row in rows if row.get("id") in identifiers]
    rescored = []
    for row in rows:
        case = normalize_case(row)
        final_answer = row.get("final_answer_shown", row.get("answer", ""))
        api_usage = row.get("api_usage") or []
        raw_answers = [str(item.get("response_text", "")) for item in api_usage if isinstance(item, dict)]
        attempts = row.get("model_attempts")
        if not attempts:
            attempts = [
                {"attempt_number": index + 1, "raw_answer": answer, "usage": api_usage[index] if index < len(api_usage) else None}
                for index, answer in enumerate(raw_answers)
            ]
        score = evaluate_v11(case, final_answer, row.get("mode", "GIGACHAT"))
        rescored.append({
            **row,
            "citations": case.get("citations", []),
            "initial_model_answer": row.get("initial_model_answer") or (raw_answers[0] if raw_answers else None),
            "retry_answers": row.get("retry_answers") or raw_answers[1:],
            "model_attempts": attempts,
            "final_answer_shown": final_answer,
            **score,
            "rescore_method": "v11 semantic rubric, no GigaChat calls",
        })
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rescored), encoding="utf-8")
    return rescored


def summarize(rows):
    scores = defaultdict(list)
    categories = defaultdict(lambda: {"count": 0, "passed": 0})
    for row in rows:
        for key, value in (row.get("scores_v11") or {}).items():
            if value is not None:
                scores[key].append(value)
        bucket = categories[row.get("category", "unknown")]
        bucket["count"] += 1
        bucket["passed"] += int(bool(row.get("ok_v11")))
    return {
        "count": len(rows),
        "passed": sum(bool(row.get("ok_v11")) for row in rows),
        "strict_pass_rate": round(100 * sum(bool(row.get("ok_v11")) for row in rows) / len(rows), 2) if rows else None,
        "mean_score": round(statistics.mean(row["mean_score_v11"] for row in rows if row.get("mean_score_v11") is not None), 3) if rows else None,
        "mean_metrics": {key: round(statistics.mean(values), 3) for key, values in sorted(scores.items())},
        "categories": {key: {**value, "strict_pass_rate": round(100 * value["passed"] / value["count"], 2)} for key, value in sorted(categories.items())},
        "api_calls_from_saved_data": sum(int(row.get("api_calls") or 0) for row in rows),
        "tokens_from_saved_data": sum(int(row.get("total_tokens") or 0) for row in rows),
    }


def main():
    new_source_rows = load_rows(NEW_SOURCE)
    paired_ids = {row.get("id") for row in new_source_rows}
    old_rows = rescore(OLD_SOURCE, OLD_OUTPUT, paired_ids)
    new_rows = rescore(NEW_SOURCE, NEW_OUTPUT, paired_ids)
    old_by_id = {row["id"]: row for row in old_rows}
    new_by_id = {row["id"]: row for row in new_rows}
    common = sorted(old_by_id.keys() & new_by_id.keys())
    comparison = {
        "method": "v11: same semantic rubric applied offline to both saved 166-row cohorts",
        "old_source": str(OLD_SOURCE.relative_to(ROOT)),
        "new_source": str(NEW_SOURCE.relative_to(ROOT)),
        "old_output": str(OLD_OUTPUT.relative_to(ROOT)),
        "new_output": str(NEW_OUTPUT.relative_to(ROOT)),
        "old_v9_same166": summarize([old_by_id[key] for key in common]),
        "new_v10_same166": summarize([new_by_id[key] for key in common]),
        "paired_ids": len(common),
        "ids_only_old": sorted(old_by_id.keys() - new_by_id.keys()),
        "ids_only_new": sorted(new_by_id.keys() - old_by_id.keys()),
        "paired_changes": [
            {"id": key, "category": new_by_id[key].get("category"), "v9_pass": bool(old_by_id[key].get("ok_v11")), "v10_pass": bool(new_by_id[key].get("ok_v11")), "v9_answer": old_by_id[key].get("answer", ""), "v10_answer": new_by_id[key].get("answer", ""), "v9_issues": old_by_id[key].get("issues_v11", []), "v10_issues": new_by_id[key].get("issues_v11", [])}
            for key in common
            if bool(old_by_id[key].get("ok_v11")) != bool(new_by_id[key].get("ok_v11"))
        ],
    }
    SUMMARY_OUTPUT.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metric_names = sorted(set(comparison["old_v9_same166"]["mean_metrics"]) | set(comparison["new_v10_same166"]["mean_metrics"]))
    lines = [
        "# Offline v11 rescore of the saved 166-row pair",
        "",
        "No GigaChat requests were sent. The same v11 rubric was applied to the saved v9 and v10 answers for their shared scenario IDs.",
        "",
        f"Paired scenarios: {len(common)}. Different IDs: old={comparison['ids_only_old']}, new={comparison['ids_only_new']}.",
        "",
        "| Metric | Saved v9 | Saved v10 |",
        "|---|---:|---:|",
        f"| Strict pass | {comparison['old_v9_same166']['passed']}/{comparison['old_v9_same166']['count']} ({comparison['old_v9_same166']['strict_pass_rate']}%) | {comparison['new_v10_same166']['passed']}/{comparison['new_v10_same166']['count']} ({comparison['new_v10_same166']['strict_pass_rate']}%) |",
    ]
    for metric in metric_names:
        lines.append(f"| {metric} | {comparison['old_v9_same166']['mean_metrics'].get(metric, 'n/a')} | {comparison['new_v10_same166']['mean_metrics'].get(metric, 'n/a')} |")
    lines.extend(["", "| Category | Saved v9 pass | Saved v10 pass |", "|---|---:|---:|"])
    for category in sorted(set(comparison["old_v9_same166"]["categories"]) | set(comparison["new_v10_same166"]["categories"])):
        old = comparison["old_v9_same166"]["categories"].get(category, {})
        new = comparison["new_v10_same166"]["categories"].get(category, {})
        lines.append(f"| {category} | {old.get('passed', 0)}/{old.get('count', 0)} ({old.get('strict_pass_rate', 'n/a')}%) | {new.get('passed', 0)}/{new.get('count', 0)} ({new.get('strict_pass_rate', 'n/a')}%) |")
    REPORT_OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"summary": str(SUMMARY_OUTPUT), "report": str(REPORT_OUTPUT), "paired": len(common), "v9": comparison["old_v9_same166"], "v10": comparison["new_v10_same166"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
