import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / "tests/gigachat_eval/v9_full_package"
TARGET_PARENT = (ROOT / "tests/gigachat_eval").resolve()
TARGET = TARGET.resolve()


def remove_previous_generated_files():
    manifest_path = TARGET / "PACKAGE_SHA256SUMS.json"
    if not manifest_path.exists():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for item in manifest.get("files", []):
        destination = (TARGET / item.get("package_path", "")).resolve()
        try:
            destination.relative_to(TARGET)
        except ValueError:
            continue
        if destination.is_file():
            destination.unlink()
    for directory in sorted((path for path in TARGET.rglob("*") if path.is_dir()), key=lambda path: len(path.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass


if TARGET.parent != TARGET_PARENT or TARGET.name != "v9_full_package":
    raise RuntimeError("Unexpected package target")

TARGET.mkdir(parents=True, exist_ok=True)
remove_previous_generated_files()
COPIED = []
COPIED_PATHS = set()


def copy_file(source, relative):
    source = Path(source).resolve()
    destination = (TARGET / relative).resolve()
    destination.relative_to(TARGET)
    package_path = str(relative).replace("\\", "/")
    if package_path in COPIED_PATHS:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    COPIED_PATHS.add(package_path)
    COPIED.append({
        "source": str(source.relative_to(ROOT)).replace("\\", "/"),
        "package_path": package_path,
        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "bytes": destination.stat().st_size,
    })


def copy_if_present(source, relative):
    if Path(source).is_file():
        copy_file(source, relative)


source_v9 = ROOT / "tests/gigachat_eval/v9"
for path in sorted(source_v9.rglob("*")):
    if path.is_file() and "__pycache__" not in path.parts:
        copy_file(path, Path("original_v9") / path.relative_to(source_v9))

v10 = ROOT / "tests/gigachat_eval/v10"
code_paths = [
    "audit_v9_failures_v8.py",
    "build_final_holdout_v3.py",
    "build_final_holdout_v6.py",
    "build_final_holdout_v8.py",
    "build_v9_regression_sets.py",
    "compare_paired_eval.py",
    "build_current_report.py",
    "package_v9.py",
    "rescore_v9.py",
    "rescore_v9_outputs.py",
    "run_failure_cycle.py",
    "run_http_smoke.py",
    "scoring_v5.py",
    "scoring_v6.py",
    "scoring_v7.py",
    "scoring_v8.py",
    "scoring_v9.py",
    "scoring_v10.py",
    "token_budget.py",
    "rubric-corrections-v1.json",
    "rubric-corrections-v2.json",
    "rubric-corrections-v3.json",
    "development-cohort-v3.jsonl",
    "development-cohort-v3-manifest.json",
    "final-holdout-v3.jsonl",
    "final-holdout-v3-manifest.json",
    "final-holdout-v6.jsonl",
    "final-holdout-v6-manifest.json",
    "final-holdout-v8.jsonl",
    "final-holdout-v8-manifest.json",
    "v9-regression-control.jsonl",
    "v9-regression-main.jsonl",
    "v9-regression-manifest.json",
]
for relative in code_paths:
    copy_if_present(v10 / relative, Path("v10_cross_checks/code_and_inputs") / relative)

for relative in [
    "scoring_v2.py",
    "scoring_v3.py",
    "scoring_v4.py",
    "run_direct_eval.py",
]:
    source = ROOT / "tests/gigachat_eval" / relative
    if relative == "run_direct_eval.py":
        source = ROOT / "tests/gigachat_eval" / relative
    copy_if_present(source, Path("v10_cross_checks/code_and_inputs") / relative)

copy_file(ROOT / "backend/gigachat_config.py", Path("project_configuration/gigachat_config.py"))
copy_file(ROOT / "backend/gigachat_client.py", Path("project_configuration/gigachat_client.py"))

raw_run_prefixes = (
    "v10-full800-explicit-events-20261209T020205Z",
    "v10-original-prompt-explicit-events-20261209T015212Z",
    "v10-failure-driven-prompt-comparison-20261209T011622Z",
    "v10-top_p85-vs07-dev80-20261209T031836Z",
    "v10-top_p85-vs-temperature01-dev80-20261209T032345Z",
    "v10-dev-after-guard-fixes-selected-20261209T043310Z",
    "v10-final-holdout-v6-selected-20261209T043924Z",
    "v10-fix-regression-main-selected-20261209T033311Z",
    "v10-fix-regression-control-selected-20261209T034748Z",
)
for path in sorted((v10 / "results").iterdir()):
    if path.is_file() and path.name.startswith(raw_run_prefixes):
        copy_file(path, Path("v10_cross_checks/raw_sources") / path.name)

result_keys = (
    "legacy-v9-main-rescored",
    "legacy-v9-control-rescored",
    "final-selected-rescored-v9",
    "final-explicit-events-rescored-v9",
    "baseline-main-rescored-v9",
    "baseline-control-rescored-v9",
    "rejected-compact-main-rescored-v9",
    "rejected-compact-control-rescored-v9",
    "dev80-selected-rescored-v9",
    "dev80-intent-first-rescored-v9",
    "top_p85-dev80-rescored-v9",
    "top_p07-dev80-rescored-v9",
    "top_p85-temperature01-current-rescored-v9",
    "temperature01-dev80-rescored-v9",
    "dynamic-rescored-v9",
    "static320-rescored-v9",
    "dev-after-guard-fixes-rescored-v9",
    "fixed-main-regression-v9-rescored-v9",
    "fixed-control-regression-v9-rescored-v9",
    "final-holdout-v3-rescored-v9",
    "final-holdout-v4-v9-rescored-v9",
    "final-holdout-v5-rescored-v9",
    "final-holdout-v6-rescored-v9",
    "v10-http-smoke-20261209T044303Z",
    "REPORT_v10",
    "FAILURE_AUDIT_v10",
    "all-evaluation-rows-v10",
    "token-budget",
    "token-usage",
    "optimization-stop",
    "OPTIMIZATION-STOP",
    "v9-main-rescored-v10-stop",
    "v9-control-rescored-v10-stop",
    "v9-main-same166-rescored-v10-stop",
    "v10-final-postfix-main-partial166",
)
for path in sorted((v10 / "results").iterdir()):
    if path.is_file() and any(key in path.name for key in result_keys):
        copy_file(path, Path("v10_cross_checks/results") / path.name)

for relative in ["run_conversation_eval.py", "finalize_v7_report.py"]:
    copy_if_present(ROOT / "tests/gigachat_eval" / relative, Path("v10_cross_checks/code_and_inputs") / relative)

copy_if_present(ROOT / "tests/test_gigachat_runtime.py", Path("project_configuration/tests/test_gigachat_runtime.py"))
copy_if_present(ROOT / "backend/mvp_knowledge.py", Path("project_configuration/mvp_knowledge.py"))
copy_if_present(
    ROOT / "tests/gigachat_eval/results/v10-final-postfix-main-selected-20261209T101946Z.jsonl",
    Path("v10_cross_checks/raw_sources/v10-final-postfix-main-selected-20261209T101946Z.jsonl"),
)

readme = """# Полный локальный пакет v9 и продолжение v10

Этот каталог собирает исходные материалы GigaChat v9 и продолжение v10. Файлы скопированы; исходники проекта не перемещались. Всё хранится локально, публикации в GitHub не было.

## С чего начать

1. `original_v9/REPORT_v9.md` - первоначальный отчёт v9.
2. `original_v9/results/final-v9-all.json` - исходные сводки и ответы v9.
3. `v10_cross_checks/results/OPTIMIZATION-STOP-REPORT.md` - полный отчёт об остановке.
4. `v10_cross_checks/results/optimization-stop-state.json` - последняя конфигурация, токены и состояние запуска.
5. `v10_cross_checks/results/optimization-stop-metrics.json` и `optimization-stop-examples.json` - пересчёты и 10 пар реальных ответов.
6. `v10_cross_checks/results/FAILURE_AUDIT_v10.md` и `.csv` - провалы и ошибки, замеченные вручную.
7. `v10_cross_checks/raw_sources/` - исходные ответы, в том числе остановленный после 166 из 500 прогон.
8. `v10_cross_checks/code_and_inputs/` и `project_configuration/` - скрипты, контрольные наборы и сохранённая конфигурация проекта.

## Остановка и результаты

Оптимизация остановлена 9 декабря 2026 по запросу пользователя. Последний прогон сохранён после 166/500 сценариев; автоматическая оценка этой неполной выборки - 153/166 (92,17%). Это не итоговый результат. Новый контроль v8 из 60 сценариев заморожен, его API-прогон не запускался.

Лучший завершённый полный прогон v10 прошёл 445/500 (89%) основного набора и 240/300 (80%) связанного контроля. Ранее замороженный контроль v6 прошёл 51/60 (85%), однако ручной аудит выявил пропущенные критические ошибки; этот результат не подтверждает последнюю версию.

Журнал v10 содержит 18 243 завершённых call ID и один запрос, зарезервированный на момент остановки. Итог v9 отдельно фиксирует 1 174 вызова. Верхняя оценка бюджета - 10 709 360 токенов из 100 млн; остаток по этой оценке - 89 290 640. Подробности и ограничения указаны в полном отчёте.

## Состав и целостность

`original_v9/` содержит исходный каталог `tests/gigachat_eval/v9/`. `v10_cross_checks/` хранит связанные прогоны, пересчёты, журнал токенов и аудит. `project_configuration/` содержит локальную копию конфигурации GigaChat, клиента, RAG-знаний и runtime-тестов. `PACKAGE_SHA256SUMS.json` содержит контрольные суммы файлов пакета, кроме самого манифеста.

Для пересборки запустите `python tests/gigachat_eval/v10/package_v9.py` из корня проекта. Это локальное копирование без запросов к GigaChat.
"""
readme_path = TARGET / "README.md"
readme_path.write_text(readme, encoding="utf-8")
COPIED.append({
    "source": "generated by tests/gigachat_eval/v10/package_v9.py",
    "package_path": "README.md",
    "sha256": hashlib.sha256(readme_path.read_bytes()).hexdigest(),
    "bytes": readme_path.stat().st_size,
})

manifest = {
    "created_utc": "2026-12-09",
    "package": "GigaChat v9 source and v10 cross-checks, local copy",
    "source_v9_directory": "tests/gigachat_eval/v9",
    "copied_source_files": len(COPIED) - 1,
    "package_content_files": len(COPIED),
    "files": COPIED,
}
manifest_path = TARGET / "PACKAGE_SHA256SUMS.json"
manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({
    "package": str(TARGET.relative_to(ROOT)).replace("\\", "/"),
    "files": len(COPIED),
    "bytes": sum(item["bytes"] for item in COPIED),
    "manifest": str(manifest_path.relative_to(ROOT)).replace("\\", "/"),
}, ensure_ascii=False))
