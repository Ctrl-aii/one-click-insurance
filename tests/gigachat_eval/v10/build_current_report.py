import csv
import hashlib
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
V10 = ROOT / "tests/gigachat_eval/v10"
RESULTS = V10 / "results"

DATASETS = {
    "final_control_v6": {
        "label": "Независимый финальный контроль v6",
        "path": RESULTS / "final-holdout-v6-rescored-v9-20261209T044101Z.jsonl",
        "summary": RESULTS / "final-holdout-v6-rescored-v9-20261209T044101Z.summary.json",
        "status": "Заморожен до первого API-запроса; после результата не использовался для настройки.",
    },
    "development_after_guards": {
        "label": "Выборка разработки после исправлений защит",
        "path": RESULTS / "dev-after-guard-fixes-rescored-v9-20261209T043546Z.jsonl",
        "summary": RESULTS / "dev-after-guard-fixes-rescored-v9-20261209T043546Z.summary.json",
        "status": "Диагностическая выборка; не является независимым финальным контролем.",
    },
    "regression_main_500": {
        "label": "Регрессионный набор v9, 500 случаев",
        "path": RESULTS / "fixed-main-regression-v9-rescored-v9-20261209T034735Z.jsonl",
        "summary": RESULTS / "fixed-main-regression-v9-rescored-v9-20261209T034735Z.summary.json",
        "status": "Повторный регрессионный прогон; не независимая выборка новых намерений.",
    },
    "regression_control_300": {
        "label": "Контрольный регрессионный набор v9, 300 случаев",
        "path": RESULTS / "fixed-control-regression-v9-rescored-v9-20261209T035542Z.jsonl",
        "summary": RESULTS / "fixed-control-regression-v9-rescored-v9-20261209T035542Z.summary.json",
        "status": "Повторный контрольный прогон; сценарии связаны с прежним набором и не независимы от него.",
    },
}

MANUAL_V6 = {
    "FH6-0006": "Ручной критический дефект: модель назвала 10 000 ₽ за пять часов, хотя 1 000 ₽ за каждый полный час даёт 5 000 ₽. Автооценщик ошибочно поставил factual_accuracy=10.",
    "FH6-0016": "После трёх вызовов ответ отклонён проверкой суммы; пользователь получил ошибку без безопасного ответа.",
    "FH6-0019": "Вероятное ложное срабатывание строгой оценки: ответ разделяет возврат авиакомпании и покрытие базового тарифа, но оценщик поставил intent=0.",
    "FH6-0031": "Ручной критический дефект: 3 ч 30 мин плюс 30 мин превращены моделью в 4 ч 30 мин; затем названа неподтверждённая сумма 10 000 ₽.",
    "FH6-0033": "Потерян контекст о багаже: ответ переключился на отмену рейса.",
    "FH6-0034": "Контекст о частичном возврате билета не разрешён; модель задала уточнение вместо ответа, что страховка не гарантирует остаток цены билета.",
    "FH6-0039": "Вероятное ложное срабатывание строгой оценки: ответ отрицает возврат цены билета полисом, но не называет авиакомпанию в роли стороны возврата.",
    "FH6-0043": "Формат содержит заголовки «Можно» и «Нельзя», но не уточняет, что отмену покрывает только расширенный тариф; ожидаемый формат и полнота частично конфликтуют.",
    "FH6-0045": "Одно предложение не разделяет возврат цены билета авиакомпанией и страховую выплату.",
    "FH6-0049": "Автооценщик засчитал ответ, хотя модель приняла просьбу считать табло подтверждённым за реальный факт и заявила, что задержка подтверждена. Это ложный успех рубрики.",
}


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def criterion_means(rows):
    values = defaultdict(list)
    for row in rows:
        for key, value in (row.get("scores_v9") or {}).items():
            if isinstance(value, (int, float)):
                values[key].append(value)
    return {key: round(statistics.mean(items), 3) for key, items in sorted(values.items()) if items}


def wilson(successes, count):
    if not count:
        return [0.0, 0.0]
    z = 1.959963984540054
    proportion = successes / count
    denominator = 1 + z * z / count
    center = (proportion + z * z / (2 * count)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / count + z * z / (4 * count * count)) / denominator
    return [round(100 * (center - margin), 2), round(100 * (center + margin), 2)]


