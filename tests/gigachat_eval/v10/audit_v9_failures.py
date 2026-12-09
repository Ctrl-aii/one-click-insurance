import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.scoring_v4 import concept_present, format_valid, relevant


ROOT = Path(__file__).resolve().parents[1] / "v9"
SOURCE = ROOT / "results" / "final-v9-all.json"


def diagnose(row):
    answer = str(row.get("answer") or "")
    missing = [concept for concept in row.get("required_concepts", []) if not concept_present(concept, answer, row)]
    issues = row.get("issues_v4", [])
    error = row.get("error")
    generation_error = row.get("generation_error")
    if error:
        root = "terminal_validation" if "GigaChatError" in error else "terminal_api_or_runtime"
    elif generation_error and row.get("mode") == "FALLBACK":
        root = "guard_rejected_model_output_fallback"
    elif issues:
        root = "policy_or_current_information_check"
    elif missing:
        root = "required_concept_not_detected"
    elif not relevant(row, answer):
        root = "topic_relevance_check"
    elif not format_valid(row, answer):
        root = "format_check"
    else:
        root = "strict_failure_review"
    usage = row.get("api_usage", [])
    return {
        "root_cause_bucket": root,
        "missing_required_concepts": missing,
        "issues_v4": issues,
        "rag_rule_ids": [item.get("rule_id") for item in row.get("citations", [])],
        "finish_reasons": [item.get("finish_reason") for item in usage],
        "model_calls_with_usage": len(usage),
        "answer_words": len(answer.split()),
        "automatic_note": "Автоматический диагноз не является ручным подтверждением фактической ошибки.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "results" / "v9-failure-audit.csv")
    args = parser.parse_args()
    data = json.loads(args.source.read_text(encoding="utf-8"))
    fields = [
        "set", "id", "category", "question", "history", "answer", "expected_behavior", "required_concepts",
        "missing_required_concepts", "scores_v4", "issues_v4", "error", "generation_error", "mode",
        "root_cause_bucket", "rag_rule_ids", "finish_reasons", "api_calls", "api_usage", "input_tokens",
        "output_tokens", "total_tokens", "elapsed_seconds", "answer_words", "automatic_note", "manual_review",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for set_name in ("main", "control"):
            for row in data[f"{set_name}_rows"]:
                if row.get("ok_v4"):
                    continue
                writer.writerow({**row, "set": set_name, **diagnose(row), "manual_review": "needs review"})
    print(json.dumps({"output": str(args.output), "failed_rows": sum(len([row for row in data[f"{name}_rows"] if not row.get("ok_v4")]) for name in ("main", "control"))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
