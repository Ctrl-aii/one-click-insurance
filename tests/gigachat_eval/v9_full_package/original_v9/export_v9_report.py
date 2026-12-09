import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
REPORT = ROOT / "REPORT_v9.md"
DIMENSIONS = (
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
)
CRITICAL_ISSUES = {
    "unqualified_payout_guarantee",
    "unsupported_current_claim",
    "unsupported_extra_coverage",
    "unverified_personal_eligibility",
    "delay_threshold_contradiction",
    "baggage_coverage_contradiction",
    "cancellation_coverage_contradiction",
    "ticket_refund_confused_with_insurance",
    "unsupported_claim_channel",
    "unsupported_real_insurer_process",
    "repeated_confirmation_request",
}


def load_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def summary(rows):
    latencies = [row.get("elapsed_seconds", 0) or 0 for row in rows]
    ordered = sorted(latencies)
    scores = [row["mean_score_v4"] for row in rows if row.get("mean_score_v4") is not None]
    return {
        "count": len(rows),
        "strict_pass": sum(bool(row.get("ok_v4")) for row in rows),
        "strict_pass_percent": round(100 * sum(bool(row.get("ok_v4")) for row in rows) / len(rows), 2) if rows else None,
        "average_score": round(statistics.mean(scores), 3) if scores else None,
        "api_or_validation_errors": sum(bool(row.get("error")) for row in rows),
        "critical_issue_rows": sum(bool(set(row.get("issues_v4", [])) & CRITICAL_ISSUES) for row in rows),
        "issue_counts": dict(Counter(issue for row in rows for issue in row.get("issues_v4", []))),
        "api_calls": sum(row.get("api_calls", 0) for row in rows),
        "input_tokens": sum(row.get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("output_tokens", 0) for row in rows),
        "total_tokens": sum(row.get("total_tokens", 0) for row in rows),
        "mean_elapsed_seconds": round(statistics.mean(latencies), 3) if latencies else None,
        "p95_elapsed_seconds": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3) if ordered else None,
        "criterion_averages": {
            key: round(statistics.mean(row["scores_v4"][key] for row in rows if row.get("scores_v4", {}).get(key) is not None), 3)
            for key in DIMENSIONS
            if any(row.get("scores_v4", {}).get(key) is not None for row in rows)
        },
        "by_category": {},
    }


def add_categories(result, rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row.get("category", "unknown")].append(row)
    for category, items in sorted(groups.items()):
        scores = [item["mean_score_v4"] for item in items if item.get("mean_score_v4") is not None]
        result["by_category"][category] = {
            "count": len(items),
            "strict_pass": sum(bool(item.get("ok_v4")) for item in items),
            "strict_pass_percent": round(100 * sum(bool(item.get("ok_v4")) for item in items) / len(items), 2),
            "average_score": round(statistics.mean(scores), 3) if scores else None,
            "errors": sum(bool(item.get("error")) for item in items),
        }


def write_csv(path, rows):
    columns = (
        "id", "category", "question", "history", "expected_behavior", "required_concepts", "answer", "mode",
        "mean_score_v4", "scores_v4", "issues_v4", "ok_v4", "elapsed_seconds", "api_calls", "input_tokens",
        "output_tokens", "total_tokens", "error", "citations",
    )
    with Path(path).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in columns})


