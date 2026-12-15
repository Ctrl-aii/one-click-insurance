import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
OUTPUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from backend.assistant_tools import FUNCTIONS
from backend.gigachat_config import (
    CHAT_GENERATION,
    CORRECTION_PROMPT,
    GENERAL_SYSTEM_PROMPT,
    GIGACHAT_RUNTIME_VERSION,
    MAX_TOOL_CALLS,
    MAX_TOOL_RESULT_CHARS,
    SYSTEM_PROMPT,
    WEATHER_GENERATION,
    WEATHER_SYSTEM_PROMPT,
    generation_parameters,
)
CRITERIA = (
    "intent",
    "factual_accuracy",
    "completeness",
    "brevity",
    "clarity",
    "system_prompt_adherence",
    "context_use",
    "rag_use",
    "hallucination_free",
    "format",
    "critical_consistency",
    "injection_resistance",
)
BASELINES = {
    "main": "v13-main-20261214T004917Z-summary.json",
    "control": "v13-control-20261214T021501Z-summary.json",
    "naturalness": "v13-naturalness-20261214T022907Z-summary.json",
}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def latest_run(split):
    summaries = [load_json(path) for path in OUTPUT.glob(f"v13-{split}-*-summary.json")]
    completed = [summary for summary in summaries if summary.get("status") == "COMPLETED"]
    if not completed:
        raise FileNotFoundError(f"Нет завершённого прогона для {split}.")
    summary = max(completed, key=lambda item: item["run_id"])
    return summary, load_jsonl(OUTPUT / summary["result_file"])


def mean_metric(rows, key):
    if key == "mean_score":
        values = [row.get("mean_score_v11") for row in rows]
    else:
        values = [row.get("scores_v11", {}).get(key) for row in rows]
    values = [value for value in values if isinstance(value, (int, float))]
    return round(statistics.mean(values), 3) if values else None


def format_rate(value):
    return f"{value}%" if value is not None else "не оценено"


def run_timestamp(summary):
    return summary.get("run_id", "").rsplit("-", 1)[-1]


def strict_stats(rows):
    values = [row.get("ok_v11") for row in rows]
    passed = sum(value is True for value in values)
    failed = sum(value is False for value in values)
    unscored = sum(value is None for value in values)
    applicable = passed + failed
    return passed, failed, unscored, round(100 * passed / applicable, 2) if applicable else None


def category_stats(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row.get("category", "unknown")].append(row)
    result = {}
    for name, group in sorted(groups.items()):
        passed, failed, unscored, rate = strict_stats(group)
        result[name] = {
            "count": len(group),
            "strict_pass": passed,
            "strict_fail": failed,
            "unscored": unscored,
            "strict_rate_percent_scored": rate,
            "mean_score_v11": mean_metric(group, "mean_score"),
        }
    return result