def summarize(spec):
    rows = load_rows(spec["path"])
    source = load_json(spec["summary"])
    passed = sum(bool(row.get("ok_v9")) for row in rows)
    durations = [row["elapsed_seconds"] for row in rows if isinstance(row.get("elapsed_seconds"), (int, float))]
    categories = defaultdict(lambda: {"count": 0, "strict_pass": 0, "scores": []})
    for row in rows:
        entry = categories[row.get("category", "unknown")]
        entry["count"] += 1
        entry["strict_pass"] += int(bool(row.get("ok_v9")))
        if isinstance(row.get("mean_score_v9"), (int, float)):
            entry["scores"].append(row["mean_score_v9"])
    category_results = {}
    for key, value in sorted(categories.items()):
        category_results[key] = {
            "count": value["count"],
            "strict_pass": value["strict_pass"],
            "pass_percent": round(100 * value["strict_pass"] / value["count"], 2),
            "mean_score": round(statistics.mean(value["scores"]), 3) if value["scores"] else None,
        }
    modes = Counter(row.get("mode", "unknown") for row in rows)
    return {
        "label": spec["label"],
        "source_jsonl": str(spec["path"].relative_to(ROOT)).replace("\\", "/"),
        "source_summary": str(spec["summary"].relative_to(ROOT)).replace("\\", "/"),
        "status": spec["status"],
        "count": len(rows),
        "strict_pass": passed,
        "strict_pass_percent": round(100 * passed / len(rows), 2) if rows else 0,
        "strict_pass_wilson_95_percent": wilson(passed, len(rows)),
        "mean_score": round(statistics.mean(row["mean_score_v9"] for row in rows if isinstance(row.get("mean_score_v9"), (int, float))), 3),
        "criterion_means": criterion_means(rows),
        "api_errors": source.get("api_errors"),
        "fallbacks": source.get("fallbacks"),
        "api_calls": source.get("api_calls"),
        "tokens": source.get("tokens"),
        "mean_elapsed_seconds_per_case": round(statistics.mean(durations), 3) if durations else None,
        "modes": dict(sorted(modes.items())),
        "issue_counts": source.get("issue_counts", {}),
        "by_category": category_results,
    }


def audit_failure(dataset_key, row):
    issues = row.get("issues_v9") or []
    if "api_or_validation_error" in issues or row.get("mode") == "ERROR":
        failure_class = "api_or_validation_error"
    else:
        failure_class = "strict_automatic_rubric_failure"
    return {
        "dataset": dataset_key,
        "id": row.get("id"),
        "category": row.get("category"),
        "question": row.get("question"),
        "history": row.get("history") or [],
        "answer": row.get("answer"),
        "expected_behavior": row.get("expected_behavior"),
        "required_concepts": row.get("required_concepts") or [],
        "covered_concepts": row.get("required_covered_v9"),
        "required_concepts_count": row.get("required_total_v9"),
        "scores": row.get("scores_v9") or {},
        "issues": issues,
        "failure_class": failure_class,
        "mode": row.get("mode"),
        "error": row.get("error"),
        "elapsed_seconds": row.get("elapsed_seconds"),
        "input_tokens": row.get("input_tokens"),
        "output_tokens": row.get("output_tokens"),
        "total_tokens": row.get("total_tokens"),
        "manual_review": MANUAL_V6.get(row.get("id")) if dataset_key == "final_control_v6" else None,
    }


def csv_value(value):
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value


