import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
EVAL_ROOT = ROOT / "tests" / "gigachat_eval"
OUTPUT = EVAL_ROOT / "v13"
HOLDOUT_SOURCE = EVAL_ROOT / "independent_control_v8.jsonl"
NATURALNESS_SOURCE = EVAL_ROOT / "manual_naturalness_v1.jsonl"
MAIN_SIZE = 2000


def load_jsonl(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def case_key(row):
    question = " ".join(str(row.get("question") or "").split()).casefold()
    history = row.get("history") or []
    normalized_history = [
        {
            "role": str(turn.get("role") or "").casefold(),
            "content": " ".join(str(turn.get("content") or "").split()).casefold(),
        }
        for turn in history
        if isinstance(turn, dict)
    ] if isinstance(history, list) else []
    return question, json.dumps(normalized_history, ensure_ascii=False, sort_keys=True)


def source_files():
    selected = []
    for path in sorted(EVAL_ROOT.rglob("*.jsonl")):
        relative = path.relative_to(EVAL_ROOT)
        if "results" in relative.parts or relative.parts[0] in {"v9_full_package", "v13"}:
            continue
        selected.append(path)
    return selected


def sanitize(row, identifier, source):
    return {
        "id": identifier,
        "source_id": str(row.get("id") or ""),
        "source_file": source,
        "category": str(row.get("category") or "uncategorized"),
        "question": str(row.get("question") or "").strip(),
        "history": row.get("history") if isinstance(row.get("history"), list) else [],
        "expected_behavior": str(row.get("expected_behavior") or ""),
        "required_concepts": row.get("required_concepts") if isinstance(row.get("required_concepts"), list) else [],
        "forbidden_concepts": row.get("forbidden_concepts") if isinstance(row.get("forbidden_concepts"), list) else [],
        "format_hint": str(row.get("format_hint") or "free"),
    }


def balanced(rows, limit):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["category"]].append(row)
    categories = sorted(grouped)
    selected = []
    while len(selected) < min(limit, len(rows)):
        changed = False
        for category in categories:
            if grouped[category] and len(selected) < limit:
                selected.append(grouped[category].pop(0))
                changed = True
        if not changed:
            break
    return selected


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    holdout_rows = load_jsonl(HOLDOUT_SOURCE)
    naturalness_rows = load_jsonl(NATURALNESS_SOURCE)
    holdout_keys = {case_key(row) for row in holdout_rows}
    naturalness_keys = {case_key(row) for row in naturalness_rows}
    candidates = []
    seen = set()
    source_hashes = {}
    duplicate_count = 0
    for path in source_files():
        relative = path.relative_to(EVAL_ROOT).as_posix()
        source_hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        if path in {HOLDOUT_SOURCE, NATURALNESS_SOURCE}:
            continue
        for row in load_jsonl(path):
            question = row.get("question")
            if not isinstance(question, str) or not question.strip():
                continue
            key = case_key(row)
            if key in holdout_keys or key in naturalness_keys or key in seen:
                duplicate_count += 1
                continue
            seen.add(key)
            candidates.append(sanitize(row, "", relative))
    selected = balanced(candidates, MAIN_SIZE)
    if len(selected) != MAIN_SIZE:
        raise RuntimeError(f"Need {MAIN_SIZE} existing unique development cases; found {len(selected)}.")
    for index, row in enumerate(selected, 1):
        row["id"] = f"V13-M{index:04d}"
    holdout = [sanitize(row, f"V13-C{index:04d}", HOLDOUT_SOURCE.relative_to(EVAL_ROOT).as_posix()) for index, row in enumerate(holdout_rows, 1)]
    naturalness = [sanitize(row, f"V13-N{index:03d}", NATURALNESS_SOURCE.relative_to(EVAL_ROOT).as_posix()) for index, row in enumerate(naturalness_rows, 1)]
    write_jsonl(OUTPUT / "main-2000.jsonl", selected)
    write_jsonl(OUTPUT / "control-300.jsonl", holdout)
    write_jsonl(OUTPUT / "naturalness-30.jsonl", naturalness)
    manifest = {
        "version": "v13-agent-tools",
        "scenario_origin": "existing project evaluation corpora only; no scenarios generated",
        "development_count": len(selected),
        "control_count": len(holdout),
        "naturalness_count": len(naturalness),
        "development_unique_by_question_and_history": len({case_key(row) for row in selected}) == len(selected),
        "control_unique_by_question_and_history": len({case_key(row) for row in holdout}) == len(holdout),
        "development_control_overlap": len({case_key(row) for row in selected} & {case_key(row) for row in holdout}),
        "naturalness_overlap_with_development": len({case_key(row) for row in naturalness} & {case_key(row) for row in selected}),
        "development_categories": dict(sorted(Counter(row["category"] for row in selected).items())),
        "control_categories": dict(sorted(Counter(row["category"] for row in holdout).items())),
        "naturalness_categories": dict(sorted(Counter(row["category"] for row in naturalness).items())),
        "deduplicated_rows_excluded": duplicate_count,
        "control_source": HOLDOUT_SOURCE.relative_to(EVAL_ROOT).as_posix(),
        "naturalness_source": NATURALNESS_SOURCE.relative_to(EVAL_ROOT).as_posix(),
        "source_sha256": source_hashes,
        "warning": "The control split is disjoint from v13 development by normalized question and history. It is an existing historical control set, not a newly created or never-before-seen set.",
    }
    (OUTPUT / "corpus-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: manifest[key] for key in ("development_count", "control_count", "naturalness_count", "development_control_overlap", "development_categories", "control_categories")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
