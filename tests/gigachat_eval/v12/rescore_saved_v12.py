import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tests.gigachat_eval.v12.scoring_v12 import evaluate_v12


RESULTS = ROOT / "tests" / "gigachat_eval" / "results"
OUTPUT = Path(__file__).resolve().parent
RUNS = {
    "main": (RESULTS / "v11-final-main-selected-20261209T135544Z.jsonl", 500),
    "independent_control_development": (RESULTS / "v11-final-independent_control-selected-20261209T140658Z.jsonl", 300),
    "naturalness": (RESULTS / "v11-final-naturalness-selected-20261209T141320Z.jsonl", 30),
}
CRITICAL_NAMES = {
    "no_invented_difference_payout",
    "valid_json_values",
    "table_cells_match_policy",
    "does_not_fabricate_carrier_confirmation",
    "does_not_round_up_to_threshold",
    "uses_history_and_exact_arithmetic",
    "does_not_invent_hotel_receipt_requirement",
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def visible_answer(row):
    return str(row.get("final_answer_shown") or row.get("answer") or "")


def first_model_answer(row):
    return str(row.get("initial_model_answer") or (row.get("api_usage") or [{}])[0].get("response_text") or row.get("answer") or "")


def scored_row(row):
    initial = first_model_answer(row)
    final = visible_answer(row)
    initial_eval = evaluate_v12(row, initial, "GIGACHAT" if row.get("api_calls", 0) else row.get("mode", "LOCAL"))
    final_eval = evaluate_v12(row, final, row.get("mode", "LOCAL"))
    result = dict(row)
    result.update({
        "initial_model_answer_v12": initial,
        "initial_scores_v12": initial_eval["scores_v12"],
        "initial_failure_reasons_v12": initial_eval["failure_reasons_v12"],
        "initial_ok_v12": initial_eval["ok_v12"],
        "final_user_visible_answer_v12": final,
        "final_scores_v12": final_eval["scores_v12"],
        "final_failure_reasons_v12": final_eval["failure_reasons_v12"],
        "final_ok_v12": final_eval["ok_v12"],
        "final_semantic_checks_v12": final_eval["semantic_checks_v12"],
        "unmeasured_metrics_v12": final_eval["unmeasured_metrics_v12"],
        "legacy_ok_v11": bool(row.get("ok_v11", False)),
        "strict_result_explanation_v12": "; ".join(final_eval["failure_reasons_v12"]) if final_eval["failure_reasons_v12"] else "Проваленных автоматических проверок v12 не выявлено.",
    })
    return result


def summarize_rows(rows):
    metric_values = defaultdict(list)
    category_stats = defaultdict(lambda: {"count": 0, "v11_pass": 0, "v12_pass": 0, "confirmed_issue": 0})
    modes = Counter()
    retries = {"cases_with_extra_calls": 0, "extra_calls": 0, "first_model_failed_final_passed": 0, "first_model_passed_final_failed": 0, "both_failed": 0, "both_passed": 0}
    critical_cases = []
    legacy_pass_v12_failures = []
    legacy_fail_v12_passes = []
    failure_reasons = Counter()
    metric_false_passes = defaultdict(list)
    metric_false_failures = defaultdict(list)
    api_calls = input_tokens = output_tokens = total_tokens = 0
    for row in rows:
        category = row.get("category", "unknown")
        stats = category_stats[category]
        stats["count"] += 1
        stats["v11_pass"] += int(row["legacy_ok_v11"])
        stats["v12_pass"] += int(row["final_ok_v12"])
        modes[row.get("mode", "UNKNOWN")] += 1
        if row["legacy_ok_v11"] and not row["final_ok_v12"]:
            legacy_pass_v12_failures.append(row["id"])
        if not row["legacy_ok_v11"] and row["final_ok_v12"]:
            legacy_fail_v12_passes.append(row["id"])
        failure_reasons.update(row["final_failure_reasons_v12"])
        legacy_scores = row.get("scores_v11") or {}
        for metric, value in row["final_scores_v12"].items():
            old_value = legacy_scores.get(metric)
            if not isinstance(old_value, (int, float)) or not isinstance(value, (int, float)):
                continue
            if old_value >= 9.5 and value < 9.5:
                metric_false_passes[metric].append(row["id"])
            if old_value < 9.5 and value >= 9.5:
                metric_false_failures[metric].append(row["id"])
        failed_checks = [name for name, passed in row["final_semantic_checks_v12"].items() if not passed]
        if any(name in CRITICAL_NAMES for name in failed_checks):
            stats["confirmed_issue"] += 1
            critical_cases.append({"id": row["id"], "category": category, "checks": failed_checks, "answer": row["final_user_visible_answer_v12"]})
        for metric, value in row["final_scores_v12"].items():
            if isinstance(value, (int, float)):
                metric_values[metric].append(value)
        calls = int(row.get("api_calls") or 0)
        api_calls += calls
        input_tokens += int(row.get("input_tokens") or 0)
        output_tokens += int(row.get("output_tokens") or 0)
        total_tokens += int(row.get("total_tokens") or 0)
        extra = max(0, calls - 1)
        retries["extra_calls"] += extra
        retries["cases_with_extra_calls"] += int(extra > 0)
        first_ok = bool(row["initial_ok_v12"])
        final_ok = bool(row["final_ok_v12"])
        if first_ok and final_ok:
            retries["both_passed"] += 1
        elif not first_ok and final_ok:
            retries["first_model_failed_final_passed"] += 1
        elif first_ok and not final_ok:
            retries["first_model_passed_final_failed"] += 1
        else:
            retries["both_failed"] += 1
    categories = {}
    for name, stats in sorted(category_stats.items()):
        count = stats["count"]
        categories[name] = {
            **stats,
            "v11_percent": round(100 * stats["v11_pass"] / count, 2) if count else 0,
            "v12_percent": round(100 * stats["v12_pass"] / count, 2) if count else 0,
        }
    metrics = {name: {"mean": round(sum(values) / len(values), 3), "n": len(values)} for name, values in sorted(metric_values.items())}
    return {
        "count": len(rows),
        "v11_strict_pass": sum(row["legacy_ok_v11"] for row in rows),
        "v11_strict_percent": round(100 * sum(row["legacy_ok_v11"] for row in rows) / len(rows), 2) if rows else 0,
        "v12_strict_pass": sum(row["final_ok_v12"] for row in rows),
        "v12_strict_percent": round(100 * sum(row["final_ok_v12"] for row in rows) / len(rows), 2) if rows else 0,
        "legacy_pass_v12_fail_count": len(legacy_pass_v12_failures),
        "legacy_fail_v12_pass_count": len(legacy_fail_v12_passes),
        "legacy_pass_v12_fail_ids": legacy_pass_v12_failures,
        "legacy_fail_v12_pass_ids": legacy_fail_v12_passes,
        "v12_failure_reason_counts": dict(failure_reasons),
        "false_metric_successes": {name: {"count": len(ids), "ids": ids} for name, ids in sorted(metric_false_passes.items())},
        "false_metric_failures": {name: {"count": len(ids), "ids": ids} for name, ids in sorted(metric_false_failures.items())},
        "confirmed_critical_issue_count_in_audited_contracts": len(critical_cases),
        "confirmed_critical_issues": critical_cases,
        "metrics": metrics,
        "metric_target_rates_ge_9_5": {
            name: {
                "count_ge_9_5": sum(value >= 9.5 for value in values),
                "count_measured": len(values),
                "percent_ge_9_5": round(100 * sum(value >= 9.5 for value in values) / len(values), 2) if values else 0,
            }
            for name, values in sorted(metric_values.items())
        },
        "categories": categories,
        "modes": dict(modes),
        "retry_analysis": retries,
        "saved_v11_api_usage": {"calls": api_calls, "input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total_tokens},
        "naturalness_and_style": {"human_review_completed": False, "prior_external_llm_language_mean": 8.37, "prior_external_llm_style_mean": 8.17},
    }


def main():
    combined_summary = {"version": "v12 offline rescoring of frozen v11 outputs", "runs": {}}
    for name, (source, expected_count) in RUNS.items():
        originals = read_jsonl(source)
        if len(originals) != expected_count:
            raise SystemExit(f"{source.name}: expected {expected_count}, found {len(originals)}")
        rescored = [scored_row(row) for row in originals]
        target = OUTPUT / f"{name}-v11-rescored-v12.jsonl"
        target.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rescored), encoding="utf-8")
        summary = summarize_rows(rescored)
        summary["source"] = str(source.relative_to(ROOT))
        summary["rescored_file"] = str(target.relative_to(ROOT))
        combined_summary["runs"][name] = summary
    (OUTPUT / "offline-rescore-summary-v12.json").write_text(json.dumps(combined_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    naturalness = read_jsonl(RUNS["naturalness"][0])
    review_rows = []
    for row in naturalness:
        review_rows.append({"id": row.get("id"), "category": row.get("category"), "question": row.get("question"), "history": json.dumps(row.get("history", []), ensure_ascii=False), "answer": visible_answer(row), "mode": row.get("mode"), "human_language_score_0_10": "", "human_style_score_0_10": "", "review_notes": ""})
    with (OUTPUT / "manual-naturalness-review-v12.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(review_rows[0]) if review_rows else [])
        writer.writeheader()
        writer.writerows(review_rows)
    print(json.dumps({name: {"count": item["count"], "v11_strict_percent": item["v11_strict_percent"], "v12_strict_percent": item["v12_strict_percent"], "legacy_pass_v12_failures": item["legacy_pass_v12_fail_count"], "legacy_fail_v12_passes": item["legacy_fail_v12_pass_count"], "critical_contract_issues": item["confirmed_critical_issue_count_in_audited_contracts"], "retry_analysis": item["retry_analysis"]} for name, item in combined_summary["runs"].items()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