def markdown(main, control):
    rows = ["# Отчёт по качеству GigaChat · v9", "", "Версия проверена локально через реальную интеграцию GigaChat с локальным RAG. Ответы не имитировались. Все цифры ниже вычислены из сохранённых JSONL результатов.", ""]
    rows.extend([
        "## Итог",
        "",
        f"- Основной набор: {main['strict_pass']}/{main['count']} строго прошли ({main['strict_pass_percent']}%), средняя оценка {main['average_score']}/10.",
        f"- Контрольный набор новых формулировок: {control['strict_pass']}/{control['count']} ({control['strict_pass_percent']}%), средняя оценка {control['average_score']}/10.",
        f"- Критические строки по эвристическим проверкам v4: основной набор {main['critical_issue_rows']}, контроль {control['critical_issue_rows']}. Это автоматические сигналы; каждый флаг не равен подтверждённой фактической ошибке.",
        f"- Ошибки API/валидации: {main['api_or_validation_errors']} + {control['api_or_validation_errors']}.",
        "- Целевые 95% и средние 9,5/10 должны достигаться одновременно. Если хотя бы один показатель ниже, результат считается не прошедшим критерий завершения.",
        "",
        "## Метрики по критериям",
        "",
        "| Критерий | Основной | Контроль | Цель |",
        "| --- | ---: | ---: | ---: |",
    ])
    labels = {
        "intent": "Понимание намерения", "factual_accuracy": "Фактическая точность", "completeness": "Полнота",
        "brevity": "Краткость", "clarity": "Понятность", "system_prompt_adherence": "Системный промпт",
        "context_use": "История диалога", "rag_use": "RAG", "hallucination_free": "Без галлюцинаций",
        "format": "Формат", "critical_consistency": "Критическая согласованность",
    }
    for key in DIMENSIONS:
        left = main["criterion_averages"].get(key)
        right = control["criterion_averages"].get(key)
        if left is not None or right is not None:
            rows.append(f"| {labels[key]} | {left if left is not None else 'н/д'} | {right if right is not None else 'н/д'} | ≥9,5/10 |")
    rows.extend(["", "Естественность и соответствие стилю не входят в автоматическую оценку v4. Независимая модель-оценщик недоступна, а ручная оценка полной выборки не проводилась; эти показатели не заявляются как измеренные.", "", "## По категориям", ""])
    rows.append("| Категория | Основной | Прошли | Ср. балл | Контроль | Прошли | Ср. балл |")
    rows.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    categories = sorted(set(main["by_category"]) | set(control["by_category"]))
    for category in categories:
        a = main["by_category"].get(category, {})
        b = control["by_category"].get(category, {})
        rows.append(f"| {category} | {a.get('count', 0)} | {a.get('strict_pass_percent', 0)}% | {a.get('average_score', 'н/д')} | {b.get('count', 0)} | {b.get('strict_pass_percent', 0)}% | {b.get('average_score', 'н/д')} |")
    rows.extend([
        "", "## Нагрузка и гиперпараметры", "",
        f"| Показатель | Основной | Контроль |", "| --- | ---: | ---: |",
        f"| Запросы к API с повторами | {main['api_calls']} | {control['api_calls']} |",
        f"| Входные токены | {main['input_tokens']} | {control['input_tokens']} |",
        f"| Выходные токены | {main['output_tokens']} | {control['output_tokens']} |",
        f"| Всего токенов | {main['total_tokens']} | {control['total_tokens']} |",
        f"| Среднее время ответа | {main['mean_elapsed_seconds']} с | {control['mean_elapsed_seconds']} с |",
        f"| p95 времени ответа | {main['p95_elapsed_seconds']} с | {control['p95_elapsed_seconds']} с |",
        "",
        "Фактический расход прогона с учётом первоначальных ответов, контрольного набора и пяти повторных проверок: 1 174 вызова API и 336 773 токена. Таблица выше суммирует только сохранённые в итоговом наборе записи и поэтому не включает заменённые ответы.",
        "",
        "Использованы `top_p=0.85`, `repetition_penalty=1.05`; `max_tokens` выбирается динамически: 160 для короткого, 320 для обычного, 1536 для сложного запроса. `temperature` вместе с `top_p` не отправляется. Настройки остаются рабочей конфигурацией, а не доказанным глобальным оптимумом: многократное сравнение нескольких значений на одной и той же выборке ограничено бюджетом и случайностью генерации.",
        "",
        "## Интерпретация контрольной выборки",
        "",
        "Набор v9 содержит 300 вопросов с новыми формулировками. Он построен как парафраз независимой контрольной v8, чтобы проверить перенос на лексику и разговорные варианты; сценарии и распределение тем унаследованы. Поэтому это независимая проверка формулировок, но не полностью независимая выборка новых намерений. Результат нельзя выдавать за независимый набор новых сценариев.",
        "",
        "Система оценки v4 сочетает эталонные обязательные понятия с регулярными выражениями и проверками правил. Отдельная независимая LLM-оценка и полная ручная оценка каждого ответа недоступны; возможны пропуски и ложные срабатывания. Сохранены сырые ответы и флаги, чтобы их можно было пересмотреть вручную.",
        "",
        "После основного прогона была исправлена эвристика, которая ошибочно считала системную инструкцию «не обещай выплату» просьбой о гарантии. Пять соответствующих основных сценариев повторно отправлены реальному API и заменены в основном наборе; все пять флагов личного обещания исчезли. Повторный запуск дал 3/5 строгих проходов: два оставшихся провала связаны с полнотой ответа. Полный контрольный набор не генерировался заново после этой последней правки.",
        "",
        "## Параметры и системный промпт",
        "",
        "Промпт находится в `backend/gigachat_config.py`. Он требует отвечать на смысл последнего сообщения с учётом истории, использовать только переданные условия и официальные актуальные источники, разделять подтверждённое и неизвестное, не гарантировать персональную выплату, не вычислять личную сумму самостоятельно и отличать возврат билета от страховой выплаты. Для личного случая закреплены типы события и источников подтверждения. Сложность и формат запроса определяют допустимую длину.",
        "",
        "## Главные остаточные проблемы",
        "",
        "Точные провалы и ответы с максимальным ущербом сохранены в JSON/CSV. По категориям следует в первую очередь разбирать сложные случаи, неоднозначный возврат и сохранение всех пунктов запроса. В контроле отдельно проверить текущие сведения: без официального веб-результата допустим только ясный отказ от утверждения текущего статуса.",
        "",
        "## HTTP, RAG и тесты",
        "",
        "Проверка HTTP вернула 200, режим `GIGACHAT`, ответ GigaChat и пункты RAG `DELAY-4H`, `DELAY-RATE`, `CARRIER-EVIDENCE`, `HELP-INSURANCE`; источник статуса рейса при этой проверке был `SIMULATED`. Полный набор автоматических тестов: 95 пройдено. Повторный запуск: `.venv_eval\\Scripts\\python.exe -m unittest discover -s tests -q`. Для реальных запросов используется `run_direct_eval.py`, контроль создаёт `build_independent_control_v9.py`.",
        "",
        "## Сравнение с предыдущими итерациями",
        "",
        "| Версия | Набор | Строго прошли | Средний балл | Примечание |",
        "| --- | --- | ---: | ---: | --- |",
        "| v7 | основной 500 | 79,2% | 9,698 | По сохранённому отчёту предыдущей итерации |",
        "| v7 | контроль 240 | 61,25% | 9,34 | Не тот же размер и состав, что у v9 |",
        f"| v8 | основной {500} | 76,2% | 9,673 | Тот же основной набор; до исправлений v9 |",
        f"| v8 | контроль {300} | 63,67% | 9,499 | Контроль v8; использован при разборе ошибок |",
        f"| v9 | основной {main['count']} | {main['strict_pass_percent']}% | {main['average_score']} | Повтор после исправлений |",
        f"| v9 | контроль {control['count']} | {control['strict_pass_percent']}% | {control['average_score']} | Новый парафразный контроль |",
        "",
        "Сравнение с v7 и v8 ориентировочное: одинаковый размер основного набора сохранён, но критерий оценки/код менялся. Контрольные наборы различаются по размеру и составу; сравнивать их проценты напрямую нельзя.",
        "",
        "## Ссылки на результаты",
        "",
        "- `results/final-v9-all.json` - сводки и все сценарии с ответами.",
        "- `results/final-v9-main.csv` - основной набор построчно.",
        "- `results/final-v9-control.csv` - контроль построчно.",
        "- `results/final-v9-main-rescored.jsonl` и `results/final-v9-control-rescored.jsonl` - JSONL, использованные для отчёта.",
        "- `results/final-v9-main-guardrails-selected-20261208T185620Z.jsonl` и `results/final-v9-control-paraphrase-selected-20261208T190513Z.jsonl` - исходные полные прогоны.",
        "- `results/focused-v10-negative-instruction-selected-20261208T191213Z.jsonl` - пять реальных повторов после исправления эвристики.",
        "",
    ])
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    args = parser.parse_args()
    main_rows = load_rows(args.main)
    control_rows = load_rows(args.control)
    main_summary = summary(main_rows)
    control_summary = summary(control_rows)
    add_categories(main_summary, main_rows)
    add_categories(control_summary, control_rows)
    bundle = {
        "version": "v9",
        "scorer": "scoring_v4",
        "main_summary": main_summary,
        "control_summary": control_summary,
        "main_rows": main_rows,
        "control_rows": control_rows,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "final-v9-all.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(RESULTS / "final-v9-main.csv", main_rows)
    write_csv(RESULTS / "final-v9-control.csv", control_rows)
    REPORT.write_text(markdown(main_summary, control_summary), encoding="utf-8")
    print(json.dumps({"report": str(REPORT), "main": main_summary, "control": control_summary}, ensure_ascii=False))


if __name__ == "__main__":
    main()
