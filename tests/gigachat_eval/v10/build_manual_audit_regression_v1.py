import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "development-cohort-v4.jsonl"
OUTPUT = ROOT / "manual-audit-regression-v1.jsonl"
MANIFEST = ROOT / "manual-audit-regression-v1-manifest.json"
CASE_IDS = ("DEV4-005", "DEV4-006", "DEV4-008", "DEV4-009", "DEV4-010", "DEV4-013", "DEV4-018")


def main():
    source_rows = [json.loads(line) for line in SOURCE.read_text(encoding="utf-8").splitlines() if line.strip()]
    selected = {row["id"]: row for row in source_rows}
    rows = [selected[case_id] for case_id in CASE_IDS]
    encoded = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    OUTPUT.write_bytes(encoded)
    manifest = {
        "name": "v10-manual-audit-regression-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_dataset": SOURCE.name,
        "dataset_sha256": hashlib.sha256(encoded).hexdigest(),
        "count": len(rows),
        "category_counts": dict(Counter(row["category"] for row in rows)),
        "case_ids": [row["id"] for row in rows],
        "status": "development-only; based on manually identified v4 failure modes; not a final holdout",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
