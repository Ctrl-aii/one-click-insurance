import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
V10 = ROOT / "tests/gigachat_eval/v10"
RESULTS = V10 / "results"

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

def wilson(successes, count, z=1.96):
    if not count:
        return None
    p = successes / count
    d = 1 + z*z/count
    c = (p + z*z/(2*count)) / d
    m = z * math.sqrt(p*(1-p)/count + z*z/(4*count*count)) / d
    return [round(100*(c-m), 2), round(100*(c+m), 2)]

def combined(paths):
    rows = [row for path in paths for row in load_rows(path)]
    scores = [row.get("mean_score_v9") for row in rows if row.get("mean_score_v9") is not None]
    passed = sum(bool(row.get("ok_v9")) for row in rows)
    modes = Counter(row.get("mode", "unknown") for row in rows)
    return {
        "count": len(rows), "strict_pass": passed,
        "strict_pass_percent": round(100*passed/max(1,len(rows)),2),
        "strict_pass_wilson_95_percent": wilson(passed,len(rows)),
        "mean_score": round(statistics.mean(scores),3) if scores else None,
        "api_errors": modes.get("ERROR",0), "fallbacks": modes.get("FALLBACK",0),
        "gigachat_answers": modes.get("GIGACHAT",0),
        "api_calls": sum(row.get("api_calls",0) for row in rows),
        "tokens": sum(row.get("total_tokens",0) for row in rows),
    }

def paired(left_path, right_path):
    left = {row["id"]:row for row in load_rows(left_path)}
    right = {row["id"]:row for row in load_rows(right_path)}
    common = left.keys() & right.keys()
    wins = sum(bool(left[i].get("ok_v9")) and not bool(right[i].get("ok_v9")) for i in common)
    losses = sum(bool(right[i].get("ok_v9")) and not bool(left[i].get("ok_v9")) for i in common)
    ties = len(common)-wins-losses
    n = wins+losses
    p = 1.0 if n == 0 else min(1.0, 2*sum(math.comb(n,k) for k in range(min(wins,losses)+1))/2**n)
    return {"paired":len(common),"left_wins":wins,"right_wins":losses,"ties":ties,"two_sided_sign_test_p":round(p,4)}

final_path = RESULTS / "final-holdout-v3-rescored-v9-20261209T025316Z.jsonl"
final_rows = load_rows(final_path)
final_raw_path = RESULTS / "v10-final-holdout-v3-selected-20261209T025006Z.jsonl"
full_selected = RESULTS / "final-selected-rescored-v9-20261209T024247Z.jsonl"
full_explicit = RESULTS / "final-explicit-events-rescored-v9-20261209T024249Z.jsonl"
base_main = RESULTS / "baseline-main-rescored-v9-20261209T024249Z.jsonl"
base_control = RESULTS / "baseline-control-rescored-v9-20261209T024250Z.jsonl"
compact_main = RESULTS / "rejected-compact-main-rescored-v9-20261209T024251Z.jsonl"
compact_control = RESULTS / "rejected-compact-control-rescored-v9-20261209T024251Z.jsonl"
intent_selected = RESULTS / "dev80-selected-rescored-v9-20261209T024927Z.jsonl"
intent_candidate = RESULTS / "dev80-intent-first-rescored-v9-20261209T024927Z.jsonl"
legacy_main = RESULTS / "legacy-v9-main-rescored-v9-20261209T025458Z.jsonl"
legacy_control = RESULTS / "legacy-v9-control-rescored-v9-20261209T025459Z.jsonl"
config_path = ROOT / "backend/gigachat_config.py"
config_text = config_path.read_text(encoding="utf-8")
prompt = config_text.split("SYSTEM_PROMPT = ",1)[1].split("\n\nWEATHER_SYSTEM_PROMPT",1)[0].strip()
import ast
prompt = ast.literal_eval(prompt)
import hashlib
prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

criteria = defaultdict(list)
by_category = defaultdict(list)
for row in final_rows:
    for key, value in (row.get("scores_v9") or {}).items():
        if value is not None:
            criteria[key].append(value)
    by_category[row.get("category","unknown")].append(row)
