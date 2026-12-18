# Итоговые эталоны задержки рейса — #8

18.12.2026. Сборка main по предоставленному архиву: [`d208a2f632e952904884128b4dee6f6d97a02fc7`](https://github.com/Ctrl-aii/one-click-insurance/tree/d208a2f632e952904884128b4dee6f6d97a02fc7). SHA взят из комментария ZIP, не из локальной Git-истории.

## Состав и источники

- 21 исходный пример из [итоговых карточек #23](policy-cards.xlsx), лист «Локальные тесты».
- Все 13 сценариев из [эталонов Дианы #17](../passenger-qa-reference.md): 8 совпадают с карточками, их исходные ID сохранены как aliases; 5 добавлены отдельными строками.
- 14 новых граничных и отрицательных примеров (MVP), не дублирующих исходные входы. Из них один проверяет отсутствие расчёта отмены, а не покрытие отмены.
- Итого 40 уникальных входов: 20 Альфа и 20 Евроинс. Старый `tests/mvp_40_cases.csv` (basic/extended) не изменён и не используется как эталон новых карточек.

## Условия расчёта

Альфа (ALFA-SR): п. 4.1.5.10, редакция 26.11.2026. Строго больше 240 минут; формула MVP 1250 × min(12, floor(минуты/60) − 3), предел модели 15 000 RUB. Отсчёт первого оплачиваемого часа и итоговый максимум — трактовка MVP, а не подтверждённая сумма действующего индивидуального договора. Обоснования дополнительных проверок указаны в [карточках](README.md).

Евроинс (EVRO-SR): правила №5, редакция 25.08.2025, п. 37.1.1(а), 37.2–37.4, 39.4. Правила устанавливают порог более трёх полных часов, договорные условия суммы и лимита, выплату в рублях. Порог ≥240 минут, фиксированные 50 EUR, общий предел 50 EUR и отсутствие пересчёта — допущения MVP. В частности, отказ на 181–239 мин в модели не является подтверждённым отказом страховщика. Источники и ограничения их доступности — [README карточек](README.md).

Входы синтетические: подтверждения перевозчика, территории, периода и прочих условий задаются флагами, не являются подлинными документами. Погодная причина в базовом примере не означает, что покрытие конкретного договора Евроинса установлено.

## Результат локального прогона

40/40 PASS, 0 FAIL. Сравнены статус, сумма, валюта, лимит, валюта лимита и недостающие поля. 16 DENY, 11 APPROVE_CONDITIONAL, 10 NEED_INFO, 3 MANUAL_REVIEW. Пустая сумма — null, не ноль.

SHA-256 проверенного backend/product_rules.py: `33ede72c0aa891696fce87f25c09919b03575b9263a4d4d3e70faf480c9233b7`.
SHA-256 карточек: `641ccc359a3ed7e8c75dfa47c148ce4857a7cd6fc3169319269a1926de45163b`.

Машиночитаемые полные входы и ожидаемые результаты: [policy_40_cases.json](../../tests/policy_40_cases.json).
Запуск из корня: `python tests/check_policy_40.py` (стандартная библиотека Python). Скрипт не изменяет ожидаемые результаты.

Общий вход для таблицы: event_type=delay, mode=DEMO, регулярный рейс, причина — погода, carrier_proof=true, territory_ok=true, previous_payout_paid=false, risk_included=true, period_ok=true, exclusion_present=false. В каждой строке задаётся длительность и изменения этого входа. Прочерк в списке недостающих полей означает отсутствие таких полей в результате. Эталон и факт в порядке статус / сумма / недостающие поля; лимит для всех строк соответствующей карточки указан выше и отдельно проверен.

| ID (совпадающий ID Дианы) | Продукт | Вход | Эталон | Факт | Основание | Итог |
|---|---|---|---|---|---|---|
| ALFA-SR-01 / T01 | ALFA-SR | 239 мин | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| ALFA-SR-02 / T02 | ALFA-SR | 240 мин | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| ALFA-SR-03 / T04 | ALFA-SR | 241 мин | APPROVE_CONDITIONAL / 1250 RUB / — | APPROVE_CONDITIONAL / 1250 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| ALFA-SR-04 / T05 | ALFA-SR | 360 мин | APPROVE_CONDITIONAL / 3750 RUB / — | APPROVE_CONDITIONAL / 3750 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| ALFA-SR-05 / T06 | ALFA-SR | 900 мин | APPROVE_CONDITIONAL / 15000 RUB / — | APPROVE_CONDITIONAL / 15000 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| ALFA-SR-06 | ALFA-SR | Минуты не указаны | NEED_INFO / — / delay_minutes | NEED_INFO / — / delay_minutes | Альфа 4.1.5.10, 10.17.4.5; сведения для расчёта. | PASS |
| ALFA-SR-07 | ALFA-SR | 360 мин; carrier_proof=false | NEED_INFO / — / carrier_proof | NEED_INFO / — / carrier_proof | Альфа 4.1.5.10, 10.17.4.5; сведения для расчёта. | PASS |
| ALFA-SR-08 | ALFA-SR | 360 мин; territory_ok=false | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 8.25.2, особые условия п. 1–2 (MVP-флаг). | PASS |
| ALFA-SR-09 | ALFA-SR | 360 мин; exclusion_present=true | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 5.1.1–5.1.9; MVP-флаг. | PASS |
| T03 | ALFA-SR | Минуты не указаны; carrier_proof=false | NEED_INFO / — / delay_minutes | NEED_INFO / — / delay_minutes | Альфа 4.1.5.10, 10.17.4.5; сведения для расчёта. | PASS |
| A10 | ALFA-SR | 299 мин | APPROVE_CONDITIONAL / 1250 RUB / — | APPROVE_CONDITIONAL / 1250 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| A11 | ALFA-SR | 300 мин | APPROVE_CONDITIONAL / 2500 RUB / — | APPROVE_CONDITIONAL / 2500 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| A12 | ALFA-SR | 899 мин | APPROVE_CONDITIONAL / 13750 RUB / — | APPROVE_CONDITIONAL / 13750 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| A13 | ALFA-SR | 901 мин | APPROVE_CONDITIONAL / 15000 RUB / — | APPROVE_CONDITIONAL / 15000 RUB / — | Альфа 4.1.5.10: >240 мин, 1250 ₽/час, до 12 часов; отсчёт с четвёртого и итоговый предел — MVP. | PASS |
| A14 | ALFA-SR | 360 мин; arrival_only=true | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 4.1.5.10: задержка прибытия и опоздание пассажира исключены. | PASS |
| A15 | ALFA-SR | 360 мин; passenger_late=true | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 4.1.5.10: задержка прибытия и опоздание пассажира исключены. | PASS |
| A16 | ALFA-SR | 360 мин; period_ok=false | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 8.23; период договора (MVP-флаг). | PASS |
| A17 | ALFA-SR | 360 мин; cause="technical" | MANUAL_REVIEW / — / — | MANUAL_REVIEW / — / — | Альфа 4.1.5.10; S4 (погода); для иных причин ручная проверка MVP, не отказ страховщика. | PASS |
| A18 | ALFA-SR | 360 мин; flight_type="charter" | MANUAL_REVIEW / — / — | MANUAL_REVIEW / — / — | Альфа 4.1.5.10: регулярный рейс; для иного типа ручная проверка MVP. | PASS |
| A19 | ALFA-SR | 360 мин; risk_included=false | DENY / 0 RUB / — | DENY / 0 RUB / — | Альфа 4.1.5.10; риск должен входить в договор (MVP-флаг). | PASS |
| EVRO-SR-01 / E01 | EVRO-SR | 239 мин | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| EVRO-SR-02 / E02 | EVRO-SR | 240 мин | APPROVE_CONDITIONAL / 50 EUR / — | APPROVE_CONDITIONAL / 50 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| EVRO-SR-03 | EVRO-SR | 241 мин | APPROVE_CONDITIONAL / 50 EUR / — | APPROVE_CONDITIONAL / 50 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| EVRO-SR-04 | EVRO-SR | 360 мин | APPROVE_CONDITIONAL / 50 EUR / — | APPROVE_CONDITIONAL / 50 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| EVRO-SR-05 | EVRO-SR | 900 мин | APPROVE_CONDITIONAL / 50 EUR / — | APPROVE_CONDITIONAL / 50 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| EVRO-SR-06 / E03 | EVRO-SR | Минуты не указаны | NEED_INFO / — / delay_minutes | NEED_INFO / — / delay_minutes | Евроинс 37.1.1(а), 39.3.1; сведения для расчёта. | PASS |
| EVRO-SR-07 | EVRO-SR | 360 мин; carrier_proof=false | NEED_INFO / — / carrier_proof | NEED_INFO / — / carrier_proof | Евроинс 37.1.1(а), 39.3.1; сведения для расчёта. | PASS |
| EVRO-SR-08 | EVRO-SR | 360 мин; territory_ok=false | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 2.54; КИД III; территория договора (MVP-флаг). | PASS |
| EVRO-SR-09 | EVRO-SR | 360 мин; exclusion_present=true | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 38.1–38.3 и гл. 10; MVP-флаг. | PASS |
| EVRO-SR-10 | EVRO-SR | 360 мин; previous_payout_paid=true | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 37.3–37.4: лимит договора; MVP: общий лимит 50 €, сведений о выплате нет или лимит исчерпан. | PASS |
| EVRO-SR-11 | EVRO-SR | 360 мин; previous_payout_paid=null | NEED_INFO / — / previous_payout_paid | NEED_INFO / — / previous_payout_paid | Евроинс 37.3–37.4: лимит договора; MVP: общий лимит 50 €, сведений о выплате нет или лимит исчерпан. | PASS |
| EVRO-SR-12 | EVRO-SR | 360 мин; territory_ok=null | NEED_INFO / — / territory_ok | NEED_INFO / — / territory_ok | Евроинс 2.54; КИД III; территория договора (MVP-флаг). | PASS |
| E04 | EVRO-SR | 240 мин; carrier_proof=false | NEED_INFO / — / carrier_proof | NEED_INFO / — / carrier_proof | Евроинс 37.1.1(а), 39.3.1; сведения для расчёта. | PASS |
| E05 | EVRO-SR | 240 мин; territory_ok=null | NEED_INFO / — / territory_ok | NEED_INFO / — / territory_ok | Евроинс 2.54; КИД III; территория договора (MVP-флаг). | PASS |
| E06 | EVRO-SR | 240 мин; previous_payout_paid=null | NEED_INFO / — / previous_payout_paid | NEED_INFO / — / previous_payout_paid | Евроинс 37.3–37.4: лимит договора; MVP: общий лимит 50 €, сведений о выплате нет или лимит исчерпан. | PASS |
| E07 | EVRO-SR | 240 мин; previous_payout_paid=true | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 37.3–37.4: лимит договора; MVP: общий лимит 50 €, сведений о выплате нет или лимит исчерпан. | PASS |
| E13 | EVRO-SR | 180 мин | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| E14 | EVRO-SR | 181 мин | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 37.1.1(а), 37.2–37.4, 39.4: >3 полных часов, договорные сумма/лимит, выплата в RUB; ≥240 мин, 50 EUR и предел 50 EUR — MVP. | PASS |
| E15 | EVRO-SR | 360 мин; passenger_late=true | DENY / 0 EUR / — | DENY / 0 EUR / — | Евроинс 38.1.3: отсутствие регистрации или опоздание на посадку. | PASS |
| E16 | EVRO-SR | 360 мин; event_type="cancel" | MANUAL_REVIEW / — / — | MANUAL_REVIEW / — / — | Граница MVP: расчёт отмены не подтверждён карточкой; раздел 37 относится к задержке вылета. | PASS |

## Ограничения и приёмка

Проверен калькулятор на предоставленной сборке, не живой GigaChat, не браузер и не реальная выплата. Новые эталоны требуют согласования с Дианой; Артём проводит независимый прогон по задаче #9. Источники перенесены из принятых карточек, оригиналы PDF заново не перепроверялись. Закрытие #8 — после согласования и приёмки.
