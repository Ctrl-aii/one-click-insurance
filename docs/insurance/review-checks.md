# Повторный прогон карточек — 17.12.2026

Проверен архив актуального `main`, скачанный через GitHub по [полной ссылке на коммит](https://github.com/Ctrl-aii/one-click-insurance/tree/6f33869bc9f412b9063399cec7c3b080e694e6c2). SHA прочитан из страницы `main` и комментария скачанного ZIP. Книга в архиве побайтово совпадает с файлом, приложенным к исходному PR #44.

Метод: из листа «Локальные тесты» получены все 21 исходный JSON и эталонные статус / сумма, без правок входов и ожидаемых значений. Валюта сопоставлена со столбцом «Валюта» исходной таблицы. Для каждого JSON реально вызвана функция `backend.product_rules.evaluate_product_claim`; проверены статус, сумма и валюта. Недостающие поля приведены как фактический диагностический вывод. `—` соответствует `null`, а не нулю.

SHA: `6f33869bc9f412b9063399cec7c3b080e694e6c2`

- SHA-256 карточек: `641ccc359a3ed7e8c75dfa47c148ce4857a7cd6fc3169319269a1926de45163b`
- SHA-256 кода расчёта: `21bcb8396d0b7d8c0360cdedff8d5e39091b771cef42dfe46e1e57e62bad8f42`

| ID | Минуты | Условие | Эталон: статус / сумма / валюта | Факт: статус / сумма / валюта | Недостающие поля (факт) | Итог |
|---|---:|---|---|---|---|---|
| ALFA-SR-01 | 239 | остальные входы по эталону | DENY / 0 / RUB | DENY / 0 / RUB | — | PASS |
| ALFA-SR-02 | 240 | остальные входы по эталону | DENY / 0 / RUB | DENY / 0 / RUB | — | PASS |
| ALFA-SR-03 | 241 | остальные входы по эталону | APPROVE_CONDITIONAL / 1250 / RUB | APPROVE_CONDITIONAL / 1250 / RUB | — | PASS |
| ALFA-SR-04 | 360 | остальные входы по эталону | APPROVE_CONDITIONAL / 3750 / RUB | APPROVE_CONDITIONAL / 3750 / RUB | — | PASS |
| ALFA-SR-05 | 900 | остальные входы по эталону | APPROVE_CONDITIONAL / 15000 / RUB | APPROVE_CONDITIONAL / 15000 / RUB | — | PASS |
| ALFA-SR-06 | — | минуты не указаны | NEED_INFO / — / — | NEED_INFO / — / — | delay_minutes | PASS |
| ALFA-SR-07 | 360 | нет подтверждения перевозчика | NEED_INFO / — / — | NEED_INFO / — / — | carrier_proof | PASS |
| ALFA-SR-08 | 360 | территория не подходит | DENY / 0 / RUB | DENY / 0 / RUB | — | PASS |
| ALFA-SR-09 | 360 | есть исключение | DENY / 0 / RUB | DENY / 0 / RUB | — | PASS |
| EVRO-SR-01 | 239 | остальные входы по эталону | DENY / 0 / EUR | DENY / 0 / EUR | — | PASS |
| EVRO-SR-02 | 240 | остальные входы по эталону | APPROVE_CONDITIONAL / 50 / EUR | APPROVE_CONDITIONAL / 50 / EUR | — | PASS |
| EVRO-SR-03 | 241 | остальные входы по эталону | APPROVE_CONDITIONAL / 50 / EUR | APPROVE_CONDITIONAL / 50 / EUR | — | PASS |
| EVRO-SR-04 | 360 | остальные входы по эталону | APPROVE_CONDITIONAL / 50 / EUR | APPROVE_CONDITIONAL / 50 / EUR | — | PASS |
| EVRO-SR-05 | 900 | остальные входы по эталону | APPROVE_CONDITIONAL / 50 / EUR | APPROVE_CONDITIONAL / 50 / EUR | — | PASS |
| EVRO-SR-06 | — | минуты не указаны | NEED_INFO / — / — | NEED_INFO / — / — | delay_minutes | PASS |
| EVRO-SR-07 | 360 | нет подтверждения перевозчика | NEED_INFO / — / — | NEED_INFO / — / — | carrier_proof | PASS |
| EVRO-SR-08 | 360 | территория не подходит | DENY / 0 / EUR | DENY / 0 / EUR | — | PASS |
| EVRO-SR-09 | 360 | есть исключение | DENY / 0 / EUR | DENY / 0 / EUR | — | PASS |
| EVRO-SR-10 | 360 | лимит уже использован | DENY / 0 / EUR | DENY / 0 / EUR | — | PASS |
| EVRO-SR-11 | 360 | предыдущая выплата неизвестна | NEED_INFO / — / — | NEED_INFO / — / — | previous_payout_paid | PASS |
| EVRO-SR-12 | 360 | территория неизвестна | NEED_INFO / — / — | NEED_INFO / — / — | territory_ok | PASS |

Итого: **21/21 PASS**, 0 FAIL.

Дополнительно: `python -m unittest discover -s tests -p test_policy_products.py -v` — 23 теста, 23 OK (в том числе проверка неподдерживаемого события, смены продукта и объяснений расчёта). Команда выполнена в том же скачанном архиве; pytest не использовался. Python 3.12.16.

Для воспроизведения на Git-копии: `python docs/insurance/recheck_policy_cards.py`. При запуске на архиве вместо Git-копии укажите `--repo <путь к распакованному репозиторию> --archive-sha 6f33869bc9f412b9063399cec7c3b080e694e6c2`.

Ограничение: проверены программные результаты учебной модели. Полный набор тестов проекта, живой GigaChat, браузерный сценарий, индивидуальные страховые договоры и реальные выплаты не проверялись. Код расчёта, эталоны и покрытие рисков не изменялись. Независимая приёмка остаётся за ревьюером.