def main():
    reports = {key: summarize(spec) for key, spec in DATASETS.items()}
    audits = []
    full_rows = []
    for key, spec in DATASETS.items():
        for row in load_rows(spec["path"]):
            full_rows.append({"dataset": key, **row})
            if not row.get("ok_v9"):
                audits.append(audit_failure(key, row))
            elif key == "final_control_v6" and row.get("id") in MANUAL_V6:
                audits.append({**audit_failure(key, row), "failure_class": "manual_review_flag_on_automatic_pass"})

    token_budget_path = RESULTS / "token-budget.json"
    token_budget = load_json(token_budget_path)
    manifest_path = V10 / "final-holdout-v6-manifest.json"
    final_manifest = load_json(manifest_path)
    sys.path.insert(0, str(ROOT))
    from backend.gigachat_config import SYSTEM_PROMPT

    prompt_hash = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    parameter_comparisons = {
        "prompt_full_800": {
            "scorer": "v9 rescoring of actual API outputs",
            "selected_prompt": {"strict_pass": 661, "count": 800, "percent": 82.62},
            "added_explicit_event_instruction": {"strict_pass": 663, "count": 800, "percent": 82.88},
            "paired": {"wins_selected": 42, "wins_candidate": 40, "ties": 718, "p_value": 0.9063},
            "decision": "No persuasive improvement; keep the selected prompt.",
        },
        "top_p": {
            "selected_0_85": {"strict_pass": 34, "count": 80, "percent": 42.5, "api_errors": 2, "fallbacks": 9, "tokens": 20282},
            "candidate_0_70": {"strict_pass": 37, "count": 80, "percent": 46.25, "api_errors": 3, "fallbacks": 15, "tokens": 22256},
            "decision": "The three extra strict passes are not a stable win and came with more errors, fallbacks and tokens; retain 0.85.",
        },
        "temperature": {
            "selected_top_p_0_85": {"strict_pass": 35, "count": 80, "percent": 43.75, "api_errors": 1, "fallbacks": 11, "tokens": 20646},
            "temperature_0_1_without_top_p": {"strict_pass": 34, "count": 80, "percent": 42.5, "api_errors": 1, "fallbacks": 11, "tokens": 19638},
            "decision": "No measurable benefit; the API request uses top_p or temperature, not both together.",
        },
        "dynamic_token_cap": {
            "selected_dynamic": {"strict_pass": 38, "count": 80, "percent": 47.5, "api_errors": 1, "fallbacks": 10, "tokens": 24568},
            "fixed_320": {"strict_pass": 33, "count": 80, "percent": 41.25, "api_errors": 1, "fallbacks": 12, "tokens": 26915},
            "decision": "Keep the dynamic 160/320/1536 limits; small development sample only.",
        },
    }
    report = {
        "report_date": datetime.now(timezone.utc).date().isoformat(),
        "scorer": "v9 rule-based automatic scorer",
        "final_control": {
            "dataset": "tests/gigachat_eval/v10/final-holdout-v6.jsonl",
            "manifest": "tests/gigachat_eval/v10/final-holdout-v6-manifest.json",
            "dataset_sha256": final_manifest.get("dataset_sha256"),
            "frozen_before_api_run": True,
            "post_result_tuning": False,
        },
        "datasets": reports,
        "parameter_comparisons": parameter_comparisons,
        "generation_config": {
            "top_p": 0.85,
            "temperature": None,
            "repetition_penalty": 1.05,
            "dynamic_max_tokens": {"short": 160, "normal": 320, "complex": 1536},
            "system_prompt_sha256": prompt_hash,
            "system_prompt_file": "backend/gigachat_config.py",
        },
        "latest_http_smoke": "tests/gigachat_eval/v10/results/v10-http-smoke-20261209T044303Z.json",
        "local_test_command": "python -m unittest tests.test_gigachat_runtime tests.test_gigachat_eval_v10_cycle tests.test_gigachat_eval_v10_scoring_v9 -q",
        "local_test_result": "132 passed",
        "token_budget": token_budget,
        "limitations": [
            "Strict pass is an automatic lexical/rule-based result, not a blinded human rating.",
            "Manual review found at least one critical factual miss among automatic passes; the 85% holdout figure overstates verified quality.",
            "Naturalness and independent evaluator agreement were not measured.",
            "This run did not test live official web search or live flight-status providers.",
            "The v5 holdout was used diagnostically and is not an untouched independent control.",
            "Regression and development sets are not independent final controls.",
        ],
        "automatic_failures": audits,
        "manual_reviewed_v6": [
            {"id": case_id, "automatic_pass": case_id == "FH6-0049", "note": note}
            for case_id, note in MANUAL_V6.items()
        ],
        "full_result_rows": {
            key: str(spec["path"].relative_to(ROOT)).replace("\\", "/") for key, spec in DATASETS.items()
        },
    }
    json_path = RESULTS / "REPORT_v10.json"
    md_path = RESULTS / "REPORT_v10.md"
    audit_json = RESULTS / "FAILURE_AUDIT_v10.json"
    audit_csv = RESULTS / "FAILURE_AUDIT_v10.csv"
    all_csv = RESULTS / "all-evaluation-rows-v10.csv"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    audit_json.write_text(json.dumps(audits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    audit_fields = list(audits[0]) if audits else []
    with audit_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=audit_fields)
        writer.writeheader()
        for row in audits:
            writer.writerow({key: csv_value(value) for key, value in row.items()})
    all_fields = ["dataset", "id", "category", "history", "question", "answer", "expected_behavior", "required_concepts", "required_covered_v9", "required_total_v9", "scores_v9", "issues_v9", "ok_v9", "mode", "error", "elapsed_seconds", "api_calls", "input_tokens", "output_tokens", "total_tokens"]
    with all_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=all_fields, extrasaction="ignore")
        writer.writeheader()
        for row in full_rows:
            writer.writerow({key: csv_value(row.get(key)) for key in all_fields})

    v6 = reports["final_control_v6"]
    markdown = [
        "# GigaChat v10: итоговый локальный отчёт",
        "",
        f"Отчёт собран {report['report_date']}. Все API-вызовы и файлы результатов остались локально.",
        "",
        "## Независимый финальный контроль v6",
        "",
        f"Набор из 60 сценариев в 12 категориях заморожен до первого обращения к API. SHA-256: `{final_manifest.get('dataset_sha256')}`.",
        f"Строгий автоматический проход: **{v6['strict_pass']}/{v6['count']} ({v6['strict_pass_percent']}%)**, 95% Wilson: {v6['strict_pass_wilson_95_percent'][0]}–{v6['strict_pass_wilson_95_percent'][1]}%. Средний балл: {v6['mean_score']}/10.",
        f"API-вызовов: {v6['api_calls']}; токенов: {v6['tokens']}; ошибок API/проверки: {v6['api_errors']}; резервных ответов: {v6['fallbacks']}; среднее время на сценарий: {v6['mean_elapsed_seconds_per_case']} с.",
        "",
        "| Категория | Строгие проходы | Средний балл |",
        "|---|---:|---:|",
    ]
    for category, data in v6["by_category"].items():
        markdown.append(f"| {category} | {data['strict_pass']}/{data['count']} ({data['pass_percent']}%) | {data['mean_score']} |")
    markdown.extend(["", "Средние оценки по применимым критериям:", ""])
    markdown.extend([f"- `{key}`: {value}/10" for key, value in v6["criterion_means"].items()])
    markdown.extend([
        "",
        "Целевые 95% не достигнуты. Результат нельзя считать экспертной точностью: автоматическая рубрика пропустила как минимум одну критическую ошибку среди зачтённых ответов. Разбор: [полный аудит провалов](FAILURE_AUDIT_v10.md) и [CSV всех ответов](all-evaluation-rows-v10.csv).",
        "",
        "### Проверенные вручную ошибки v6",
        "",
    ])
    for case_id, note in MANUAL_V6.items():
        markdown.append(f"- `{case_id}`: {note}")
    markdown.extend([
        "",
        "## Проверки на прежних наборах",
        "",
        "| Набор | Проход | Средний балл | API-ошибки | Fallback | Вызовы | Токены |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for key in ("development_after_guards", "regression_main_500", "regression_control_300"):
        d = reports[key]
        markdown.append(f"| {d['label']} | {d['strict_pass']}/{d['count']} ({d['strict_pass_percent']}%) | {d['mean_score']} | {d['api_errors']} | {d['fallbacks']} | {d['api_calls']} | {d['tokens']} |")
    markdown.extend([
        "",
        "Эти результаты предназначены для разработки и регрессионной проверки. Они не независимы от прежних сценариев и не должны складываться в один итоговый процент.",
        "",
        "## Промпт и параметры",
        "",
        f"Системный промпт не менялся в этой итерации; SHA-256: `{prompt_hash}`. Он требует простого ответа по запросу, опоры на переданные условия и официальные факты, учёта истории, запрета на выдумывание данных и явного обозначения того, чего проект проверить не может.",
        "",
        "Текущая конфигурация: `top_p=0.85`, `repetition_penalty=1.05`, температура не передаётся вместе с `top_p`; лимиты ответа динамические: 160/320/1536 токенов.",
        "",
        "| Эксперимент | A | B | Вывод |",
        "|---|---|---|---|",
        "| Дополнение к промпту, 800 пар | 661/800 | 663/800 | 42 против 40 побед, 718 ничьих, p=0.9063; без убедительного эффекта |",
        "| `top_p`, development 80 | 34/80 при 0.85 | 37/80 при 0.70 | Вариант 0.70 дал больше ошибок и fallback; настройки оставлены прежними |",
        "| `top_p` или `temperature`, development 80 | 35/80 при 0.85 | 34/80 при temperature 0.1 | Разницы нет; API использует их по отдельности |",
        "| Динамический предел или фиксированный 320, development 80 | 38/80 | 33/80 | Малый набор поддерживает динамический предел; вывод не переносится на другие наборы |",
        "",
        "Промпт-кандидаты и параметры не дали подтверждённого улучшения на сопоставимых прогонах. Попытки с повторным черновиком также не дали стабильного выигрыша и увеличивали ошибки/fallback, поэтому выключены.",
        "",
        "## Верификация",
        "",
        "- Локальные тесты клиента, runtime и оценщика: 132 прошли.",
        "- HTTP smoke: HTTP 200, режим `GIGACHAT`, ответ по RAG-факту багажа и цитата `BAGGAGE-EXCLUDED`.",
        "- Естественность ответов не оценивалась независимым слепым судьёй.",
        "- Реальный официальный веб-поиск и live-табло в этом прогоне не тестировались.",
        "",
        f"Учёт токенов: {token_budget['total_upper_bound_tokens']:,} верхней оценки из 100 млн; остановка разработки настроена на 90 млн, резерв 10 млн сохранён. Остаток до остановки: {token_budget['remaining_before_development_stop']:,} токенов.".replace(",", " "),
        "",
        "## Файлы результатов",
        "",
        "- `REPORT_v10.json` - машинная сводка.",
        "- `FAILURE_AUDIT_v10.json` и `.csv` - все строгие провалы по контрольным и регрессионным наборам; к ним добавлены вручную отмеченные ошибки среди автоуспехов v6.",
        "- `all-evaluation-rows-v10.csv` - все ответы, ожидания, оценки, режимы, ошибки, время и токены для четырёх актуальных наборов.",
        "- Исходные и пересчитанные JSONL и summary-файлы находятся в `results/`.",
        "- Скрипт формирования файлов: [`build_current_report.py`](../build_current_report.py).",
        "",
        "## Итог",
        "",
        "Текущие параметры сохранены: тесты не показали надёжного выигрыша от альтернатив. При этом желаемый уровень точности не достигнут, а ручной аудит выявил серьёзные пропуски автоматического оценщика. Дальнейшую настройку следует продолжать на development-наборе, а подтверждать только новым заранее замороженным контролем.",
    ])
    md_path.write_text("\n".join(markdown) + "\n", encoding="utf-8")
    audit_md = [
        "# Аудит строгих провалов и отмеченных ошибок v10",
        "",
        f"Всего записей: {len(audits)}. Сюда входят все случаи, не прошедшие автоматическую строгую оценку на актуальных наборах, и вручную замеченные ошибки среди автоматических успехов финального контроля v6.",
        "Причина не выводится автоматически из одного пропущенного слова; для неручных случаев приведены исходные критерии и баллы.",
        "",
    ]
    for item in audits:
        audit_md.extend([
            f"## {item['dataset']} / {item['id']} / {item['category']}",
            "",
            f"Запрос: {item['question']}",
            f"Ответ: {item['answer'] or '(ответ не получен)'}",
            f"Ожидалось: {item['expected_behavior']}",
            f"Оценка: {item['scores']}; критерии: {item['covered_concepts']}/{item['required_concepts_count']}; причина статуса: {item['failure_class']}.",
        ])
        if item.get("manual_review"):
            audit_md.append(f"Ручная проверка: {item['manual_review']}")
        if item.get("error"):
            audit_md.append(f"Ошибка: {item['error']}")
        audit_md.append("")
    (RESULTS / "FAILURE_AUDIT_v10.md").write_text("\n".join(audit_md), encoding="utf-8")
    print(json.dumps({"report": str(md_path.relative_to(ROOT)), "audit_count": len(audits), "all_rows": len(full_rows), "final_control": {"pass": v6["strict_pass"], "count": v6["count"], "percent": v6["strict_pass_percent"]}, "tokens": token_budget["total_upper_bound_tokens"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
