# Эталонные обращения — #17

Диана. Ожидания по сборке 7c4a242, не фактический прогон.

Общий вход: event_type=delay, mode=DEMO, регулярный рейс, задержка вылета, причина погода, carrier_proof=true, territory_ok=true, previous_payout_paid=false, risk_included=true, period_ok=true, исключений нет. Подтверждения условные.

| ID | Карточка | Запрос / изменение входа | Статус | Сумма | Основание |
|---|---|---|---|---|---|
| T01 | ALFA-SR | 239 минут | DENY | 0 ₽ | 4.1.5.10, строго больше 240 |
| T02 | ALFA-SR | 240 минут | DENY | 0 ₽ | 4.1.5.10 |
| T03 | ALFA-SR | Мой рейс задержали; delay_minutes=null, carrier_proof=false | NEED_INFO | — | 4.1.5.10; 10.17.4.5 |
| T04 | ALFA-SR | 241 минута | APPROVE_CONDITIONAL | 1250 ₽ | Учебная трактовка первого оплачиваемого часа |
| T05 | ALFA-SR | 360 минут | APPROVE_CONDITIONAL | 3750 ₽ | Учебная формула |
| T06 | ALFA-SR | 900 минут | APPROVE_CONDITIONAL | 15000 ₽ | Учебный предел |
| E01 | EVRO-SR | 239 минут | DENY | 0 € | Порог от 240 включительно |
| E02 | EVRO-SR | 240 минут | APPROVE_CONDITIONAL | 50 € | Фиксированная сумма, лимит не использован |
| E03 | EVRO-SR | delay_minutes=null | NEED_INFO | — | Требуется длительность |
| E04 | EVRO-SR | 240 минут, carrier_proof=false | NEED_INFO | — | Требуется подтверждение |
| E05 | EVRO-SR | 240 минут, territory_ok=null | NEED_INFO | — | Требуется территория |
| E06 | EVRO-SR | 240 минут, previous_payout_paid=null | NEED_INFO | — | Требуется информация о лимите |
| E07 | EVRO-SR | 240 минут, previous_payout_paid=true | DENY | 0 € | Лимит исчерпан |

Эталон T01/T02: задержка не превышает четыре часа, поэтому по карточке Альфы компенсация не предусмотрена. T03: уточните длительность задержки вылета; сумму пока определить нельзя. Код сначала возвращает missing_fields=[delay_minutes], подтверждение проверяется следующим шагом. E02: по учебной карточке при выполнении условий предварительная сумма 50 €, не решение страховщика. GigaChat не должен менять сумму и валюту.

Пункты Альфы перенесены из ранее подготовленной таблицы по карточке Ксюши; требуется сверка с итоговой редакцией. Точные пункты Евроинса здесь не подтверждены: сверить с #23 перед приёмкой. Ноль при отказе — ожидаемое отображение. Старые basic/extended не смешивать с новыми карточками.

Источники: [карточки MVP](https://github.com/Ctrl-aii/one-click-insurance/blob/7c4a242a099899ffe1c36d2cf61dce0a036125a7/docs/policy-products.md), [повторная проверка](https://github.com/Ctrl-aii/one-click-insurance/blob/7c4a242a099899ffe1c36d2cf61dce0a036125a7/docs/retetest-products.md), [код правил](https://github.com/Ctrl-aii/one-click-insurance/blob/7c4a242a099899ffe1c36d2cf61dce0a036125a7/backend/product_rules.py), [карточки Ксюши](https://github.com/Ctrl-aii/one-click-insurance/issues/12#issuecomment-7676833903).

Передать Тимуру и Артёму. Записать коммит, вход, фактический статус, сумму, валюту, объяснение, источник и итог проверки. Дополнение к ранее переданным 14 эталонам, не замена общего набора #8. Закрывать #17 после приёмки.
