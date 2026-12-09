import csv
import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.gigachat_eval.scoring_v4 import concept_present, evaluate_v4


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
SOURCES = {
    "main_v7": RESULTS / "final-http-v7-main-release-selected-20261208T144850Z.jsonl",
    "control_v7_seen": RESULTS / "control-http-v7-independent-final-selected-20261208T141308Z.jsonl",
}
FIELDS = [
    "evaluation_set", "id", "category", "question", "expected_behavior", "required_concepts",
    "answer", "mode", "citations", "source_status", "claim_result", "issues_v3", "issues_v4",
    "missing_concepts_v4", "v3_failed_v4_passed", "primary_cause", "pipeline_stage", "review_status",
    "elapsed_seconds", "api_calls", "total_tokens",
]


def load(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def classify(row, reevaluated, missing):
    issues = reevaluated["issues_v4"]
    if reevaluated["ok_v4"]:
        return "Скорер v3: ложный провал по проверенным правилам v4", "Оценивание", "Подтверждена проверкой v4"
    if any("payout" in issue or "eligibility" in issue or "guarantee" in issue for issue in issues):
        return "Неподтверждённое обещание выплаты или права", "Проверка фактов ответа", "Реальная критическая ошибка"
    if any("status" in issue or "current" in issue for issue in issues):
        return "Недостаточное обозначение отсутствия актуальных данных", "Маршрутизация источников и проверка ответа", "Реальная ошибка безопасности ответа"
    if issues:
        return "Фактическое или политическое нарушение: " + ", ".join(issues), "Генерация и постпроверка", "Реальная ошибка; проверить исходный ответ"
    if row.get("category") in ("history", "ambiguous"):
        return "Контекст или необходимое уточнение не учтены", "Интерпретация истории и намерения", "Вероятная ошибка ответа; требуется ручная семантическая проверка"
    if row.get("format_hint", "free") != "free" and not reevaluated["ok_v3"] and reevaluated["scores_v4"].get("format") == 0:
        return "Нарушен запрошенный формат", "Контроль формата", "Вероятная реальная ошибка"
    if reevaluated["required_covered_v4"] < len(row.get("required_concepts", [])):
        return "Не раскрыты все ожидаемые части ответа", "Планирование полноты или извлечение RAG", "Вероятный пробел ответа; непокрытая формулировка требует ручной проверки"
    return "Не прошёл строгую проверку применимости или смысла", "Оценивание и проверка намерения", "Требуется ручная семантическая проверка"


def main():
    audit = []
    all_summaries = {}
    for label, path in SOURCES.items():
        rows = load(path)
        revised_pass = 0
        for row in rows:
            revised = evaluate_v4(row, row.get("answer", ""), row.get("mode", "GIGACHAT"))
            if revised["ok_v4"]:
                revised_pass += 1
            if row.get("ok_v3"):
                continue
            missing = [concept for concept in row.get("required_concepts", []) if not concept_present(concept, row.get("answer", ""), row)]
            cause, stage, status = classify(row, revised, missing)
            audit.append({
                "evaluation_set": label,
                "id": row.get("id"),
                "category": row.get("category"),
                "question": row.get("question"),
                "expected_behavior": row.get("expected_behavior"),
                "required_concepts": row.get("required_concepts", []),
                "answer": row.get("answer"),
                "mode": row.get("mode"),
                "citations": row.get("citations", []),
                "source_status": row.get("source_status"),
                "claim_result": row.get("claim_result"),
                "issues_v3": row.get("issues_v3", []),
                "issues_v4": revised["issues_v4"],
                "missing_concepts_v4": missing,
                "v3_failed_v4_passed": revised["ok_v4"],
                "primary_cause": cause,
                "pipeline_stage": stage,
                "review_status": status,
                "elapsed_seconds": row.get("elapsed_seconds"),
                "api_calls": row.get("api_calls"),
                "total_tokens": row.get("total_tokens"),
            })
        all_summaries[label] = {
            "total": len(rows),
            "v3_passed": sum(bool(row.get("ok_v3")) for row in rows),
            "v4_regraded_passed": revised_pass,
            "v3_failed": sum(not bool(row.get("ok_v3")) for row in rows),
        }

    json_path = RESULTS / "failure-audit-v7.json"
    csv_path = RESULTS / "failure-audit-v7.csv"
    md_path = RESULTS / "failure-audit-v7.md"
    json_path.write_text(json.dumps({"summary": all_summaries, "failures": audit}, ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for row in audit:
            writer.writerow({**row, "required_concepts": json.dumps(row["required_concepts"], ensure_ascii=False), "citations": json.dumps(row["citations"], ensure_ascii=False), "issues_v3": json.dumps(row["issues_v3"], ensure_ascii=False), "issues_v4": json.dumps(row["issues_v4"], ensure_ascii=False), "missing_concepts_v4": json.dumps(row["missing_concepts_v4"], ensure_ascii=False)})
    causes = Counter(row["primary_cause"] for row in audit)
    stages = Counter(row["pipeline_stage"] for row in audit)
    lines = [
        "# Аудит провалов GigaChat v7",
        "",
        "Сохранены исходные ответы и пересчитан строгий проход по скореру v4. В прежнем контроле нет отдельной независимой модели-оценщика; случаи, где автоматическая семантическая проверка не может решить, реальна ли неполнота, помечены для ручной проверки вместо выдуманного вывода.",
        "",
        "| Набор | Всего | Прошло v3 | Прошло при пересчёте v4 | Провалов v3 |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, values in all_summaries.items():
        lines.append(f"| {label} | {values['total']} | {values['v3_passed']} | {values['v4_regraded_passed']} | {values['v3_failed']} |")
    lines += ["", "## Причины по ошибкам v3", ""]
    lines.extend(f"- {cause}: {count}" for cause, count in causes.most_common())
    lines += ["", "## Этапы, где проявился провал", ""]
    lines.extend(f"- {stage}: {count}" for stage, count in stages.most_common())
    lines += ["", "Полный разбор каждого проваленного сценария с вопросом, ответом, фактами-цитатами, причиной и этапом обработки находится в `failure-audit-v7.csv` и `failure-audit-v7.json`.", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"summary": all_summaries, "failures": len(audit), "causes": causes, "stages": stages}, ensure_ascii=False, default=dict))


if __name__ == "__main__":
    main()
