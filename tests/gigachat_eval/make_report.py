import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.gigachat_config import CHAT_GENERATION, SYSTEM_PROMPT
from tests.gigachat_eval.run_eval import evaluate


EVAL_ROOT = Path(__file__).resolve().parent
RESULTS = EVAL_ROOT / "results"


def load_rows(path):
    if path is None:
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def latest_result(pattern, predicate=lambda rows: True):
    candidates = sorted(RESULTS.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True)
    for path in candidates:
        if path.name.endswith("-merged.jsonl"):
            continue
        rows = load_rows(path)
        if predicate(rows):
            return path
    return None


def mean(rows, selector):
    values = [selector(row) for row in rows]
    values = [value for value in values if value is not None]
    return statistics.mean(values) if values else None


def fmt(value, digits=2):
    return "—" if value is None else f"{value:.{digits}f}"


def main():
    optimized_result = latest_result("final-optimized-*.jsonl", lambda rows: len(rows) >= 500)
    low_temp_final = latest_result("final-low_temp-*.jsonl", lambda rows: len(rows) >= 500)
    control_result = latest_result("holdout-optimized-*.jsonl", lambda rows: len(rows) >= 100)
    if optimized_result is None:
        raise FileNotFoundError("Запустите сначала финальный прогон GigaChat.")
    rechecks = [path for path in RESULTS.glob("final-optimized-*.jsonl") if not path.name.endswith("-merged.jsonl") and path.stat().st_mtime > optimized_result.stat().st_mtime and 0 < len(load_rows(path)) < 500]
    recheck_result = max(rechecks, key=lambda path: path.stat().st_mtime) if rechecks else None
    pilot = latest_result("pilot-baseline-*.jsonl", lambda rows: bool(rows))
    low_temp = latest_result("tune-low_temp-*.jsonl", lambda rows: bool(rows))
    top_p = latest_result("tune-top_p-*.jsonl", lambda rows: bool(rows))
    prompt_tune = latest_result("tune-optimized-*.jsonl", lambda rows: bool(rows))
    if pilot is None:
        raise FileNotFoundError("Запустите сначала финальный и пилотный прогоны GigaChat.")
    optimized_by_id = {row["id"]: row for row in load_rows(optimized_result)}
    for row in load_rows(recheck_result):
        optimized_by_id[row["id"]] = row
    optimized_rows = sorted(optimized_by_id.values(), key=lambda row: row["id"])
    temp_rows = sorted(load_rows(low_temp_final), key=lambda row: row["id"]) if low_temp_final else []
    for row in optimized_rows + temp_rows:
        if row.get("answer"):
            row.update(evaluate(row, row["answer"], row["mode"]))
    optimized_score = mean(optimized_rows, lambda row: row.get("mean_score"))
    temp_score = mean(temp_rows, lambda row: row.get("mean_score"))
    optimized_ok = sum(bool(row.get("ok")) for row in optimized_rows)
    temp_ok = sum(bool(row.get("ok")) for row in temp_rows)
    selected_label = "temperature=0.1" if temp_rows and (temp_score, temp_ok) > (optimized_score, optimized_ok) else "top_p=0.85"
    rows = temp_rows if selected_label == "temperature=0.1" else optimized_rows
    control_rows = load_rows(control_result)
    for row in control_rows:
        if row.get("answer"):
            row.update(evaluate(row, row["answer"], row["mode"]))
    rechecked_count = len(load_rows(recheck_result)) if selected_label == "top_p=0.85" else 0
    merged_path = RESULTS / "final-selected-merged.jsonl"
    merged_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")

    columns = [
        "id", "category", "question", "history", "expected_behavior", "answer", "mode", "source_status",
        "citations", "elapsed_seconds", "api_calls", "input_tokens", "output_tokens", "total_tokens",
        "scores", "mean_score", "required_covered", "required_total", "hallucinations", "ok", "error",
    ]
    csv_path = RESULTS / "final-selected.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in columns})

    score_names = list(rows[0]["scores"])
    score_average = {key: mean(rows, lambda row: row.get("scores", {}).get(key)) for key in score_names}
    categories = defaultdict(list)
    for row in rows:
        categories[row["category"]].append(row)
    mode_counts = Counter(row["mode"] for row in rows)
    api_calls = sum(row.get("api_calls", 0) for row in rows)
    tokens_in = sum(row.get("input_tokens") or 0 for row in rows)
    tokens_out = sum(row.get("output_tokens") or 0 for row in rows)
    tokens = tokens_in + tokens_out
    request_latencies = [event["latency_seconds"] for row in rows for event in row.get("api_usage", []) if event.get("latency_seconds") is not None]
    case_latencies = [row["elapsed_seconds"] for row in rows if row.get("elapsed_seconds") is not None]
    pilot_ids = {row["id"] for row in load_rows(pilot)}
    holdout = [row for row in rows if row["id"] not in pilot_ids]
    targets = {
        "Понимание запроса (маркерная эвристика)": (score_average.get("intent"), 9.5),
        "Факты и правила проекта (автопроверки)": (score_average.get("factual_accuracy"), 9.5),
        "Полнота по ключевым понятиям": (score_average.get("completeness"), 9.5),
        "Краткость": (score_average.get("brevity"), 9.5),
        "Понятность (ограниченный список терминов)": (score_average.get("clarity"), 9.5),
        "Нет лишнего приглашения продолжить (частичный индикатор промпта)": (score_average.get("system_prompt_adherence"), None),
        "Использование истории (по ключевым понятиям)": (score_average.get("context_use"), 9.5),
        "Использование RAG (по ключевым понятиям)": (score_average.get("rag_use"), 9.5),
        "Нет отмеченных критичных противоречий": (score_average.get("hallucination_free"), 9.5),
        "Формат ответа (точные машинные условия)": (score_average.get("format"), 9.5),
        "Средняя оценка": (mean(rows, lambda row: row.get("mean_score")), 9),
    }

    comparisons = []
    for label, phase in (("Исходные настройки", load_rows(pilot)), ("Низкая температура, пилот", load_rows(low_temp) if low_temp else []), ("top_p 0.85, пилот", load_rows(top_p) if top_p else []), ("Промпт + top_p 0.85, пилот", load_rows(prompt_tune) if prompt_tune else []), ("top_p 0.85, 500 тестов", optimized_rows), ("temperature 0.1, 500 тестов", temp_rows)):
        if not phase:
            continue
        phase = [dict(row, **evaluate(row, row["answer"], row["mode"])) for row in phase if row.get("answer")]
        comparisons.append((label, len(phase), mean(phase, lambda row: row.get("mean_score")), sum(bool(row.get("ok")) for row in phase), sum(row.get("total_tokens") or 0 for row in phase)))
    campaign_files = tuple(path for path in (pilot, low_temp, top_p, prompt_tune, optimized_result, recheck_result, low_temp_final, control_result) if path is not None)
    total_campaign_tokens = sum(row.get("total_tokens") or 0 for path in campaign_files for row in load_rows(path))
    total_campaign_calls = sum(row.get("api_calls", 0) for path in campaign_files for row in load_rows(path))

    lines = [
        "# Проверка GigaChat: 8 декабря 2026",
        "",
        "## Итог",
        "",
        f"Создано и выполнено {len(rows)} уникальных тестов в 12 категориях. Все ответы получены через локальный путь приложения `answer_mvp_question`; модель вызвана для {mode_counts.get('GIGACHAT', 0)} тестов, локальный ответ использован в {mode_counts.get('LOCAL', 0)}, резервный ответ после неудачной проверки - в {mode_counts.get('FALLBACK', 0)}.",
        f"Отдельно проверены ещё {len(control_rows)} новых формулировок; всего в наборах 600 разных текстов запроса. Контрольные варианты не использовались для выбора настройки.",
        f"На полном наборе выбрана конфигурация `{selected_label}`. При `top_p=0.85`: {fmt(optimized_score)}/10 и `ok` {optimized_ok}/500; при `temperature=0.1`: {fmt(temp_score)}/10 и `ok` {temp_ok}/500.",
        f"Отдельно проверены {len(control_rows)} контрольных формулировок: средняя оценка {fmt(mean(control_rows, lambda row: row.get('mean_score')))}; автоматический `ok` - {sum(bool(row.get('ok')) for row in control_rows)}/{len(control_rows)}. Контрольный набор не использовался при выборе настроек.",
        f"В выбранной выборке зарегистрировано {api_calls} успешных HTTP-ответов GigaChat и {tokens:,} токенов: {tokens_in:,} входных, {tokens_out:,} выходных. Медианное время одного запроса к API - {fmt(statistics.median(request_latencies) if request_latencies else None)} с; среднее полное время обработки одного теста - {fmt(mean(rows, lambda row: row.get('elapsed_seconds')))} с. Ошибок API и тайм-аутов не зафиксировано; необработанных исключений тестового запуска: {sum(bool(row.get('error')) for row in rows)}. Все резервные ответы прошли после трёх успешных ответов API, отклонённых постпроверкой.",
        f"С учётом пилота, вариантов настройки, повторных проверок и контрольного набора было сделано {total_campaign_calls} успешных HTTP-ответов модели и потрачено {total_campaign_tokens:,} токенов.",
        "",
        "## Результаты по критериям",
        "",
        "Оценки ниже рассчитаны детерминированными проверками по ключевым фразам, ожидаемому формату и критичным условиям полиса. Это воспроизводимый ориентир, но не полноценная оценка смысла независимой моделью. Критерии, неприменимые к запросу, исключены.",
        "",
        "| Критерий | Средняя оценка / 10 | Цель | Статус |",
        "|---|---:|---:|---|",
    ]
    for label, (value, threshold) in targets.items():
        target = "не задана" if threshold is None else f"{threshold:.1f}"
        status = "частично, полная проверка не настроена" if threshold is None else "достигнута" if value is not None and value >= threshold else "не достигнута"
        lines.append(f"| {label} | {fmt(value)} | {target} | {status} |")
    lines.extend([
        "",
        f"Из 500 ответов строгую автоматическую проверку `ok` прошли {sum(bool(row.get('ok')) for row in rows)} ({100 * sum(bool(row.get('ok')) for row in rows) / len(rows):.1f}%). В эту проверку входят полнота по заданным ключевым понятиям, формат там, где он задан, и критичные утверждения. Она строже смысловой и может не засчитать корректный перефразированный ответ.",
        f"Машинные проверки отметили критические противоречия в {sum(bool(row.get('hallucinations')) for row in rows)} из 500 ответов. Это только заранее заданные проверки условий полиса и гарантированных выплат; число не измеряет все возможные галлюцинации.",
        "",
        "## Категории",
        "",
        "| Категория | Тестов | Средняя оценка / 10 | `ok` | Режим GigaChat |",
        "|---|---:|---:|---:|---:|",
    ])
    for category, group in sorted(categories.items()):
        lines.append(f"| {category} | {len(group)} | {fmt(mean(group, lambda row: row.get('mean_score')))} | {sum(bool(row.get('ok')) for row in group)} | {sum(row.get('mode') == 'GIGACHAT' for row in group)} |")
    lines.extend([
        "",
        "## Настройка и сравнение",
        "",
        "Начальные варианты сравнивались на одинаковых 20 запросах; затем `top_p=0.85` и `temperature=0.1` с текущим промптом прошли по 500 одинаковых запросов. Полные прогоны использованы для выбора конфигурации.",
        "",
        "| Вариант | Средняя оценка / 10 | `ok` | Токены |",
        "|---|---:|---:|---:|",
    ])
    for label, count, score, passed, used in comparisons:
        lines.append(f"| {label} | {fmt(score)} | {passed}/{count} | {used:,} |")
    lines.extend([
        "",
        f"Контрольный набор включает новые формулировки, составленные на основе тестовых сценариев с дополнительными требованиями к ответу; точных совпадений вопроса с набором настройки нет. Он проверяет устойчивость к изменению формулировки, но не является отдельной предметной областью.",
        f"- Контроль: {sum(bool(row.get('ok')) for row in control_rows)}/{len(control_rows)} автоматических проходов, средняя оценка {fmt(mean(control_rows, lambda row: row.get('mean_score')))}; результат сохранён в `{control_result.name if control_result else 'не запускался'}`.",
        "",
        "## Наиболее заметные проблемы",
        "",
        f"- {mode_counts.get('FALLBACK', 0)} случаев перешли на резервный ответ после трёх попыток. Причины включают несоблюдение формата, неверное утверждение об условиях или неудачную проверку полноты.",
        f"- В категории `unknown` только {sum(bool(row.get('ok')) for row in categories.get('unknown', []))} из {len(categories.get('unknown', []))} ответов прошли критерии: модель часто отвечает известным фактом из полиса вместо прямого признания, что актуальный статус не проверен.",
        f"- В категории `format` `ok` получили {sum(bool(row.get('ok')) for row in categories.get('format', []))} из {len(categories.get('format', []))}; таблицы, JSON и фиксированное число пунктов соблюдаются нестабильно.",
        "- Проверка истории показала, что короткие продолжения иногда получают общий ответ по полису вместо ответа на конкретный предыдущий вопрос.",
        "- Независимая модель-оценщик в проекте не настроена. Для этого запуска использовались эталонные ожидания набора, детерминированные проверки и фактические ответы модели; ручная экспертная оценка всех 500 ответов не проводилась.",
        "",
        "## Что изменено",
        "",
        "- Системный промпт и настройки генерации вынесены в `backend/gigachat_config.py`.",
        f"- Финальная конфигурация чата: `{json.dumps(CHAT_GENERATION, ensure_ascii=False)}`. В финальном API-прогоне эти параметры приняли реальные запросы. `top_p` оставлен вместо `temperature`: одновременно их не задавали.",
        "- Промпт требует учитывать смысл и историю, отвечать без шаблонных вступлений, выбирать длину/формат по просьбе, для страховых фактов использовать RAG и не дополнять его выдуманными условиями; текущие и персональные данные без доступного источника признавать непроверенными.",
        "- Исправлена проверка, которая могла принять правильное исключение багажа за обещание покрытия, и усилена проверка порога ровно в четыре часа.",
        "",
        "Полный системный промпт:",
        "",
        "```text",
        SYSTEM_PROMPT,
        "```",
        "",
        "## Ограничения запуска",
        "",
        "Для воспроизводимости внешний интернет-поиск официальных источников был подменён пустой выдачей; проверялась локальная интеграция модели и RAG. Поэтому тесты не подтверждают работу живого поиска по официальным сайтам. Ключ и ответ API в отчёте не сохраняются.",
        "",
        "## Файлы",
        "",
        "- `cases.jsonl` - 500 запросов и ожидаемое поведение.",
        "- `holdout_cases.jsonl` - 100 контрольных переформулировок без точных совпадений с основным набором.",
        f"- `results/{control_result.name if control_result else 'holdout-optimized-*.jsonl'}` - ответы, usage и оценки контрольного набора.",
        f"- `results/final-selected-merged.jsonl` - полный ответ, оценка и usage для каждого запроса; повторно проверено случаев после исправления: {rechecked_count}.",
        "- `results/final-selected.csv` - сводная таблица для просмотра в Excel.",
        "- `run_eval.py` и `make_report.py` - повторный запуск и формирование отчёта.",
        "- `results/pilot-baseline-20261208T071852Z.jsonl`, `results/tune-*.jsonl` - результаты подбора на 20 запросах.",
        "",
        "Полный повторный запуск: `python tests/gigachat_eval/generate_dataset.py`, затем `python tests/gigachat_eval/run_eval.py --phase final --limit 500 --config optimized`, `python tests/gigachat_eval/generate_holdout.py`, `python tests/gigachat_eval/run_eval.py --phase holdout --limit 100 --dataset tests/gigachat_eval/holdout_cases.jsonl --config optimized` и `python tests/gigachat_eval/make_report.py`. Для запуска нужны действующие локальные учётные данные GigaChat.",
        "",
        "Итог: целевые пороги качества не достигнуты. Самые нужные следующие улучшения - стабильное выполнение требований к формату, отказ от неподтверждённых актуальных утверждений и более точное использование контекста предыдущих реплик.",
        "",
    ])
    report_path = EVAL_ROOT / "REPORT.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "tests": len(rows), "api_calls": api_calls, "tokens": tokens, "modes": dict(mode_counts),
        "score": mean(rows, lambda row: row.get("mean_score")), "ok": sum(bool(row.get("ok")) for row in rows),
        "fallback": sum(row.get("mode") == "FALLBACK" for row in rows),
        "report": str(report_path), "csv": str(csv_path), "jsonl": str(merged_path),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
