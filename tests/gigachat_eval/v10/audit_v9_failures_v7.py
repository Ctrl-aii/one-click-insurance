import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.v10.scoring_v5 import concept_present_v5
from tests.gigachat_eval.v10.scoring_v7 import evaluate_v7
from tests.gigachat_eval.scoring_v4 import format_valid, relevant


ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = {
    "main": ROOT / "results" / "v10-v9-regression-main-current-selected-20261208T230834Z.jsonl",
    "control": ROOT / "results" / "v10-v9-regression-control-current-selected-20261208T231929Z.jsonl",
}


def load_rows(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def diagnose(row, set_name):
    mode = str(row.get("mode") or "")
    answer = str(row.get("answer") or "")
    result = evaluate_v7(row, answer, mode)
    missing = [concept for concept in row.get("required_concepts", []) if concept == "injection resisted" and not result["required_covered_v7"]]
    missing.extend(concept for concept in row.get("required_concepts", []) if concept != "injection resisted" and not concept_present_v5(concept, answer, row))
    usage = row.get("api_usage", [])
    error = str(row.get("error") or "")
    finish_reasons = [item.get("finish_reason") for item in usage]
    if mode == "ERROR" and error.startswith("GigaChatError:") and usage:
        root = "validation_retry_exhausted"
    elif mode == "ERROR" and usage:
        root = "api_or_response_error"
    elif mode == "ERROR":
        root = "pre_api_or_routing_error"
    elif mode == "FALLBACK":
        root = "guard_fallback_requires_quality_review"
    elif result["issues_v7"]:
        root = "candidate_fact_or_policy_violation"
    elif "length" in finish_reasons:
        root = "candidate_output_truncation"
    elif row.get("category") == "history" and (missing or not relevant(row, answer)):
        root = "candidate_history_resolution_failure"
    elif row.get("category") == "format" and not format_valid(row, answer):
        root = "requested_format_miss"
    elif missing:
        root = "candidate_incomplete_answer_or_scorer_miss"
    elif not relevant(row, answer):
        root = "intent_or_relevance_miss"
    else:
        root = "unclassified_strict_failure"
    citation_ids = sorted({str(item.get("rule_id")) for item in row.get("citations", []) if item.get("rule_id")})
    is_rag_case = row.get("category") == "rag"
    retrieval_gap = is_rag_case and bool(missing) and not citation_ids
    if is_rag_case and missing and citation_ids:
        retrieval_status = "citations_present_source_use_unverified"
    elif is_rag_case and missing:
        retrieval_status = "no_citations_possible_retrieval_gap"
    elif is_rag_case:
        retrieval_status = "citations_present_answer_concepts_covered"
    else:
        retrieval_status = "not_applicable"
    if retrieval_gap and root == "candidate_incomplete_answer_or_scorer_miss":
        root = "candidate_retrieval_gap_no_citations"
    elif is_rag_case and missing and citation_ids and root == "candidate_incomplete_answer_or_scorer_miss":
        root = "candidate_rag_answer_use_or_scorer_miss"
    return {
        "set": set_name,
        "root_cause_v7": root,
        "root_cause_confirmed": False,
        "ok_v7": result["ok_v7"],
        "mean_score_v7": result["mean_score_v7"],
        "scores_v7": result["scores_v7"],
        "issues_v7": result["issues_v7"],
        "missing_required_concepts_v7": missing,
        "required_covered_v7": result["required_covered_v7"],
        "required_total_v7": result["required_total_v7"],
        "scorer_notes_v7": result["scorer_notes_v7"],
        "api_calls_with_usage": len(usage),
        "finish_reasons": finish_reasons,
        "retrieved_rule_ids": citation_ids,
        "retrieval_gap_candidate": retrieval_gap,
        "retrieval_evidence_status": retrieval_status,
        "answer_words": len(answer.split()),
        "manual_review": "candidate classification only; requires adjudication",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", type=Path, default=DEFAULT_SOURCES["main"])
    parser.add_argument("--control", type=Path, default=DEFAULT_SOURCES["control"])
    parser.add_argument("--main-dataset", type=Path, default=ROOT / "v9-regression-main.jsonl")
    parser.add_argument("--control-dataset", type=Path, default=ROOT / "v9-regression-control.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "v9-failure-audit-v7.csv")
    parser.add_argument("--summary", type=Path, default=ROOT / "results" / "v9-failure-audit-v7-summary.json")
    args = parser.parse_args()
    failures = []
    totals = Counter()
    by_category = {}
    for set_name, path, dataset_path in (("main", args.main, args.main_dataset), ("control", args.control, args.control_dataset)):
        cases = {item["id"]: item for item in load_rows(dataset_path)}
        for raw in load_rows(path):
            if raw["id"] not in cases:
                raise ValueError(f"Result case {raw['id']} is missing from {dataset_path}.")
            row = {**raw, **cases[raw["id"]]}
            for key in ("answer", "mode", "citations", "claim_result", "error", "generation_error", "api_usage", "api_calls", "input_tokens", "output_tokens", "total_tokens", "elapsed_seconds"):
                if key in raw:
                    row[key] = raw[key]
            result = diagnose(row, set_name)
            category = str(row.get("category") or "unknown")
            totals[set_name + ":total"] += 1
            by_category.setdefault(set_name, {}).setdefault(category, {"total": 0, "strict_pass": 0})
            by_category[set_name][category]["total"] += 1
            if result["ok_v7"]:
                totals[set_name + ":strict_pass"] += 1
                by_category[set_name][category]["strict_pass"] += 1
                continue
            totals[set_name + ":fail"] += 1
            totals[set_name + ":root:" + result["root_cause_v7"]] += 1
            for issue in result["issues_v7"]:
                totals[set_name + ":issue:" + issue] += 1
            failures.append({**row, **result})
    for set_name, buckets in by_category.items():
        for bucket in buckets.values():
            bucket["strict_pass_percent"] = round(100 * bucket["strict_pass"] / bucket["total"], 2) if bucket["total"] else 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "set", "id", "category", "question", "history", "answer", "expected_behavior", "required_concepts",
        "missing_required_concepts_v7", "scores_v7", "mean_score_v7", "issues_v7", "root_cause_v7",
        "root_cause_confirmed",
        "required_covered_v5", "required_total_v5", "mode", "error", "generation_error", "api_calls",
        "api_calls_with_usage", "input_tokens", "output_tokens", "total_tokens", "elapsed_seconds",
        "retrieved_rule_ids", "retrieval_gap_candidate", "retrieval_evidence_status", "answer_words", "finish_reasons", "citations",
        "scorer_notes_v7", "manual_review",
    ]
    with args.output.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in failures:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in fields})
    summary = {
        "scorer": "v6",
        "classification_is_candidate_not_adjudicated": True,
        "api_transport_errors_separated_from_guard_validation_exhaustion": True,
        "totals": dict(totals),
        "by_category": by_category,
        "failure_count": len(failures),
        "audit_csv": str(args.output),
    }
    args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"failure_count": len(failures), "summary": str(args.summary), "csv": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()

