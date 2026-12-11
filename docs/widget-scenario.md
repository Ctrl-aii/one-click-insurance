# Как повторить сценарий: вопрос помощнику и расчёт компенсации

Для задач [#25](https://github.com/Ctrl-aii/one-click-insurance/issues/25) и [#5](https://github.com/Ctrl-aii/one-click-insurance/issues/5). Правила расчёта: [`docs/mvp-terms.md`](mvp-terms.md). Это учебные правила, не условия страховщика.

## Запуск

Команды из раздела «Быстрый старт» в [README](../README.md) (PowerShell, порт 8767). Для вопросов помощнику в `.env.local` нужен `GIGACHAT_CREDENTIALS`. Для поиска рейсов в интерфейсе нужен ещё `YANDEX_RASP_API_KEY`.

Проверить, что сервер видит ключ GigaChat: http://127.0.0.1:8767/api/mvp/assistant/status. В ответе `gigachat_configured` должно быть `true`.

## 1. Вопрос помощнику

1. Откройте http://127.0.0.1:8767/ и нажмите «Поддержка» в шапке.
2. Спросите «Что покрывает базовый тариф?». Пока идёт запрос, в чате написано «Проверяю учебные условия…». Затем появляется ответ.
3. Задайте второй, другой вопрос, например «Как считается выплата за задержку рейса?». Ответ должен совпадать с правилами `DELAY-4H` и `DELAY-RATE`: от 4 часов включительно, 1 000 ₽ за полный час, максимум 10 000 ₽.

### Ошибка и повтор

1. Не закрывая страницу, остановите сервер: в окне PowerShell нажмите Ctrl+C.
2. Отправьте любой вопрос в чат. Должно появиться «Сервер помощника недоступен. Попробуйте позже.» и кнопка «Отправить ещё раз».
3. Запустите сервер той же командой и нажмите кнопку. Вопрос уйдёт повторно, второй копии вопроса в чате не будет, придёт ответ.

## 2. Расчёт компенсации по граничным случаям

Расчёт делает код (`backend/mvp_rules.py`), модель в нём не участвует. Откройте новое окно PowerShell и выполните:

```powershell
$base = 'http://127.0.0.1:8767'
$policy = Invoke-RestMethod -Method Post -Uri "$base/api/mvp/policies" -ContentType 'application/json' -Body (@{booking_id = "check-$(Get-Random)"; flight_id = 'S7-3007'; departure_date = '2026-12-25'; plan_id = 'basic'; consent = $true} | ConvertTo-Json)
function Calc($minutes, $carrier) {
  Invoke-RestMethod -Method Post -Uri "$base/api/mvp/claims/preview" -ContentType 'application/json' -Body (@{policy_id = $policy.policy_id; event_type = 'delay'; delay_minutes = $minutes; carrier_confirmed = $carrier} | ConvertTo-Json) | Select-Object status, amount_rub, explanation
}
Calc 239 $true
Calc 240 $true
Calc 300 $true
Calc 240 $false
```

| Случай | Ввод | Ожидаемый результат |
|---|---|---|
| Ниже порога | 239 мин, перевозчик подтвердил | `BELOW_THRESHOLD`, 0 ₽ |
| Ровно на пороге | 240 мин, перевозчик подтвердил | `ELIGIBLE`, 4 000 ₽ |
| Следующий полный час | 300 мин, перевозчик подтвердил | `ELIGIBLE`, 5 000 ₽ |
| Мало данных | 240 мин, подтверждения нет | `INSUFFICIENT_EVIDENCE`, сумма 0 ₽, «Для расчёта нужно подтверждение перевозчика» |

То же в интерфейсе: оформите учебный полис, на шаге обращения выберите задержку и отметьте или снимите подтверждение перевозчика. Предварительная сумма должна совпасть с таблицей.

## Известное ограничение

Если длительность задержки вообще не передана, расчёт считает её нулевой и отвечает `BELOW_THRESHOLD`, а не «не хватает данных». Различать «задержки не было» и «время не указано» имеет смысл, когда форма начнёт спрашивать время явно. Решение за командой.

## Автоматические проверки

```powershell
python -m unittest tests.test_claim_boundaries
python -m unittest discover -s tests -p "test_*.py"
```

Первая команда проверяет только граничные случаи расчёта и не требует FastAPI и GigaChat.