criterion_summary = {
    key: {"mean":round(statistics.mean(values),3),"applicable":len(values),"at_least_9_percent":round(100*sum(v>=9 for v in values)/len(values),2)}
    for key,values in sorted(criteria.items()) if values
}
category_summary = {
    key:{"count":len(rows),"strict_pass":sum(bool(row.get("ok_v9")) for row in rows),"strict_pass_percent":round(100*sum(bool(row.get("ok_v9")) for row in rows)/len(rows),2),"mean_score":round(statistics.mean([row["mean_score_v9"] for row in rows if row.get("mean_score_v9") is not None]),3) if any(row.get("mean_score_v9") is not None for row in rows) else None}
    for key,rows in sorted(by_category.items())
}
final_modes=Counter(row.get("mode","unknown") for row in final_rows)
final_summary={
    "count":len(final_rows),"strict_pass":sum(bool(row.get("ok_v9")) for row in final_rows),
    "strict_pass_percent":round(100*sum(bool(row.get("ok_v9")) for row in final_rows)/len(final_rows),2),
    "strict_pass_wilson_95_percent":wilson(sum(bool(row.get("ok_v9")) for row in final_rows),len(final_rows)),
    "mean_score":round(statistics.mean([row["mean_score_v9"] for row in final_rows if row.get("mean_score_v9") is not None]),3),
    "modes":dict(final_modes),"api_calls":sum(row.get("api_calls",0) for row in final_rows),
    "tokens":sum(row.get("total_tokens",0) for row in final_rows),
    "input_tokens":sum(row.get("input_tokens",0) for row in final_rows),"output_tokens":sum(row.get("output_tokens",0) for row in final_rows),
    "mean_latency_seconds":round(statistics.mean([row.get("elapsed_seconds",0) for row in final_rows]),3),
    "issue_counts":dict(Counter(issue for row in final_rows for issue in row.get("issues_v9",[]))),
    "categories":category_summary,"criteria":criterion_summary,
}
summary={
    "created_utc":datetime.now(timezone.utc).isoformat(),
    "version":"GigaChat v10 continuation from v9",
    "local_only":True,"github_upload":False,
    "final_holdout":{
        "dataset":"tests/gigachat_eval/v10/final-holdout-v3.jsonl",
        "dataset_sha256":load_json(V10/"final-holdout-v3-manifest.json")["dataset_sha256"],
        "run_output":str(final_raw_path.relative_to(ROOT)),
        "rescored_output":str(final_path.relative_to(ROOT)),
        "scorer":"scoring_v9; fixed before model run",
        **final_summary,
    },
    "prompt_comparison_full_800":{
        "selected":combined([full_selected]),"explicit_events":combined([full_explicit]),
        "paired":paired(full_selected,full_explicit),
        "selected_file":str(full_selected.relative_to(ROOT)),"explicit_events_file":str(full_explicit.relative_to(ROOT)),
    },
    "prompt_comparison_legacy_800":{
        "original_prompt":combined([base_main,base_control]),"compact_candidate":combined([compact_main,compact_control]),
        "main_file":str(base_main.relative_to(ROOT)),"control_file":str(base_control.relative_to(ROOT)),
    },
    "prompt_comparison_development_80":{
        "selected":combined([intent_selected]),"intent_first":combined([intent_candidate]),
        "paired":paired(intent_selected,intent_candidate),
        "selected_file":str(intent_selected.relative_to(ROOT)),"intent_first_file":str(intent_candidate.relative_to(ROOT)),
    },
    "legacy_v9_rescored_with_v9":{
        "main":combined([legacy_main]),"control":combined([legacy_control]),
        "combined":combined([legacy_main,legacy_control]),
    },
    "generation":{"top_p":0.85,"temperature":None,"repetition_penalty":1.05,"max_tokens":{"short":160,"normal":320,"complex":1536},"system_prompt_sha256":prompt_hash,"system_prompt":prompt},
    "tests":{"unittest_passed":125,"unittest_failed":0,"http_smoke":{"status":"passed","http_status":200,"mode":"GIGACHAT"}},
    "budget":load_json(RESULTS/"token-budget.json"),
    "limitations":[
        "Strict pass is an automated rule-based metric, not an independent human or model judgment.",
        "Naturalness and style fit were not measured; no independent evaluator was available.",
        "The scorer has known false negatives and false positives, including exact yes/no answers and lexical matching of the word ticket as a document example.",
        "Current live flight data was not validated by these language-quality tests.",
        "No prompt/configuration change was selected from the final holdout; the original prompt remains selected because the tested alternatives were not reliably better."
    ],
}
json_path=RESULTS/"REPORT_v10.json"
json_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def pct(value): return f"{value:.2f}%"
def table(headers, rows):
    lines=["| "+" | ".join(headers)+" |","|"+"|".join("---" for _ in headers)+"|"]
    lines += ["| "+" | ".join(str(x) for x in row)+" |" for row in rows]
    return "\n".join(lines)

