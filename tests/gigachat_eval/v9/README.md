# GigaChat v9

Папка содержит полный локальный пакет v9: отчёт, итоговые JSON и CSV, исходные и пересчитанные ответы, контрольный набор, HTTP-проверку, focused-повторы и скрипты v9.

`results/final-v9-all.json` содержит общие сводки и все ответы. CSV-файлы дают построчную таблицу основного и контрольного наборов. JSONL-файлы сохраняют исходные ответы, использованные для отчёта, и повторы после исправления проверки обещаний выплаты. `independent_control_v9.jsonl` содержит 300 контрольных формулировок.

Общий HTTP-исполнитель и оценщик остаются в родительской папке `tests/gigachat_eval/`. Генератор контроля берёт контроль v8 и блок-лист из той папки. Для повторного создания v9-контроля:

```powershell
.venv_eval\Scripts\python.exe tests\gigachat_eval\v9\build_independent_control_v9.py
```

Для пересборки отчёта из сохранённых результатов:

```powershell
.venv_eval\Scripts\python.exe tests\gigachat_eval\v9\export_v9_report.py --main tests\gigachat_eval\v9\results\final-v9-main-rescored.jsonl --control tests\gigachat_eval\v9\results\final-v9-control-rescored.jsonl
```

Контроль v9 является парафразом ранее использованных сценариев, а не полностью независимым набором новых намерений. Финальный контрольный прогон не повторялся после последней эвристической правки. Подробные результаты и ограничения приведены в `REPORT_v9.md`.
