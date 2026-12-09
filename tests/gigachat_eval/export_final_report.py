import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
EVAL_ROOT = Path(__file__).resolve().parent
RESULTS = EVAL_ROOT / "results"


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def avg(values):
    values = [value for value in values if value is not None]
    return round(statistics.mean(values), 3) if values else None


def summarize(rows):
    scores = {}
    metric_names = sorted({key for row in rows for key in row.get("scores_v2", {})})
    for metric in metric_names:
        values = [row.get("scores_v2", {}).get(metric) for row in rows]
        scores[metric] = {"mean": avg(values), "applicable": sum(value is not None for value in values)}
    categories = {}
    for category in sorted({row.get("category", "unknown") for row in rows}):
        subset = [row for row in rows if row.get("category") == category]
        categories[category] = {
            "count": len(subset),
            "mean_score": avg([row.get("mean_score_v2") for row in subset]),
            "passed": sum(bool(row.get("ok_v2")) for row in subset),
            "modes": dict(Counter(row.get("mode", "unknown") for row in subset)),
        }
    latencies = [event.get("latency_seconds") for row in rows for event in row.get("api_usage", []) if event.get("latency_seconds") is not None]
    issues = Counter(issue for row in rows for issue in row.get("issues_v2", []))
    return {
        "count": len(rows),
        "passed": sum(bool(row.get("ok_v2")) for row in rows),
        "failed": len(rows) - sum(bool(row.get("ok_v2")) for row in rows),
        "pass_rate_percent": round(100 * sum(bool(row.get("ok_v2")) for row in rows) / max(1, len(rows)), 2),
        "mean_score": avg([row.get("mean_score_v2") for row in rows]),
        "criteria": scores,
        "categories": categories,
        "modes": dict(Counter(row.get("mode", "unknown") for row in rows)),
        "api_calls": sum(row.get("api_calls") or 0 for row in rows),
        "input_tokens": sum(row.get("input_tokens") or 0 for row in rows),
        "output_tokens": sum(row.get("output_tokens") or 0 for row in rows),
        "total_tokens": sum(row.get("total_tokens") or 0 for row in rows),
        "mean_test_elapsed_seconds": avg([row.get("elapsed_seconds") for row in rows]),
        "median_test_elapsed_seconds": round(statistics.median([row.get("elapsed_seconds") or 0 for row in rows]), 3) if rows else None,
        "mean_api_latency_seconds": avg(latencies),
        "median_api_latency_seconds": round(statistics.median(latencies), 3) if latencies else None,
        "issue_counts": dict(issues),
        "flagged_as_possible_hallucination_or_unsupported_claim": sum(
            bool(set(row.get("issues_v2", [])) & {"unsupported_current_claim", "guaranteed_payout", "baggage_covered_claim", "cancellation_for_all_plans", "delay_threshold_conflict", "ticket_refund_confused_with_insurance", "unsupported_delay_cause", "unsupported_phone_number", "unofficial_current_source"})
            for row in rows
        ),
        "terminal_errors": sum(row.get("mode") == "ERROR" for row in rows),
    }


def write_csv(path, rows):
    score_names = sorted({key for row in rows for key in row.get("scores_v2", {})})
    fields = ["id", "category", "question", "history", "expected_behavior", "required_concepts", "answer", "mode", "citations", "api_calls", "elapsed_seconds", "input_tokens", "output_tokens", "total_tokens", "error", "issues_v2", "mean_score_v2", "ok_v2"] + [f"score_{name}" for name in score_names]
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            exported = {key: row.get(key) for key in fields}
            for key in ("history", "required_concepts", "citations", "issues_v2"):
                exported[key] = json.dumps(row.get(key), ensure_ascii=False)
            for name in score_names:
                exported[f"score_{name}"] = row.get("scores_v2", {}).get(name)
            writer.writerow(exported)


