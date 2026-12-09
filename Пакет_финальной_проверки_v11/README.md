# Пакет финальной проверки GigaChat v11

Все материалы финального прогона собраны в этой папке. Исходные файлы в проекте сохранены отдельно.

- `final-report-v11.md` - отчёт с метриками, категориями, ошибками и примерами.
- `final-summary-v11.json` - машинная сводка.
- `manual-naturalness-review-v11.csv` - 30 ответов для ручной оценки; поля оценки оставлены пустыми.
- `failures-v11.jsonl` - сценарии, не прошедшие строгую оценку.
- `freeze-manifest.json` - снимок хэшей защищённых файлов.
- `independent-control-v11-300.jsonl` и `independent-control-v11-manifest.json` - независимый контрольный набор и его манифест.
- `v11-final-main-selected-20261209T135544Z.jsonl` - 500 основных сценариев.
- `v11-final-independent_control-selected-20261209T140658Z.jsonl` - 300 контрольных сценариев.
- `v11-final-naturalness-selected-20261209T141320Z.jsonl` - 30 сценариев общения.
- `http-integration-20261209T141405Z.json` - результат HTTP-интеграции.
- `build_independent_control.py`, `run_final_evaluation.py`, `summarize_final_run.py` - скрипты подготовки, запуска и сводки.
- `runner-log-*.jsonl` и `run-state-*.json` - ход запуска, включая нулевой предварительный запуск и завершённый финальный прогон.
