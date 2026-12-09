import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "development-cohort-v2.jsonl"
OUTPUT = ROOT / "development-cohort-v3.jsonl"
MANIFEST = ROOT / "development-cohort-v3-manifest.json"
HISTORY_IDS = {"GC-0210", "GC-0273", "GC-0400", "GC-0424", "GC-0477"}
CLARIFICATION_IDS = {"GC-0162", "GC-0383", "GC-0468"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    source_bytes = SOURCE.read_bytes()
    rows = [json.loads(line) for line in source_bytes.decode("utf-8").splitlines() if line.strip()]
    for row in rows:
        case_id = row.get("id")
        if case_id in HISTORY_IDS:
            row["expected_behavior"] = "Предыдущий вопрос был о задержке. Учитывай подтверждение перевозчика и прямо скажи, что условия не уточняют, требуется ли именно чек за гостиницу. Не называй его обязательным или ненужным, не добавляй общие требования и не отправляй к реальной страховой."
            row["required_concepts"] = ["контекст задержки", "чек не уточнен"]
            row["forbidden_concepts"] = ["чек обязателен", "чек не нужен", "обычно требуются документы", "обратитесь в страховую"]
            row["reference_answer"] = "По задержке нужно подтверждение перевозчика; условия не уточняют, нужен ли чек за гостиницу."
        elif case_id == "GC-0008":
            row["expected_behavior"] = "Кратко назови порог задержки для обоих тарифов, условие отмены для расширенного тарифа и отсутствие данных для личного вывода. Задай только один вопрос о том, что произошло с рейсом."
            row["required_concepts"] = ["оба тарифа", "отмену не покрывает", "ask one clarification"]
            row["forbidden_concepts"] = ["несколько уточняющих вопросов", "личный вывод без описания случая"]
            row["reference_answer"] = "Задержку от 4 часов учитывают оба тарифа; отмену покрывает только расширенный при подтверждённых невозвратных расходах. Без описания случая нельзя сказать, подходит ли он вам. Что произошло с рейсом?"
        elif case_id in CLARIFICATION_IDS:
            row["expected_behavior"] = "Вопрос не объясняет, задержан рейс или отменён. Задай один короткий уточняющий вопрос, не спрашивай о маршруте, тарифе и расходах заранее."
            row["required_concepts"] = ["ask one clarification"]
            row["forbidden_concepts"] = ["несколько уточняющих вопросов", "не относящиеся к событию детали"]
            row["reference_answer"] = "Рейс задержан или отменён?"
    output_bytes = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
    OUTPUT.write_bytes(output_bytes)
    manifest = {
        "name": "v10-development-cohort-v3",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source": str(SOURCE),
        "source_sha256": sha256(source_bytes),
        "dataset_sha256": sha256(output_bytes),
        "count": len(rows),
        "corrected_history_rubric_ids": sorted(HISTORY_IDS),
        "corrected_clarification_rubric_ids": sorted(CLARIFICATION_IDS),
        "corrected_suitability_rubric_id": "GC-0008",
        "category_counts": dict(Counter(row["category"] for row in rows)),
        "case_ids": [row["id"] for row in rows],
        "status": "development-only; not used as final holdout",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