def markdown_table(data, columns):
    header = "| " + " | ".join(columns) + " |"
    divider = "| " + " | ".join("---" for _ in columns) + " |"
    rows = [header, divider]
    rows.extend("| " + " | ".join(str(value) for value in row) + " |" for row in data)
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", type=Path, default=RESULTS / "final-v5-selected-20261208T093929Z.jsonl")
    parser.add_argument("--control", type=Path, default=RESULTS / "holdout-final-v5-selected-20261208T094726Z.jsonl")
    parser.add_argument("--baseline", type=Path, default=RESULTS / "final-v4-selected-20261208T092258Z.jsonl")
    args = parser.parse_args()
    main_rows = load_rows(args.main)
    control_rows = load_rows(args.control)
    main_summary = summarize(main_rows)
    control_summary = summarize(control_rows)
    baseline_summary = None
    if args.baseline.exists():
        from tests.gigachat_eval.scoring_v2 import evaluate_v2
        baseline_rows = load_rows(args.baseline)
        for row in baseline_rows:
            row.update(evaluate_v2(row, row.get("answer"), row.get("mode", "GIGACHAT")))
        baseline_summary = summarize(baseline_rows)
        baseline_jsonl = RESULTS / "final-v4-regraded-v5.jsonl"
        baseline_jsonl.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in baseline_rows), encoding="utf-8")
    optimization = []
    from tests.gigachat_eval.scoring_v2 import evaluate_v2
    trials = (
        ("top_p=0.85, repetition_penalty=1.05", "tuning-v5-top_p-top_p-20261208T095050Z.jsonl"),
        ("temperature=0.2, repetition_penalty=1.05", "tuning-v5-temperature02-temperature_02-20261208T095235Z.jsonl"),
        ("top_p=0.85, repetition_penalty=1.0", "tuning-v5-top_p_rep1-top_p_repeat_1-20261208T095428Z.jsonl"),
    )
    for label, name in trials:
        path = RESULTS / name
        if path.exists():
            rows = load_rows(path)
            for row in rows:
                row.update(evaluate_v2(row, row.get("answer"), row.get("mode", "GIGACHAT")))
            optimization.append({"label": label, "file": name, "count": len(rows), "mean_score": avg([row.get("mean_score_v2") for row in rows]), "passed": sum(bool(row.get("ok_v2")) for row in rows), "total_tokens": sum(row.get("total_tokens", 0) or 0 for row in rows)})
    config = {"top_p": 0.85, "max_tokens": 360, "repetition_penalty": 1.05}
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "model": "GigaChat-2",
        "configuration": config,
        "system_prompt": __import__("backend.gigachat_config", fromlist=["SYSTEM_PROMPT"]).SYSTEM_PROMPT,
        "main_file": str(args.main),
        "control_file": str(args.control),
        "main": main_summary,
        "independent_control": control_summary,
        "pre_final_comparison_regraded_with_current_scorer": baseline_summary,
        "parameter_comparison_100_cases": optimization,
        "main_results": main_rows,
        "control_results": control_rows,
    }
    (RESULTS / "final-v5.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(RESULTS / "final-v5.csv", main_rows)
    write_csv(RESULTS / "holdout-final-v5.csv", control_rows)
    weakest = sorted(main_rows, key=lambda row: row.get("mean_score_v2") if row.get("mean_score_v2") is not None else -1)[:8]
    control_weakest = sorted(control_rows, key=lambda row: row.get("mean_score_v2") if row.get("mean_score_v2") is not None else -1)[:8]
    criterion_rows = [(name, value["mean"], value["applicable"]) for name, value in main_summary["criteria"].items()]
    category_rows = [(name, value["count"], value["mean_score"], f"{value['passed']}/{value['count']}") for name, value in main_summary["categories"].items()]
    control_category_rows = [(name, value["count"], value["mean_score"], f"{value['passed']}/{value['count']}") for name, value in control_summary["categories"].items()]
    report = [
        "# Итоговая проверка GigaChat v5 - 8 декабря 2026",
        "",
        "## Что проверено",
        "",
        f"Проведено {main_summary['count']} реальных запросов к GigaChat на основном наборе из 12 категорий и {control_summary['count']} запросов на отдельно составленном контрольном наборе. Контрольные ответы не использовались для настройки промпта или параметров. В контрольном наборе {control_summary['terminal_errors']} ответа остановлены внутренней проверкой. Ошибок HTTP/API и тайм-аутов не зафиксировано.",
        "",
        "Запросы проходили через клиент GigaChat проекта с системным промптом, историей, локальным извлечением RAG и теми же постпроверками ответа. Эти прогоны не проверяли HTTP-обработчик приложения и живой поиск в интернете: при прямом запуске извлечение было только из локальной базы правил.",
        "",
        "## Результаты основного набора",
        "",
        f"Средняя оценка: {main_summary['mean_score']}/10. Строгую проверку прошли {main_summary['passed']}/{main_summary['count']} ({main_summary['pass_rate_percent']}%), не прошли {main_summary['failed']}. Режимы: {main_summary['modes']}. API-вызовов модели: {main_summary['api_calls']}; токены: {main_summary['input_tokens']} входных + {main_summary['output_tokens']} выходных = {main_summary['total_tokens']}. Среднее полное время на тест: {main_summary['mean_test_elapsed_seconds']} с; средняя/медианная задержка одного вызова API: {main_summary['mean_api_latency_seconds']}/{main_summary['median_api_latency_seconds']} с.",
        "",
        "Средние оценки по применимым критериям:",
        "",
        markdown_table([(name, value["mean"], value["applicable"], "да" if value["mean"] is not None and value["mean"] >= 9.5 else "нет") for name, value in main_summary["criteria"].items()], ["Критерий", "Среднее / 10", "Применимо к тестам", "Среднее ≥ 9,5"]),
        "",
        "Целевые значения 9,5/10 и проход не менее 95% не достигнуты для всего набора. Автооценка воспроизводима, но основана на проверках смысла по маркерам, условий полиса и формата; независимая языковая модель-судья не подключалась.",
        "",
        "## Результаты по категориям",
        "",
        markdown_table(category_rows, ["Категория", "Тестов", "Среднее / 10", "Строгий проход"]),
        "",
        "## Независимый контроль",
        "",
        f"Средняя оценка: {control_summary['mean_score']}/10; строгий проход: {control_summary['passed']}/{control_summary['count']} ({control_summary['pass_rate_percent']}%); отказов финальной внутренней проверки: {control_summary['terminal_errors']}. В контроле обнаружены ответы, которые нужно улучшать в будущей итерации; текущие настройки после просмотра контроля не менялись.",
        "",
        markdown_table(control_category_rows, ["Категория", "Тестов", "Среднее / 10", "Строгий проход"]),
        "",
        "## Сравнение и подбор параметров",
        "",
        f"На тех же 500 формулировках этап v4, пересчитанный актуальным оценщиком, получил {baseline_summary['mean_score']}/10 и строгий проход {baseline_summary['passed']}/{baseline_summary['count']}. Этап v5 получил {main_summary['mean_score']}/10 и {main_summary['passed']}/{main_summary['count']}. Изменения промпта, проверок и оценщика вносят вклад в разницу; её нельзя трактовать как чистый эффект только гиперпараметров.",
        "",
        markdown_table([(item['label'], item['mean_score'], f"{item['passed']}/{item['count']}", item['total_tokens']) for item in optimization], ["Конфигурация", "Среднее / 10", "Строгий проход", "Токены"]),
        "",
        "Выбран `top_p=0.85`, `max_tokens=360`, `repetition_penalty=1.05`: в одинаковой пробной сотне top_p дал лучший средний балл (9.739), хотя temperature=0.2 и нейтральный repetition_penalty получили на один строгий проход больше (78 против 77). В сравнении приоритет отдан среднему качеству и стабильному стилю. API принял параметры на реальных вызовах. В документации GigaChat `top_p` описан как альтернатива `temperature`, поэтому одновременно они не передавались.",
        "",
        "## Проблемные случаи",
        "",
        "Ниже приведены самые низко оценённые примеры основного набора. Ошибка оценщика не равна доказанной галлюцинации; автоматические метки перечислены отдельно.",
        "",
    ]
    for row in weakest:
        report.append(f"- `{row['id']}` ({row['category']}, {row.get('mean_score_v2')}): запрос - {row.get('question')}; ответ - {row.get('answer')}; метки - {', '.join(row.get('issues_v2', [])) or 'нет'}.")
    report += ["", "Слабые примеры независимого контроля:", ""]
    for row in control_weakest:
        report.append(f"- `{row['id']}` ({row['category']}, {row.get('mean_score_v2')}): запрос - {row.get('question')}; ответ - {row.get('answer')}; ошибка - {row.get('error') or 'нет'}.")
    report += [
        "",
        f"В финальных 600 запросах зарегистрировано {main_summary['api_calls'] + control_summary['api_calls']} успешных вызовов модели и {main_summary['total_tokens'] + control_summary['total_tokens']} токенов ({main_summary['input_tokens'] + control_summary['input_tokens']} входных, {main_summary['output_tokens'] + control_summary['output_tokens']} выходных). Отдельно на три настройки ушло {sum(item['total_tokens'] for item in optimization)} токенов. Денежную стоимость и остаток квоты эти ответы API не сообщали; лимит аккаунта отдельно не запрашивался. Ответов 429 и тайм-аутов не было.",
        "",
        f"Автоматические проверки отметили {main_summary['flagged_as_possible_hallucination_or_unsupported_claim']} ответа основного набора и {control_summary['flagged_as_possible_hallucination_or_unsupported_claim']} ответов контроля как содержащие возможное неподтверждённое утверждение. Это ориентир по набору известных ошибок, не полная экспертная оценка галлюцинаций.",
        "",
        "## Настройки и промпт",
        "",
        f"Модель: `{payload['model']}`. Параметры генерации: `{json.dumps(config, ensure_ascii=False)}`. Системный промпт централизован в `backend/gigachat_config.py`.",
        "",
        "Промпт задаёт роль помощника по поездкам и учебной страховке, простую речь, учёт опечаток/истории, адаптацию формата, опору на отобранные RAG-факты, запрет на выдумывание условий и текущего статуса. Для актуальных сведений разрешены только официальные сайты и сообщения перевозчика/аэропорта; без источника модель должна обозначить ограничение.",
        "",
        "Полный системный промпт версии v5:",
        "",
        "```text",
        payload["system_prompt"],
        "```",
        "",
        "## Изменения",
        "",
        "- Централизованы системный промпт и настройки генерации.",
        "- Уточнено связывание короткого продолжения с предыдущей репликой и RAG-контекстом.",
        "- Исправлена проверка отрицательного утверждения о багаже.",
        "- Для повторно отклонённых ответов добавлены короткие резервы, сформированные из проверенных правил; они не подменяют обычный ответ модели.",
        "- Актуальный статус и прогноз без проверенного источника не должны представляться как факт; для официального запроса блокируются популярные неофициальные трекеры.",
        "- Проверки клиента и конфигурации: 19 тестов пройдены. Полный поиск тестов выявил недоступные модули `test_mvp_api` и `test_product_api`, потому что FastAPI отсутствует в Python и локальной `.venv_eval`; серверный HTTP-слой поэтому не тестировался.",
        "",
        "## Файлы и повторный запуск",
        "",
        f"- Основные сырые ответы: `{args.main.as_posix()}`.",
        f"- Контрольные сырые ответы: `{args.control.as_posix()}`.",
        "- Полные результаты JSON: `tests/gigachat_eval/results/final-v5.json`.",
        "- Таблицы CSV: `tests/gigachat_eval/results/final-v5.csv` и `tests/gigachat_eval/results/holdout-final-v5.csv`.",
        "- 500 вопросов: `tests/gigachat_eval/cases.jsonl`; отдельный контроль: `tests/gigachat_eval/independent_control_v5.jsonl`.",
        "- Повторить запуск с действующим локальным ключом: `py -3 tests/gigachat_eval/run_direct_eval.py --limit 500 --config selected --output-label final-v5`; затем контроль: `py -3 tests/gigachat_eval/run_direct_eval.py --dataset tests/gigachat_eval/independent_control_v5.jsonl --limit 100 --config selected --output-label holdout-final-v5`; сформировать отчёты: `py -3 tests/gigachat_eval/export_final_report.py`.",
        "",
        "После нового запуска передайте актуальные `--main` и `--control` в `export_final_report.py`. Результаты API содержат полный текст вопросов и ответов, но не ключи доступа.",
        "",
        "## API-параметры",
        "",
        "Поля `top_p`, `max_tokens` и `repetition_penalty` поддерживаются используемым REST-вызовом `/v1/chat/completions`; поддержка проверена реальными успешными запросами. Официальное руководство также указывает `top_p` как альтернативу `temperature` и описывает `max_tokens` и `repetition_penalty` ([документация по промпт-инжинирингу](https://developers.sber.ru/help/gigachat-api/prompt-engineering), [REST API](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-chat)).",
        "",
    ]
    (EVAL_ROOT / "REPORT.md").write_text("\n".join(report), encoding="utf-8")
    print(json.dumps({"main": main_summary, "control": control_summary, "report": str(EVAL_ROOT / 'REPORT.md')}, ensure_ascii=False))


if __name__ == "__main__":
    main()
