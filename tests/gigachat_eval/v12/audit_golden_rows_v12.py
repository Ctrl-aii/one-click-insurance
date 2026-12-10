import json
import re
import sys
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
RESULTS = ROOT / "tests" / "gigachat_eval" / "results"
OUTPUT = Path(__file__).resolve().parent
SOURCES = {
    "main": RESULTS / "v11-final-main-selected-20261209T135544Z.jsonl",
    "independent_control_development": RESULTS / "v11-final-independent_control-selected-20261209T140658Z.jsonl",
    "naturalness": RESULTS / "v11-final-naturalness-selected-20261209T141320Z.jsonl",
}
OVERRIDES = json.loads((OUTPUT / "golden_overrides_v12.json").read_text(encoding="utf-8"))["cases"]


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalize(value):
    return re.sub(r"\s+", " ", str(value or "").lower().replace("ё", "е")).strip()


def inspect_case(row):
    identifier = row.get("id", "")
    question = row.get("question", "")
    history = row.get("history", [])
    scope_text = normalize(" ".join([question, *(turn.get("content", "") for turn in history if isinstance(turn, dict))]))
    format_hint = row.get("format_hint")
    structural = []
    scope = []
    if not question.strip():
        structural.append("missing_user_question")
    if not row.get("expected_behavior") and identifier not in OVERRIDES:
        structural.append("missing_expected_behavior")
    if row.get("dataset") != "naturalness" and not isinstance(row.get("required_concepts"), list):
        structural.append("required_concepts_not_a_list")
    if format_hint not in {"checklist", "free", "json", "one_sentence", "short_paragraph", "table", "three_bullets", "two_lines", "yes_no", None}:
        structural.append("unknown_format_hint")
    if not isinstance(history, list) or any(not isinstance(turn, dict) or turn.get("role") not in {"user", "assistant"} or not isinstance(turn.get("content"), str) for turn in history):
        structural.append("invalid_dialogue_history")
    if identifier == "NC-0148" and "расширенн" in " ".join(row.get("required_concepts", [])) and "расширенн" not in scope_text and not re.search(r"сравн|разниц|между тариф", scope_text):
        scope.append("gold_requires_unasked_extended_tariff")
    if identifier == "NC-0168" and any(token in " ".join(row.get("required_concepts", [])) for token in ("1 000", "10 000")) and not re.search(r"ставк|сумм|сколько|максимум|лимит|выплат", scope_text):
        scope.append("gold_requires_unasked_rates_or_caps")
    citation_ids = [item.get("rule_id") for item in row.get("citations", []) if isinstance(item, dict)]
    if len(citation_ids) != len(set(citation_ids)):
        structural.append("duplicate_retrieved_rule")
    override = OVERRIDES.get(identifier)
    status = "corrected_gold" if override else "structural_checks_only"
    return {
        "id": identifier,
        "category": row.get("category"),
        "dataset": row.get("dataset"),
        "question": question,
        "history": history,
        "expected_behavior_v11": row.get("expected_behavior"),
        "required_concepts_v11": row.get("required_concepts", []),
        "format_hint_v11": format_hint,
        "scope_flags_v12": scope,
        "structural_flags_v12": structural,
        "gold_override_v12": override,
        "audit_status_v12": status,
    }


def main():
    results = []
    summary = {"method": "Automated consistency audit of all frozen v11 scenario records. Gold changes are sidecar-only; source datasets are preserved.", "runs": {}}
    for name, source in SOURCES.items():
        rows = read_jsonl(source)
        audited = [inspect_case({**row, "dataset": name}) for row in rows]
        identifiers = [row["id"] for row in audited]
        duplicate_ids = sorted(identifier for identifier, count in Counter(identifiers).items() if count > 1)
        flags = Counter(flag for row in audited for flag in row["scope_flags_v12"] + row["structural_flags_v12"])
        target = OUTPUT / f"{name}-golden-audit-v12.jsonl"
        target.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in audited), encoding="utf-8")
        summary["runs"][name] = {
            "count": len(rows),
            "unique_ids": len(set(identifiers)),
            "duplicate_ids": duplicate_ids,
            "records_with_scope_flags": sum(bool(row["scope_flags_v12"]) for row in audited),
            "records_with_structural_flags": sum(bool(row["structural_flags_v12"]) for row in audited),
            "scope_flag_counts": dict(flags),
            "corrected_gold_overrides": sum(row["audit_status_v12"] == "corrected_gold" for row in audited),
            "audit_file": str(target.relative_to(ROOT)),
            "audit_scope": "question, history structure, stated format, required-concept scope, and presence of corrected case contracts",
        }
        if name == "independent_control_development":
            generated = {int(row["id"].split("-")[1]): row for row in rows if re.fullmatch(r"NC-\d{4}", row.get("id", "")) and int(row["id"].split("-")[1]) <= 240}
            pairs = []
            for first in range(1, 241, 2):
                left = generated.get(first)
                right = generated.get(first + 1)
                if left and right:
                    pairs.append({
                        "ids": [left["id"], right["id"]],
                        "same_required_concepts": left.get("required_concepts") == right.get("required_concepts"),
                        "same_expected_behavior": left.get("expected_behavior") == right.get("expected_behavior"),
                        "left_question": left.get("question"),
                        "right_question": right.get("question"),
                    })
            summary["runs"][name]["pair_authoring_audit"] = {
                "newly_authored_pair_count": len(pairs),
                "pairs_sharing_both_gold_fields": sum(item["same_required_concepts"] and item["same_expected_behavior"] for item in pairs),
                "pairs": pairs,
            }
        results.extend(audited)
    (OUTPUT / "golden-audit-summary-v12.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
