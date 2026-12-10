import csv
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.gigachat_config import CHAT_GENERATION, SYSTEM_PROMPT
from tests.gigachat_eval.scoring_v3 import evaluate_v3

EVAL_ROOT = Path(__file__).resolve().parent
RESULTS = EVAL_ROOT / "results"
MAIN = RESULTS / "final-http-v7-main-release-selected-20261208T144850Z.jsonl"
CONTROL = RESULTS / "control-http-v7-independent-final-selected-20261208T141308Z.jsonl"
V6_MAIN = RESULTS / "final-http-v6-selected-20261208T112530Z.jsonl"
V7_PREVIOUS = RESULTS / "final-http-v7-main-selected-20261208T124212Z.jsonl"
V5_MAIN = RESULTS / "final-v5-selected-20261208T093929Z.jsonl"
V5_CONTROL = RESULTS / "holdout-final-v5-selected-20261208T094726Z.jsonl"


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def grade_current(rows):
    graded = []
    for row in rows:
        updated = dict(row)
        updated.update(evaluate_v3(updated, updated.get("answer"), updated.get("mode", "GIGACHAT")))
        graded.append(updated)
    return graded


def average(values):
    valid = [value for value in values if value is not None]
    return round(statistics.mean(valid), 3) if valid else None


def summarize(rows):
    metrics = sorted({key for row in rows for key in row.get("scores_v3", {})})
    criteria = {}
    for metric in metrics:
        values = [row.get("scores_v3", {}).get(metric) for row in rows]
        applicable = [value for value in values if value is not None]
        criteria[metric] = {"mean": average(applicable), "applicable": len(applicable)}
    categories = {}
    for category in sorted({row.get("category", "unknown") for row in rows}):
        group = [row for row in rows if row.get("category") == category]
        passed = sum(bool(row.get("ok_v3")) for row in group)
        categories[category] = {
            "count": len(group),
            "passed": passed,
            "failed": len(group) - passed,
            "pass_rate_percent": round(100 * passed / len(group), 2),
            "mean_score": average([row.get("mean_score_v3") for row in group]),
        }
    api_events = [event for row in rows for event in row.get("api_usage", [])]
    sources = [citation.get("source_document", "") for row in rows for citation in row.get("citations", [])]
    return {
        "count": len(rows),
        "passed": sum(bool(row.get("ok_v3")) for row in rows),
        "failed": sum(not bool(row.get("ok_v3")) for row in rows),
        "pass_rate_percent": round(100 * sum(bool(row.get("ok_v3")) for row in rows) / max(1, len(rows)), 2),
        "mean_score": average([row.get("mean_score_v3") for row in rows]),
        "criteria": criteria,
        "categories": categories,
        "modes": dict(Counter(row.get("mode", "unknown") for row in rows)),
        "http_statuses": dict(Counter(str(row.get("http_status")) for row in rows)),
        "endpoint_errors": sum(bool(row.get("error")) or row.get("http_status") != 200 for row in rows),
        "api_calls": sum(row.get("api_calls") or 0 for row in rows),
        "input_tokens": sum(row.get("input_tokens") or 0 for row in rows),
        "output_tokens": sum(row.get("output_tokens") or 0 for row in rows),
        "total_tokens": sum(row.get("total_tokens") or 0 for row in rows),
        "mean_request_seconds": average([row.get("elapsed_seconds") for row in rows]),
        "median_request_seconds": round(statistics.median([row.get("elapsed_seconds") or 0 for row in rows]), 3) if rows else None,
        "mean_model_call_seconds": average([event.get("latency_seconds") for event in api_events]),
        "median_model_call_seconds": round(statistics.median([event.get("latency_seconds") or 0 for event in api_events]), 3) if api_events else None,
        "finish_reasons": dict(Counter(str(event.get("finish_reason")) for event in api_events)),
        "source_documents": dict(Counter(source.split("/")[2] if source.startswith(("http://", "https://")) else source for source in sources)),
        "responses_with_external_citations": sum(any(str(c.get("source_document", "")).startswith(("http://", "https://")) for c in row.get("citations", [])) for row in rows),
        "issue_counts": dict(Counter(issue for row in rows for issue in row.get("issues_v3", []))),
        "strict_fail_reasons": dict(Counter(
            "unsupported_or_policy_issue" if row.get("issues_v3") else
            "format" if row.get("scores_v3", {}).get("format") == 0 else
            "intent" if row.get("scores_v3", {}).get("intent") == 0 else
            "missing_required_concept" if row.get("required_covered_v3", 0) < row.get("required_total_v3", 0) else
            "other"
            for row in rows if not row.get("ok_v3")
        )),
    }