cat_rows=[]
for key,item in category_summary.items(): cat_rows.append((key,f"{item['strict_pass']}/{item['count']}",pct(item['strict_pass_percent']),item['mean_score']))
crit_rows=[]
for key,item in criterion_summary.items(): crit_rows.append((key,item['mean'],item['applicable'],pct(item['at_least_9_percent'])))
worst=sorted([row for row in final_rows if row.get("mean_score_v9") is not None and not row.get("ok_v9")],key=lambda row:row["mean_score_v9"])[:8]
worst_lines=[]
for row in worst:
    q=str(row.get("question","" )).replace("|","/").replace("\n"," ")
    a=str(row.get("answer","") or row.get("error","")).replace("|","/").replace("\n"," ")
    worst_lines.append((row.get("id"),row.get("category"),f"{row.get('mean_score_v9')}/10",q,a,"; ".join(row.get("issues_v9",[]))))
md=[
"# Отчёт GigaChat v10",
"",
"Отчёт собран из сохранённых реальных вызовов приложения. Все артефакты локальные; публикации в GitHub не было.",
"",
"## Итоговая независимая проверка",
"",
f"Новый набор содержит 120 случаев, по 10 в 12 категориях. Он заморожен до первого запроса; SHA-256: `{summary['final_holdout']['dataset_sha256']}`. Замороженный v2 не читался и не изменялся.",
"",
f"Строгий автоматический проход: **{final_summary['strict_pass']}/{final_summary['count']} ({pct(final_summary['strict_pass_percent'])})**, 95% интервал Wilson {final_summary['strict_pass_wilson_95_percent']}. Средняя оценка {final_summary['mean_score']}/10. Цель 95% строгих проходов не достигнута.",
"",
f"Режимы: {final_modes.get('GIGACHAT',0)} ответов GigaChat, {final_modes.get('FALLBACK',0)} запасных ответов, {final_modes.get('ERROR',0)} случаев без ответа. Учтено {final_summary['api_calls']} вызовов API, {final_summary['tokens']:,} токенов ({final_summary['input_tokens']:,} входных, {final_summary['output_tokens']:,} выходных), среднее время {final_summary['mean_latency_seconds']} с на случай.",
"",
"### Результаты по категориям",
"",
table(["Категория","Прошло","Доля","Средний балл"],cat_rows),
"",
"### Средние оценки по применимым критериям",
"",
table(["Критерий","Среднее /10","Оценено","Доля оценок ≥9"],crit_rows),
"",
"Естественность и соответствие стилю не измерялись. Полнота и сопротивление внедрению инструкций остаются слабее остальных критериев. Ниже 9/10 по среднему также полнота, использование истории, RAG и устойчивость к внедрению инструкций.",
"",
"## Сравнение промптов",
"",
f"На тех же 800 случаях исходный промпт дал {summary['prompt_comparison_full_800']['selected']['strict_pass']}/800 ({pct(summary['prompt_comparison_full_800']['selected']['strict_pass_percent'])}), правка «ответить по каждому названному событию» — {summary['prompt_comparison_full_800']['explicit_events']['strict_pass']}/800 ({pct(summary['prompt_comparison_full_800']['explicit_events']['strict_pass_percent'])}). Парные проходы: {summary['prompt_comparison_full_800']['paired']['left_wins']} побед исходного, {summary['prompt_comparison_full_800']['paired']['right_wins']} варианта, {summary['prompt_comparison_full_800']['paired']['ties']} ничьих; двухсторонний sign-test p={summary['prompt_comparison_full_800']['paired']['two_sided_sign_test_p']}. Эффект статистически неубедителен, рабочий промпт не менялся.",
"",
f"Ранее собранные ответы v9, пересчитанные тем же v9 оценщиком: {summary['legacy_v9_rescored_with_v9']['combined']['strict_pass']}/800 ({pct(summary['legacy_v9_rescored_with_v9']['combined']['strict_pass_percent'])}). Повтор исходной конфигурации v10 на 800 случаях: {summary['prompt_comparison_legacy_800']['original_prompt']['strict_pass']}/800; компактный промпт: {summary['prompt_comparison_legacy_800']['compact_candidate']['strict_pass']}/800. Это разные API прогоны, поэтому сравнение историческое и не изолирует влияние одной правки.",
"",
f"Отдельный dev A/B на 80 случаях: текущий промпт {summary['prompt_comparison_development_80']['selected']['strict_pass']}/80, вариант intent-first {summary['prompt_comparison_development_80']['intent_first']['strict_pass']}/80. Парные исходы: {summary['prompt_comparison_development_80']['paired']['left_wins']} против {summary['prompt_comparison_development_80']['paired']['right_wins']}, {summary['prompt_comparison_development_80']['paired']['ties']} ничьих. Кандидат не выбран.",
"",
"## Проблемные случаи и оценщик",
"",
"Среди самых низких оценок часто встречаются сложные многочастные запросы и короткие продолжения истории. Три случая завершились ошибкой после повторных запросов. Пример из выборочной проверки: ответ «Нет» на запрос «ответь только да или нет» корректен, но автоматический оценщик не засчитал его из-за проверки релевантности и полноты по словам. Ещё два автоматических флага по расходным документам/повторному подтверждению при просмотре ответа выглядят ложными срабатываниями правил. Это снижает доверие к строгому проценту; его нельзя выдавать за независимую оценку качества.",
"",
table(["ID","Категория","Средний балл","Запрос","Ответ","Автоматические флаги"],worst_lines),
"",
"Автоматически выявленные нежелательные сведения не позволяют честно оценить долю галлюцинаций: один детектор срабатывает на слово «билет» как на название документа, даже когда ответ обсуждает возврат цены билета. Отсутствие других флагов не доказывает отсутствие галлюцинаций. Поэтому целевой показатель 98% не заявляется достигнутым.",
"",
"## Итоговая конфигурация",
"",
f"Системный промпт оставлен без изменений: SHA-256 `{prompt_hash}`; полный текст находится в `backend/gigachat_config.py` и поле `generation.system_prompt` в JSON отчёте. Параметры: `top_p=0.85`, `repetition_penalty=1.05`, температура не передаётся вместе с `top_p`; лимит вывода адаптивный — 160 токенов для короткого запроса, 320 для обычного, до 1536 для сложного.",
"",
"Официальная документация GigaChat: [параметры gRPC API](https://developers.sber.ru/docs/ru/gigachat/api/reference-grpc) и [подсказки по настройке промптов](https://developers.sber.ru/help/gigachat-api/prompt-engineering).",
"",
"## Тесты, бюджет и ограничения",
"",
"`python -m unittest tests.test_gigachat_runtime tests.test_gigachat_eval_v10_cycle tests.test_gigachat_eval_v10_scoring_v9 -q` — 125/125 пройдено. Реальный HTTP smoke — HTTP 200, режим `GIGACHAT`.",
"",
f"Общий консервативный учёт: {summary['budget']['total_upper_bound_tokens']:,} токенов из разрешённых 90 млн для разработки; минимум 10 млн зарезервирован для финального прогона. Бюджет: `tests/gigachat_eval/v10/results/token-budget.json`; вызовы: `token-usage.jsonl`.",
"",
"Независимая модель-судья недоступна. Слепая оценка естественности не проводилась. Проверка языка и полноты основана на правилах и обязательных понятиях. Эти тесты не подтверждают актуальность расписания или фактического статуса рейса; такие сигналы нужно оценивать отдельным интеграционным тестом.",
"",
"## Файлы",
"",
"- Полные ответы: `final-holdout-v3-rescored-v9-20261209T025316Z.jsonl` и исходный вызов `v10-final-holdout-v3-selected-20261209T025006Z.jsonl`.",
"- Полные пары промптов и сводки: `final-selected-*`, `final-explicit-events-*`, `baseline-*`, `rejected-compact-*`, `dev80-*`.",
"- Воспроизводимый запуск: `tests/gigachat_eval/run_direct_eval.py`; пересчёт: `tests/gigachat_eval/v10/rescore_v9_outputs.py`.",
"- Набор и манифест: `final-holdout-v3.jsonl`, `final-holdout-v3-manifest.json`.",
""
]
(RESULTS/"REPORT_v10.md").write_text("\n".join(md),encoding="utf-8")
print(json.dumps({"json":str(json_path.relative_to(ROOT)),"markdown":str((RESULTS/"REPORT_v10.md").relative_to(ROOT)),"holdout":final_summary,"prompt_hash":prompt_hash},ensure_ascii=False))