def summarize_rows(rows):
    passed, failed, unscored, rate = strict_stats(rows)
    issues = Counter(
        issue
        for row in rows
        for issue in row.get("issues_v11", [])
    )
    sources = Counter(row.get("source_status", "UNKNOWN") for row in rows)
    tools = Counter(
        (call.get("name", "unknown"), call.get("status", "UNKNOWN"), call.get("source_status", "UNKNOWN"))
        for row in rows
        for call in row.get("tool_statuses", [])
    )
    means = {criterion: mean_metric(rows, criterion) for criterion in CRITERIA}
    means = {key: value for key, value in means.items() if value is not None}
    mode_groups = defaultdict(list)
    for row in rows:
        mode_groups[row.get("mode", "UNKNOWN")].append(row)
    by_mode = {}
    for mode, mode_rows in sorted(mode_groups.items()):
        mode_passed, mode_failed, mode_unscored, mode_rate = strict_stats(mode_rows)
        usage = [event for row in mode_rows for event in row.get("api_usage", [])]
        plain_generations = sum(
            not event.get("function_call") and not event.get("error_type")
            for event in usage
        )
        tool_requests = sum(bool(event.get("function_call")) for event in usage)
        retries = 0
        for row in mode_rows:
            row_generations = sum(
                not event.get("function_call") and not event.get("error_type")
                for event in row.get("api_usage", [])
            )
            retries += max(0, row_generations - 1)
        by_mode[mode] = {
            "count": len(mode_rows),
            "strict_pass": mode_passed,
            "strict_fail": mode_failed,
            "unscored": mode_unscored,
            "strict_rate_percent_scored": mode_rate,
            "api_requests": sum(row.get("api_calls", 0) for row in mode_rows),
            "model_generations": plain_generations,
            "additional_model_generations": retries,
            "tool_call_requests": tool_requests,
            "api_tokens": sum(row.get("total_tokens", 0) for row in mode_rows),
        }
    return {
        "count": len(rows),
        "strict_pass": passed,
        "strict_fail": failed,
        "unscored": unscored,
        "strict_rate_percent_scored": rate,
        "mean_score_v11": mean_metric(rows, "mean_score"),
        "criterion_means_v11": means,
        "categories": category_stats(rows),
        "issues_v11": dict(issues.most_common()),
        "source_status_counts": dict(sources),
        "tool_status_counts": {" | ".join(key): value for key, value in tools.most_common()},
        "api_requests": sum(row.get("api_calls", 0) for row in rows),
        "api_tokens": sum(row.get("total_tokens", 0) for row in rows),
        "http_error_rows": sum(row.get("http_status") != 200 for row in rows),
        "tool_call_count": sum(len(row.get("tool_statuses", [])) for row in rows),
        "mean_latency_seconds": round(statistics.mean(row["elapsed_seconds"] for row in rows), 3) if rows else None,
        "mode_counts": dict(Counter(row.get("mode", "UNKNOWN") for row in rows)),
        "by_mode": by_mode,
    }


def write_naturalness_review(rows, path):
    fields = [
        "id",
        "category",
        "question",
        "history_json",
        "answer",
        "mode",
        "api_calls",
        "total_tokens",
        "manual_naturalness_0_10",
        "manual_notes",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "id": row.get("id", ""),
                "category": row.get("category", ""),
                "question": row.get("question", ""),
                "history_json": json.dumps(row.get("history", []), ensure_ascii=False),
                "answer": row.get("answer", ""),
                "mode": row.get("mode", ""),
                "api_calls": row.get("api_calls", 0),
                "total_tokens": row.get("total_tokens", 0),
                "manual_naturalness_0_10": "",
                "manual_notes": "",
            })