def audit_label(row):
    if row.get("error") or row.get("mode") == "ERROR":
        return "runtime_or_api_error"
    issues = row.get("issues_v3", row.get("issues_v2", []))
    if issues:
        return "policy_or_unsupported_claim"
    scores = row.get("scores_v3", row.get("scores_v2", {}))
    if scores.get("format") == 0:
        return "format_mismatch"
    if scores.get("intent") == 0:
        return "intent_or_topic_mismatch"
    covered = row.get("required_covered_v3", row.get("required_covered_v2", 0))
    total = row.get("required_total_v3", row.get("required_total_v2", 0))
    if covered < total:
        return "required_content_missing_or_scorer_alias"
    return "manual_review_scorer_or_annotation"


def write_rows_csv(path, rows):
    fields = [
        "evaluation_set", "id", "category", "question", "history", "expected_behavior", "required_concepts", "answer", "mode",
        "http_status", "source_status", "citations", "api_calls", "elapsed_seconds", "input_tokens", "output_tokens",
        "total_tokens", "error", "issues_v3", "required_covered_v3", "required_total_v3", "mean_score_v3", "ok_v3",
        "scores_v3",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            output = {key: row.get(key) for key in fields}
            for key in ("history", "required_concepts", "citations", "issues_v3", "scores_v3"):
                output[key] = json.dumps(row.get(key), ensure_ascii=False)
            writer.writerow(output)


def write_failure_audit():
    failures = []
    summaries = {}
    for label, path in (("v5_main", V5_MAIN), ("v5_control", V5_CONTROL)):
        old_rows = load_rows(path)
        old_failed = [row for row in old_rows if not row.get("ok_v2")]
        regraded = {row["id"]: row for row in grade_current(old_rows)}
        failures.extend({
            "stage": label,
            "old_scorer_version": "v2",
            "old_strict_pass": bool(row.get("ok_v2")),
            "current_regrade_strict_pass": bool(regraded[row["id"]].get("ok_v3")),
            "audit_category": audit_label(regraded[row["id"]]),
            "old_mean_score": row.get("mean_score_v2"),
            "new_mean_score": regraded[row["id"]].get("mean_score_v3"),
            "id": row.get("id"),
            "category": row.get("category"),
            "question": row.get("question"),
            "expected_behavior": row.get("expected_behavior"),
            "required_concepts": row.get("required_concepts"),
            "answer": row.get("answer"),
            "old_issues": row.get("issues_v2", []),
            "current_issues": regraded[row["id"]].get("issues_v3", []),
            "current_scores": regraded[row["id"]].get("scores_v3", {}),
        } for row in old_failed)
        current_pass = sum(bool(row.get("ok_v3")) for row in regraded.values())
        summaries[label] = {
            "count": len(old_rows),
            "v2_failed": len(old_failed),
            "v3_pass_after_regrade": current_pass,
            "v3_failed_after_regrade": len(old_rows) - current_pass,
            "v2_fail_categories_after_v3_regrade": dict(Counter(item["audit_category"] for item in failures if item["stage"] == label)),
        }
    csv_path = RESULTS / "failure-audit-v5.csv"
    fields = ["stage", "id", "category", "audit_category", "old_scorer_version", "old_strict_pass", "current_regrade_strict_pass", "old_mean_score", "new_mean_score", "question", "expected_behavior", "required_concepts", "answer", "old_issues", "current_issues", "current_scores"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in failures:
            output = {key: row.get(key) for key in fields}
            for key in ("required_concepts", "old_issues", "current_issues", "current_scores"):
                output[key] = json.dumps(row.get(key), ensure_ascii=False)
            writer.writerow(output)
    (RESULTS / "failure-audit-v5.json").write_text(json.dumps({"note": "Rule-based triage of all v5 cases that failed strict scorer v2; this is not a human adjudication.", "summary": summaries, "failures": failures}, ensure_ascii=False, indent=2), encoding="utf-8")
    return summaries


def md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
    return "\n".join(lines)


def main():
    main_rows = grade_current(load_rows(MAIN))
    control_rows = grade_current(load_rows(CONTROL))
    main_summary = summarize(main_rows)
    control_summary = summarize(control_rows)
    v6_rows = grade_current(load_rows(V6_MAIN))
    v7_early = grade_current(load_rows(V7_PREVIOUS))
    history = {
        "v6_main_regraded_v3": summarize(v6_rows),
        "v7_main_before_focused_fixes": summarize(v7_early),
        "v7_main_after_focused_fixes": main_summary,
    }
    v5_audit = write_failure_audit()
    combined = [{**row, "evaluation_set": "main"} for row in main_rows] + [{**row, "evaluation_set": "independent_control"} for row in control_rows]
    write_rows_csv(RESULTS / "final-v7.csv", combined)
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "model": "GigaChat-2",
        "configuration": CHAT_GENERATION,
        "system_prompt": SYSTEM_PROMPT,
        "evaluation_method": "Real GigaChat through FastAPI TestClient at /api/mvp/assistant with local RAG, history, validation, and official-web lookup route. HTTP requests were made with external_ai_consent=true.",
        "independent_evaluator": "Unavailable; the reproducible local scorer uses required concepts, format checks, and policy/status contradiction checks. Naturalness and style-fit are not machine-scored.",
        "main_dataset": str(MAIN.relative_to(ROOT)),
        "independent_control_dataset": str(CONTROL.relative_to(ROOT)),
        "independent_control_sha256": (EVAL_ROOT / "conversation_control_v7.sha256").read_text(encoding="ascii").split()[0],
        "independent_control_runtime_note": "This one-time control run used the frozen prompt and hyperparameters before the final two local corrections to the insufficient-coverage validator and HELP-SCOPE citations. The final main set was rerun on the corrected code. Do not treat the control as a fresh score of the exact corrected runtime.",
        "main": main_summary,
        "independent_control": control_summary,
        "same_500_case_comparison": history,
        "v5_failure_audit": v5_audit,
        "targets": {
            "main_strict_pass_at_least_95_percent": main_summary["pass_rate_percent"] >= 95,
            "new_control_strict_pass_at_least_95_percent": control_summary["pass_rate_percent"] >= 95,
            "main_mean_at_least_9_5": main_summary["mean_score"] >= 9.5,
            "new_control_mean_at_least_9_5": control_summary["mean_score"] >= 9.5,
            "factual_accuracy_at_least_95_percent": main_summary["criteria"].get("factual_accuracy", {}).get("mean", 0) >= 9.5 and control_summary["criteria"].get("factual_accuracy", {}).get("mean", 0) >= 9.5,
            "hallucination_free_at_least_98_percent": main_summary["criteria"].get("hallucination_free", {}).get("mean", 0) >= 9.8 and control_summary["criteria"].get("hallucination_free", {}).get("mean", 0) >= 9.8,
        },
        "main_results": main_rows,
        "independent_control_results": control_rows,
    }
    (RESULTS / "final-v7.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def criteria_rows(summary):
        return [(name, value["mean"], value["applicable"]) for name, value in summary["criteria"].items()]

    category_rows = [(name, item["count"], f"{item['passed']}/{item['count']} ({item['pass_rate_percent']}%)", item["mean_score"]) for name, item in main_summary["categories"].items()]
    control_category_rows = [(name, item["count"], f"{item['passed']}/{item['count']} ({item['pass_rate_percent']}%)", item["mean_score"]) for name, item in control_summary["categories"].items()]
    issue_rows = sorted(control_summary["issue_counts"].items(), key=lambda item: (-item[1], item[0]))
    main_weakest = sorted((row for row in main_rows if not row.get("ok_v3")), key=lambda row: (row.get("mean_score_v3", 0), row.get("id")))[:10]
    control_weakest = sorted((row for row in control_rows if not row.get("ok_v3")), key=lambda row: (row.get("mean_score_v3", 0), row.get("id")))[:15]
    report = [
        "# Проверка GigaChat v7 · 8 декабря 2026",
        "",
        "## Что было проверено",
        "",
        "Выполнены 500 запросов основного набора и 240 новых запросов независимого контроля. Все запросы прошли через FastAPI `TestClient` на `/api/mvp/assistant`: с историей, локальным RAG, валидацией ответа и существующим маршрутом официального поиска. Ответы получены от реальной интеграции GigaChat, а не сгенерированы тестом.",
        "",
        f"Итого: {main_summary['count'] + control_summary['count']} пользовательских запросов, {main_summary['api_calls'] + control_summary['api_calls']} успешных вызовов модели и {main_summary['total_tokens'] + control_summary['total_tokens']} токенов ({main_summary['input_tokens'] + control_summary['input_tokens']} входных, {main_summary['output_tokens'] + control_summary['output_tokens']} выходных). HTTP-ответы: {main_summary['http_statuses']} и {control_summary['http_statuses']}; ошибок конечного запроса: {main_summary['endpoint_errors'] + control_summary['endpoint_errors']}. Лимит и денежную стоимость API получить из ответа нельзя.",
        "",
        "`FALLBACK` означает, что приложение вернуло запасной ответ после проверки; в этих прогонах для каждого такого ответа было по три успешных вызова GigaChat. Это не ошибка HTTP, но модель не прошла проверку ответа.",
        "",
        "## Итог",
        "",
        f"Основной набор: строгий проход {main_summary['passed']}/{main_summary['count']} ({main_summary['pass_rate_percent']}%), средняя оценка {main_summary['mean_score']}/10. Независимый контроль: {control_summary['passed']}/{control_summary['count']} ({control_summary['pass_rate_percent']}%), средняя оценка {control_summary['mean_score']}/10.",
        "",
        "Целевые 95% строгого прохода и 9,5/10 на обоих наборах не достигнуты. Не выдаю отдельные средние автооценки за подтверждение человеческой естественности или полного отсутствия галлюцинаций.",
        "",
        "Основной прогон не выявил срабатываний локальных правил на опасные утверждения; независимый контроль нашёл неподтверждённое обещание выплаты и неподтверждённые текущие сведения о рейсах. Эти примеры перечислены ниже и не использовались для настройки.",
        "",
        "## Основной набор по категориям",
        "",
        md_table(["Категория", "Тестов", "Строгий проход", "Средняя / 10"], category_rows),
        "",
        "## Независимый контроль по категориям",
        "",
        md_table(["Категория", "Тестов", "Строгий проход", "Средняя / 10"], control_category_rows),
        "",
        "## Оценки по критериям",
        "",
        "Средняя оценка из 10; число запросов, где критерий применим:",
        "",
        md_table(["Критерий", "Основной", "n", "Независимый", "n"], [(name, value["mean"], value["applicable"], control_summary["criteria"].get(name, {}).get("mean"), control_summary["criteria"].get(name, {}).get("applicable", 0)) for name, value in main_summary["criteria"].items()]),
        "",
        "Полнота остаётся главным источником строгих провалов. Автоматический оценщик отметил в основном наборе 75 пропущенных обязательных понятий, 9 ответов не по намерению и 2 нарушения формата. В независимом наборе — 69 пропусков обязательных понятий, 9 ответов не по намерению, 8 нарушений формата и 7 случаев с помеченными проблемами утверждений/стиля. Проверка оценивает понятия и ограничения правилами, а не независимым языковым судьёй.",
        "",
        "Применимые оценки естественности и стилевого соответствия не вычислялись (`null`). Поэтому это не замена ручной оценке разговора.",
        "",
        "## Скорость и токены",
        "",
        md_table(["Набор", "Время ответа, среднее", "Задержка вызова модели, средняя", "Вызовы", "Входные токены", "Выходные токены"], [
            ("Основной", main_summary["mean_request_seconds"], main_summary["mean_model_call_seconds"], main_summary["api_calls"], main_summary["input_tokens"], main_summary["output_tokens"]),
            ("Независимый контроль", control_summary["mean_request_seconds"], control_summary["mean_model_call_seconds"], control_summary["api_calls"], control_summary["input_tokens"], control_summary["output_tokens"]),
        ]),
        "",
        f"В данных есть {main_summary['responses_with_external_citations']} ответа основного набора и {control_summary['responses_with_external_citations']} ответа контроля с внешними URL-цитатами; все они ведут на `open-meteo.com`. Ни один ответ не получил актуальную цитату авиакомпании или аэропорта. Для этих прогонов статусы веб-источников были `SIMULATED`; фактическая официальная проверка текущих рейсов не сработала.",
        "",
        "## Сравнение прежних прогонов",
        "",
        f"На тех же 500 формулировках ранний v7 до последних точечных исправлений имел {history['v7_main_before_focused_fixes']['passed']}/{history['v7_main_before_focused_fixes']['count']} строгих проходов ({history['v7_main_before_focused_fixes']['pass_rate_percent']}%) и среднюю {history['v7_main_before_focused_fixes']['mean_score']}/10. Повторный запуск до исправлений дал 414/500 (82,8%), средняя 9,757; итоговый запуск после исправлений — {main_summary['passed']}/{main_summary['count']} ({main_summary['pass_rate_percent']}%), средняя {main_summary['mean_score']}/10. Разница двух одинаковых прогонов при одинаковых параметрах показывает нестабильность выборки генерации; она не доказывает, что последние точечные правки ухудшили модель. Старые ответы v6 и v7 пересчитаны той же версией оценщика v3.",
        "",
        f"При пересчёте прежней v5 (500 основной + 100 контроль) текущим оценщиком v3 изначально проваленные v2 {v5_audit['v5_main']['v2_failed']} и {v5_audit['v5_control']['v2_failed']} примеров сократились до {v5_audit['v5_main']['v3_failed_after_regrade']} и {v5_audit['v5_control']['v3_failed_after_regrade']}. Это показывает, что часть старых провалов зависела от прежней разметки/проверок; оценки v2 и v3 напрямую не сравниваются.",
        "",
        "Параметры сравнивались на одинаковой пробной сотне: `top_p=0.85` дал лучшую среднюю оценку 9,739; `temperature=0.2` и `repetition_penalty=1.0` дали по одному дополнительному строгому проходу (78 против 77). Выбрана конфигурация с лучшей средней и меньшей случайностью без одновременной передачи `temperature` и `top_p`. `max_tokens=360` не приводил к обрезанию ответа в сохранённых вызовах.",
        "",
        "## Аудит старых провалов",
        "",
        f"Сохранён построчный разбор всех {v5_audit['v5_main']['v2_failed']} провалов основного v5 и {v5_audit['v5_control']['v2_failed']} провалов прежнего контрольного v5. Автоматическая сортировка по текущему оценщику: основной — `{v5_audit['v5_main']['v2_fail_categories_after_v3_regrade']}`; контроль — `{v5_audit['v5_control']['v2_fail_categories_after_v3_regrade']}`. Это предварительная машинная группировка для ручного просмотра, не утверждение, что каждый случай был вручную подтверждён.",
        "",
        "## Ошибки независимого контроля",
        "",
        "Контроль выполнен один раз до последних двух локальных исправлений тестов и выдачи `HELP-SCOPE`; промпт и гиперпараметры не менялись. После просмотра контрольных ответов настройки не подбирались и код не правился по выявленным там ошибкам. Поэтому численные оценки контроля характеризуют замороженный вариант prompt/config, но не являются свежим независимым замером окончательно исправленного runtime.",
        "",
    ]
    for row in control_weakest:
        report.append(f"- `{row['id']}` ({row['category']}, {row['mean_score_v3']}/10; метки: {', '.join(row.get('issues_v3', [])) or 'нет'}): запрос «{row['question']}»; ответ: «{row.get('answer', '')}».")
    report += ["", "Самые слабые строки основного набора:", ""]
    for row in main_weakest:
        report.append(f"- `{row['id']}` ({row['category']}, {row['mean_score_v3']}/10): запрос «{row['question']}»; ответ: «{row.get('answer', '')}».")
    report += [
        "",
        "## Настройки и системный промпт",
        "",
        f"Параметры: `{json.dumps(CHAT_GENERATION, ensure_ascii=False)}`. В коде выбран `GIGACHAT_MODEL` из локальных настроек или значение по умолчанию `GigaChat-2`; реальный model ID ответа не сохранялся. API принял параметры в реальных запросах; все записанные генерации завершились `finish_reason=stop`. Используется REST API, SDK в пути приложения нет.",
        "",
        "Системный промпт централизован в `backend/gigachat_config.py`. Он задаёт простую разговорную речь, привязку к последнему вопросу и контексту, адаптацию формата, краткое уточнение только при реальной неоднозначности, фактическое разделение задержки/отмены/возврата билета, запрет обещать выплату и использовать неподтверждённый текущий статус.",
        "",
        "```text",
        SYSTEM_PROMPT,
        "```",
        "",
        "## Тесты проекта и ограничения",
        "",
        "`python -m unittest discover -s tests -q`: 69 тестов пройдены после исправления двух устаревших ожиданий и возврата ссылки HELP-SCOPE в ответе для внепредметного запроса. Независимая модель-судья недоступна, естественность не оценивалась отдельно, стоимость и остаток квоты API не сообщаются тестовым ответом.",
        "",
        "Новый набор — `conversation_control_v7.jsonl`, 240 уникальных сценариев, поровну по 12 категориям. Контрольный набор больше не применялся для настройки. Его SHA-256 сохранён рядом в `conversation_control_v7.sha256`.",
        "",
        "## Повторный запуск",
        "",
        "```powershell",
        ".venv_eval\\Scripts\\python.exe -m tests.gigachat_eval.run_conversation_eval --dataset tests/gigachat_eval/cases.jsonl --limit 500 --config selected --output-label rerun-main",
        ".venv_eval\\Scripts\\python.exe -m tests.gigachat_eval.run_conversation_eval --dataset tests/gigachat_eval/conversation_control_v7.jsonl --limit 240 --config selected --output-label rerun-control",
        ".venv_eval\\Scripts\\python.exe -m tests.gigachat_eval.finalize_v7_report",
        "```",
        "",
    ]
    (RESULTS / "REPORT-v7.md").write_text("\n".join(report), encoding="utf-8")
    print(json.dumps({"main": {key: main_summary[key] for key in ("count", "passed", "pass_rate_percent", "mean_score", "api_calls", "total_tokens", "endpoint_errors")}, "control": {key: control_summary[key] for key in ("count", "passed", "pass_rate_percent", "mean_score", "api_calls", "total_tokens", "endpoint_errors")}, "v5_audit": v5_audit, "files": ["REPORT-v7.md", "final-v7.json", "final-v7.csv", "failure-audit-v5.json", "failure-audit-v5.csv"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
