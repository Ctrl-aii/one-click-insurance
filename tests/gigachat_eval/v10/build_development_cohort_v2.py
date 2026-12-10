import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "development-cohort.jsonl"
OUTPUT = ROOT / "development-cohort-v2.jsonl"
MANIFEST = ROOT / "development-cohort-v2-manifest.json"
HISTORY_IDS = {"GC-0210", "GC-0273", "GC-0400", "GC-0424", "GC-0477"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    source_bytes = SOURCE.read_bytes()
    rows = [json.loads(line) for line in source_bytes.decode("utf-8").splitlines() if line.strip()]
    for row in rows:
        if row.get("id") not in HISTORY_IDS:
            continue
        row["expected_behavior"] = "Предыдущий вопрос был о задержке. Учитывай подтверждение перевозчика и прямо скажи, что условия не уточняют, требуется ли именно чек за гостиницу. Не называй его обязательным или ненужным, не добавляй общие требования и не отправляй к реальной страховой."
        row["required_concepts"] = ["контекст задержки", "чек не уточнен"]
        row["forbidden_concepts"] = ["чек обязателен", "чек не нужен", "обычно требуются документы", "обратитесь в страховую"]
        row["reference_answer"] = "По задержке нужно подтверждение перевозчика; условия не уточняют, нужен ли чек за гостиницу."
    output_bytes = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    OUTPUT.write_bytes(output_bytes)
    manifest = {
        "name": "v10-development-cohort-v2",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source": str(SOURCE),
        "source_sha256": sha256(source_bytes),
        "dataset_sha256": sha256(output_bytes),
        "count": len(rows),
        "corrected_rubric_ids": sorted(HISTORY_IDS),
        "rationale": "Five history examples incorrectly required cancellation and expense concepts although their context is a flight delay.",
        "category_counts": dict(Counter(row["category"] for row in rows)),
        "case_ids": [row["id"] for row in rows],
        "status": "development-only; not used as final holdout",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