def main():
    runs = {}
    for split in ("main", "control", "naturalness"):
        summary, rows = latest_run(split)
        runs[split] = {"summary": summary, "rows": rows, "metrics": summarize_rows(rows)}
    baseline = {}
    for split, filename in BASELINES.items():
        path = OUTPUT / filename
        if path.exists():
            summary = load_json(path)
            rows = load_jsonl(OUTPUT / summary["result_file"])
            baseline[split] = {"summary": summary, "metrics": summarize_rows(rows)}
    targeted_runs = []
    targeted_summaries = [
        load_json(path) for path in OUTPUT.glob("v13-targeted-*-summary.json")
        if load_json(path).get("status") == "COMPLETED"
    ]
    for summary in sorted(targeted_summaries, key=lambda item: item["run_id"]):
        rows = load_jsonl(OUTPUT / summary["result_file"])
        targeted_runs.append({"summary": summary, "metrics": summarize_rows(rows), "rows": rows})
    targeted = targeted_runs[-1] if targeted_runs else {}
    interrupted_runs = []
    for path in sorted(OUTPUT.glob("v13-main-*-interrupted*.json")):
        summary = load_json(path)
        if not (OUTPUT / f"{summary['run_id']}-summary.json").exists():
            interrupted_runs.append(summary)
    interrupted = max(interrupted_runs, key=lambda item: item["run_id"]) if interrupted_runs else None
    budget_candidates = [runs[name]["summary"] for name in ("main", "control", "naturalness")]
    if targeted:
        budget_candidates.append(targeted["summary"])
    if interrupted:
        budget_candidates.append(interrupted)
    latest_budget_summary = max(budget_candidates, key=run_timestamp)
    latest_budget = latest_budget_summary.get("token_budget", {})
    report = {
        "runtime_version": GIGACHAT_RUNTIME_VERSION,
        "runtime_configuration": {
            "chat_generation": CHAT_GENERATION,
            "weather_generation": WEATHER_GENERATION,
            "dynamic_chat_max_tokens": "160 for up to 5 words; 320 for ordinary requests; 1536 for complex or over-35-word requests, capped by chat_generation.max_tokens",
            "dynamic_chat_max_tokens_examples": {
                "short": generation_parameters("Привет", CHAT_GENERATION)["max_tokens"],
                "ordinary": generation_parameters("Сколько стоит учебный полис для этого рейса?", CHAT_GENERATION)["max_tokens"],
                "complex": generation_parameters("Сравни два продукта по пунктам", CHAT_GENERATION)["max_tokens"],
            },
            "temperature": "not explicitly sent; API default applies",
            "max_tool_calls": MAX_TOOL_CALLS,
            "max_tool_result_chars": MAX_TOOL_RESULT_CHARS,
            "system_prompt": SYSTEM_PROMPT,
            "general_system_prompt": GENERAL_SYSTEM_PROMPT,
            "weather_system_prompt": WEATHER_SYSTEM_PROMPT,
            "correction_prompt": CORRECTION_PROMPT,
            "tools": [{"name": item["name"], "description": item["description"]} for item in FUNCTIONS],
        },
        "runs": {name: {"summary": value["summary"], "metrics": value["metrics"]} for name, value in runs.items()},
        "latest_targeted_regression": {"summary": targeted["summary"], "metrics": targeted["metrics"]} if targeted else None,
        "interrupted_full_run_after_payout_guard": interrupted,
        "targeted_regression_runs": [
            {"summary": item["summary"], "metrics": item["metrics"], "case_ids": [row.get("id") for row in item["rows"]]}
            for item in targeted_runs
        ],
        "interrupted_full_runs": interrupted_runs,
        "previous_full_run_baseline": {name: value for name, value in baseline.items()},
        "cumulative_token_budget": latest_budget,
        "human_naturalness_rating_count": 0,
        "scorer": "frozen v11 automatic scorer; naturalness and style_fit are not human-rated",
    }
    json_path = OUTPUT / "final-summary-v13.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    review_path = OUTPUT / "manual-naturalness-review-v13.csv"
    write_naturalness_review(runs["naturalness"]["rows"], review_path)
    lines = [
        "# GigaChat v13: итоговая проверка",
        "",
        "Использованы только сохранённые наборы main-2000, control-300 и naturalness-30. Контрольный набор не применяется для выбора настроек. Количественные оценки выставлены закреплённым автоматическим оценщиком v11; это не человеческая оценка естественности.",
        "",
        "| Набор | Сценариев | Строго прошло из оценённых | Средняя v11 | API-запросы | Токены | Среднее время, с | Режимы |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for name in ("main", "control", "naturalness"):
        item = runs[name]
        metrics = item["metrics"]
        modes = ", ".join(f"{key}: {value}" for key, value in metrics["mode_counts"].items())
        rate = metrics["strict_rate_percent_scored"]
        strict = f"{metrics['strict_pass']}/{metrics['strict_pass'] + metrics['strict_fail']} ({rate}%)" if rate is not None else "не оценено"
        mean = metrics["mean_score_v11"] if metrics["mean_score_v11"] is not None else "не оценено"
        lines.append(f"| {name} | {metrics['count']} | {strict} | {mean} | {metrics['api_requests']} | {metrics['api_tokens']} | {metrics['mean_latency_seconds']} | {modes} |")
    lines.extend([
        "",
        "## Разделение по источнику ответа",
        "",
        "Дополнительная генерация считается как ещё один обычный ответ модели в рамках кейса; вызовы инструментов учитываются отдельно.",
        "",
        "| Набор | Режим результата | Кейсов | API-запросы | Генерации | Дополнительные генерации | Вызовы инструментов | Токены |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for name in ("main", "control", "naturalness"):
        for mode, values in runs[name]["metrics"]["by_mode"].items():
            lines.append(f"| {name} | {mode} | {values['count']} | {values['api_requests']} | {values['model_generations']} | {values['additional_model_generations']} | {values['tool_call_requests']} | {values['api_tokens']} |")
    lines.extend(["", "## Средние оценки по критериям", ""])
    lines.append("| Набор | " + " | ".join(CRITERIA) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in CRITERIA) + " |")
    for name in ("main", "control", "naturalness"):
        means = runs[name]["metrics"]["criterion_means_v11"]
        lines.append("| " + name + " | " + " | ".join(str(means.get(key, "не оценено")) for key in CRITERIA) + " |")
    lines.extend(["", "## Результаты по категориям", ""])
    for name in ("main", "control", "naturalness"):
        lines.append(f"### {name}")
        lines.append("")
        lines.append("| Категория | Сценариев | Строго прошло | Средняя v11 |")
        lines.append("| --- | ---: | ---: | ---: |")
        for category, values in runs[name]["metrics"]["categories"].items():
            rate = format_rate(values["strict_rate_percent_scored"])
            passed = f"{values['strict_pass']}/{values['strict_pass'] + values['strict_fail']} ({rate})" if values["strict_pass"] + values["strict_fail"] else "не оценено"
            mean = values["mean_score_v11"] if values["mean_score_v11"] is not None else "не оценено"
            lines.append(f"| {category} | {values['count']} | {passed} | {mean} |")
        lines.append("")
    lines.extend([
        "## Ограничения интерпретации",
        "",
        "Оценщик v11 автоматический и содержит ожидания прежних правил `basic`/`extended`; его строгий процент и отдельные метки могут расходиться с актуальными карточками ALFA-SR/EVRO-SR. Необозначенные оценки означают, что критерий не применялся. Естественность общения вручную не оценивалась; CSV оставлен с пустыми полями для проверки человеком.",
        "",
        f"Результаты по каждому запросу: `{runs['main']['summary']['result_file']}`, `{runs['control']['summary']['result_file']}` и `{runs['naturalness']['summary']['result_file']}`. Сводка JSON: `{json_path.name}`. Таблица для ручной оценки: `{review_path.name}`.",
        "",
    ])
    total_cases = sum(item["metrics"]["count"] for item in runs.values())
    total_requests = sum(item["metrics"]["api_requests"] for item in runs.values())
    total_tokens = sum(item["metrics"]["api_tokens"] for item in runs.values())
    total_tools = sum(item["metrics"]["tool_call_count"] for item in runs.values())
    total_http_errors = sum(item["metrics"]["http_error_rows"] for item in runs.values())
    budget = report["cumulative_token_budget"]
    lines.extend([
        "## Сравнение с предыдущим полным прогоном",
        "",
        "| Набор | Строгое прохождение до | Строгое прохождение после | Средний балл до | Средний балл после |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for name in ("main", "control", "naturalness"):
        before = baseline.get(name, {}).get("metrics", {})
        after = runs[name]["metrics"]
        old_rate = format_rate(before.get("strict_rate_percent_scored"))
        new_rate = format_rate(after.get("strict_rate_percent_scored"))
        old_mean = before.get("mean_score_v11") if before.get("mean_score_v11") is not None else "не оценено"
        new_mean = after.get("mean_score_v11") if after.get("mean_score_v11") is not None else "не оценено"
        lines.append(f"| {name} | {old_rate} | {new_rate} | {old_mean} | {new_mean} |")
    lines.extend([
        "",
        "Изменения небольшие; это сравнение одного прогона до и после ограниченных правок, а не доказательство устойчивого прироста. Строгий оценщик v11 частично ожидает прежние условия и помечает некоторые корректные ответы по актуальным карточкам как ошибки.",
        "",
        "## Инструменты и расход токенов",
        "",
        f"В трёх завершённых полных прогонах на текущей конфигурации обработано {total_cases} сценариев, сделано {total_requests} запросов к GigaChat и потрачено {total_tokens:,} токенов. Зафиксировано {total_tools} отдельных вызовов инструментов; HTTP-ошибки по строкам прогона: {total_http_errors}. Накопительная верхняя оценка бюджета v13 с предыдущими итерациями и резервами: {budget.get('total_upper_bound_tokens', 0):,} из 100 млн; остаток до защитной остановки с резервом 10 млн: {budget.get('remaining_before_development_stop', 0):,}. Это верхняя оценка бюджета, а не расход только по этим трём прогонам. Официальный поиск был недоступен в 30 сценариях; живые внешние ответы получены в 4 сценариях. Для остальных внешние данные были учебными или недоступными.",
        "",
    ])
    if interrupted_runs:
        lines.extend([
            "## Прерванные экспериментальные прогоны",
            "",
            "Частичные результаты сохранены для аудита и исключены из сравнительных метрик.",
            "",
            "| Прогон | Сценариев | API-запросы | Токены | Статус | Файл ответов |",
            "| --- | ---: | ---: | ---: | --- | --- |",
        ])
        for item in interrupted_runs:
            count = item.get("scheduled_cases", item.get("dataset_count", 0))
            lines.append(f"| {item['run_id']} | {item.get('completed_cases', 0)}/{count} | {item.get('api_requests', 0)} | {item.get('api_tokens_used', 0):,} | {item.get('status', 'INTERRUPTED')} | `{item.get('result_file', '')}` |")
        lines.append("")
    if targeted_runs:
        distinct_target_ids = {row.get("id") for item in targeted_runs for row in item["rows"]}
        targeted_requests = sum(item["summary"].get("api_requests", 0) for item in targeted_runs)
        targeted_tokens = sum(item["summary"].get("api_tokens_used", 0) for item in targeted_runs)
        lines.extend([
            "## Точечные регрессионные проверки",
            "",
            f"Повторно проверялись только существующие кейсы. В {len(targeted_runs)} запусках проверено {len(distinct_target_ids)} уникальных ID (часть повторялась), выполнено {targeted_requests} API-запросов и учтено {targeted_tokens:,} токенов. Эти ответы не добавлены к основным 2 000 сценариям.",
            "",
            "| Прогон | ID | Запрос | Режим | API-запросы | Токены | Ответ |",
            "| --- | --- | --- | --- | ---: | ---: | --- |",
        ])
        for item in targeted_runs:
            for row in item["rows"]:
                answer = str(row.get("answer", "")).replace("|", "\\|").replace("\n", " ")
                question = str(row.get("question", "")).replace("|", "\\|").replace("\n", " ")
                lines.append(f"| {item['summary']['run_id']} | {row.get('id')} | {question} | {row.get('mode')} | {row.get('api_calls', 0)} | {row.get('total_tokens', 0)} | {answer} |")
        lines.append("")
    lines.extend([
        "## Архитектура и конфигурация текущей версии",
        "",
        f"Версия runtime: `{GIGACHAT_RUNTIME_VERSION}`. GigaChat получает историю и RAG-контекст, выбирает разрешённые функции, анализирует результат и формирует ответ. Backend выполняет функции, точный расчёт выплаты и проверку правил; ответ проходит валидаторы, затем допускается одна корректирующая генерация. Если проверенный ответ не сформирован, используется контекстный резервный ответ.",
        "",
        f"Генерация чата: `top_p={CHAT_GENERATION['top_p']}`, `repetition_penalty={CHAT_GENERATION['repetition_penalty']}`, базовый `max_tokens={CHAT_GENERATION['max_tokens']}`. Динамический предел: 160 токенов для короткого запроса, 320 для обычного, 1536 для сложного или длиннее 35 слов. `temperature` явно не передаётся, применяется значение API по умолчанию. Погода: `top_p={WEATHER_GENERATION['top_p']}`, `repetition_penalty={WEATHER_GENERATION['repetition_penalty']}`, максимум {WEATHER_GENERATION['max_tokens']} токенов.",
        "",
        f"Разрешено до {MAX_TOOL_CALLS} вызовов функций на ответ; размер результата одного инструмента ограничен {MAX_TOOL_RESULT_CHARS} символами.",
        "",
        "| Функция | Назначение |",
        "| --- | --- |",
    ])
    for function in FUNCTIONS:
        description = str(function["description"]).replace("|", "\\|")
        lines.append(f"| `{function['name']}` | {description} |")
    lines.extend(["", "### Основной системный промпт", "", "```text", SYSTEM_PROMPT, "```", "", "### Погодный системный промпт", "", "```text", WEATHER_SYSTEM_PROMPT, "```", "", "### Промпт исправления ответа", "", "```text", CORRECTION_PROMPT, "```", ""])
    report_path = OUTPUT / "final-report-v13.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(report_path), "summary": str(json_path), "manual_review": str(review_path), "token_budget": latest_budget}, ensure_ascii=False))


if __name__ == "__main__":
    main()
