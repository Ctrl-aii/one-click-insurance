# Независимая контрольная проверка #9 · 19.12.2026

> Исторический материал. Актуальные результаты 19.12, в том числе 589/589 автотестов, 40/40 расчётов и ограничения чата: [финальный QA](qa/2026-12-19/README.md). Сценарий и структура защиты: [финальные материалы](defense/README.md).


## Калькулятор (повтор)

Из `main` получены неизменённые `tests/check_policy_40.py`, `tests/policy_40_cases.json`, `backend/product_rules.py`, `backend/mvp_knowledge.py`, `backend/mvp_rules.py`, `docs/mvp-terms.md`. Скопированы в изолированный каталог, без ключей, базы и запросов поставщикам; выполнено `python -B tests/check_policy_40.py`. Выход 0, **40/40 PASS, 0 FAIL**. Сравнивались статус, сумма, валюта, лимит, валюта лимита, недостающие поля. SHA-256 product_rules.py: `dd698cab0a88d11b7976d74110341bd9374ca9b693e57864e6b19cdf2d0c4d8d`. Blob исходника `565882c8c7341f37037386efa986fb01d3a22ecc`. Это отдельный прямой тест, не повтор HTTP или GigaChat.

| ID | Статус | Сумма | Недостающие поля | Итог |
|---|---|---|---|---|
| ALFA-SR-01 | DENY | 0 RUB | — | PASS |
| ALFA-SR-02 | DENY | 0 RUB | — | PASS |
| ALFA-SR-03 | APPROVE_CONDITIONAL | 1250 RUB | — | PASS |
| ALFA-SR-04 | APPROVE_CONDITIONAL | 3750 RUB | — | PASS |
| ALFA-SR-05 | APPROVE_CONDITIONAL | 15000 RUB | — | PASS |
| ALFA-SR-06 | NEED_INFO | — | delay_minutes | PASS |
| ALFA-SR-07 | NEED_INFO | — | carrier_proof | PASS |
| ALFA-SR-08 | DENY | 0 RUB | — | PASS |
| ALFA-SR-09 | DENY | 0 RUB | — | PASS |
| T03 | NEED_INFO | — | delay_minutes | PASS |
| A10 | APPROVE_CONDITIONAL | 1250 RUB | — | PASS |
| A11 | APPROVE_CONDITIONAL | 2500 RUB | — | PASS |
| A12 | APPROVE_CONDITIONAL | 13750 RUB | — | PASS |
| A13 | APPROVE_CONDITIONAL | 15000 RUB | — | PASS |
| A14 | DENY | 0 RUB | — | PASS |
| A15 | DENY | 0 RUB | — | PASS |
| A16 | DENY | 0 RUB | — | PASS |
| A17 | MANUAL_REVIEW | — | — | PASS |
| A18 | MANUAL_REVIEW | — | — | PASS |
| A19 | DENY | 0 RUB | — | PASS |
| EVRO-SR-01 | DENY | 0 EUR | — | PASS |
| EVRO-SR-02 | APPROVE_CONDITIONAL | 50 EUR | — | PASS |
| EVRO-SR-03 | APPROVE_CONDITIONAL | 50 EUR | — | PASS |
| EVRO-SR-04 | APPROVE_CONDITIONAL | 50 EUR | — | PASS |
| EVRO-SR-05 | APPROVE_CONDITIONAL | 50 EUR | — | PASS |
| EVRO-SR-06 | NEED_INFO | — | delay_minutes | PASS |
| EVRO-SR-07 | NEED_INFO | — | carrier_proof | PASS |
| EVRO-SR-08 | DENY | 0 EUR | — | PASS |
| EVRO-SR-09 | DENY | 0 EUR | — | PASS |
| EVRO-SR-10 | DENY | 0 EUR | — | PASS |
| EVRO-SR-11 | NEED_INFO | — | previous_payout_paid | PASS |
| EVRO-SR-12 | NEED_INFO | — | territory_ok | PASS |
| E04 | NEED_INFO | — | carrier_proof | PASS |
| E05 | NEED_INFO | — | territory_ok | PASS |
| E06 | NEED_INFO | — | previous_payout_paid | PASS |
| E07 | DENY | 0 EUR | — | PASS |
| E13 | DENY | 0 EUR | — | PASS |
| E14 | DENY | 0 EUR | — | PASS |
| E15 | DENY | 0 EUR | — | PASS |
| E16 | MANUAL_REVIEW | — | — | PASS |

## Контроль публичного демостенда

[Сайт](https://insurance-360-demo-volqi.msk1.amvera.tech/mvp/) открылся. Синтетические вопросы без авторизации, выбранного рейса и персональных данных:

| Проверка | Видимый результат | Итог |
|---|---|---|
| Альфа, ровно 4 часа, без согласия на внешний ИИ | 0 ₽, порог строго больше 240 минут, лимит 15 000 ₽ указан как демо; «Ответ по данным проекта» | PASS локального ответа |
| Сравнение Альфы и Евроинса при 240 мин с разрешённым GigaChat; просили объяснение и источник | Карточки, цены 133,30 ₽ и 428,66 ₽, пороги >240 / ≥240, фиксированные 50 € для Евроинса, условия территории. Метка «Резервный ответ по проверенным правилам», ссылка на источник не показана | Частично: правила согласованы, источник и живой ответ не подтверждены |

Согласие на внешний ИИ после проверки выключено. SHA публичного деплоя не установлен. Это два дополнительных санитарных теста, не часть полного набора из 40.

## Решение по #9

[Отчёт Артёма](https://docs.google.com/document/d/1x5CZdW-vLnIV67iH9hb-3uK9XrXY4c0uqBu5oF4zeNE/edit): 20 PASS, 9 PARTIAL, 11 FAIL на 40 новых страховых кейсах. Цель ≥36/40 не достигнута; строго оценены суммы, условия, статусы и объяснения. Типовые проблемы — отсутствующий статус/подтверждение, неверная сумма и подмена лимита выплатой. Отдельный калькулятор 40/40 повторно подтверждён; отчёт PR #69 подтверждает 583 автотеста, 40 HTTP-расчётов, 6 принятых живых ответов на отдельном QA-стенде, но это не повтор 40 чатов. **#9 остаётся открытой до нового прогона 40 ответов с фиксацией SHA и режима (GigaChat/local/fallback) по каждому случаю.**
