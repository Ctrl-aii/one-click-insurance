import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "results" / "v9-main-rescored-v5.jsonl"
OUTPUT = ROOT / "development-cohort.jsonl"
MANIFEST = ROOT / "development-cohort-manifest.json"
FIELDS = (
    "id",
    "category",
    "question",
    "history",
    "expected_behavior",
    "required_concepts",
    "forbidden_concepts",
    "format_hint",
)


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=80)
    parser.add_argument("--exclude-ids", nargs="*", default=[])
    args = parser.parse_args()
    source = load_rows(SOURCE)
    excluded = set(args.exclude_ids)
    candidates = [row for row in source if not row.get("ok_v5") and row.get("mode") != "ERROR" and row.get("id") not in excluded]
    grouped = defaultdict(list)
    for row in candidates:
        grouped[row.get("category", "unknown")].append(row)
    selected = []
    categories = sorted(grouped)
    while len(selected) < min(args.count, len(candidates)):
        advanced = False
        for category in categories:
            if grouped[category] and len(selected) < args.count:
                selected.append(grouped[category].pop(0))
                advanced = True
        if not advanced:
            break
    cases = [{field: row[field] for field in FIELDS if field in row} for row in selected]
    OUTPUT.write_text("".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8")
    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": str(SOURCE),
        "selection": "v9 main-set strict failures, API/runtime errors excluded, round-robin by category",
        "excluded_ids": sorted(excluded),
        "count": len(cases),
        "case_ids": [case["id"] for case in cases],
        "category_counts": dict(Counter(case["category"] for case in cases)),
        "output": str(OUTPUT),
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
