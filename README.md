# Страховка 360 — Ctrl+aii

![Страховка 360 — Ctrl+aii](docs/cover.webp.jpg)

**Учебный страховой ИИ-помощник для путешествий · Хакатон УрФУ 2026 · кейс Сбера №3**

Пассажир выбирает прямой рейс, видит погодную рекомендацию, сравнивает учебные карточки, сохраняет поездку и получает предварительный расчёт компенсации. FastAPI выполняет правила расчёта; GigaChat помогает объяснять условия. Реальные покупки, полисы, заявления страховщику и выплаты не осуществляются.

[**Открыть MVP / макет**](https://insurance-360-demo-volqi.msk1.amvera.tech/mvp/) · [Финальная защита](docs/defense/README.md) · [Проверки 19.12](docs/qa/2026-12-19/README.md) · [Бэклог](BACKLOG.md)

## Последние результаты · 19.12.2026

| Проверка | Факт |
|---|---|
| Автоматический набор | **589/589** успешно после исправления даты тестовой фикстуры |
| Прямой калькулятор | **40/40** эталонов |
| Локальный HTTP API расчёта | **40/40** эталонов |
| Локальный Uvicorn | HTTP 200 /mvp/, pip check OK |
| Публичный чат | 11 уникальных кейсов: 6 PASS, 2 PARTIAL, 3 FAIL; дополнительный повтор 3 ошибок: 1 PASS, 2 FAIL |
| Бэклог | 29/32 закрыты (90,6%), #28 принята; [актуальные Issues](https://github.com/Ctrl-aii/one-click-insurance/issues) |

QA-коммит: [3386b33](https://github.com/Ctrl-aii/one-click-insurance/commit/3386b339edc668efeb51f51122469db3ff258bac). Кодовая основа: [4dad6bb](https://github.com/Ctrl-aii/one-click-insurance/commit/4dad6bb91bcdcb67455ecca42ea63aa980cf92dd), PR #70 и #71. Автотесты не являются испытанием живой модели; цель #9 по 40 диалогам пока не достигнута. SHA публичного деплоя не подтверждён. [Полный протокол, команды, результаты по кейсам и ограничения](docs/qa/2026-12-19/README.md).

## Демо
SU 1346 Москва (SVO) — Апатиты (KVK), 21.12.2026, 11:50–14:20. Снимок 19.12: HIGH, видимость на прилёте 340 м. Погода меняется, это не вероятность задержки. Учебная задержка отдельно: 6 часов, АльфаТревел — 3 750 ₽ при выполненных условиях. [Сценарий и резервное видео](docs/defense/FINAL-DEMO.md). [Исходный макет интерфейса](mvp/index.html).

## Быстрый запуск (Windows / PowerShell)

```powershell
git clone --branch main https://github.com/Ctrl-aii/one-click-insurance.git
cd one-click-insurance
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env.local)) { Copy-Item .env.local.example .env.local }
notepad.exe .env.local
[void](Read-Host 'Сохраните .env.local в Блокноте и нажмите Enter, чтобы запустить сайт')
.\.venv\Scripts\python.exe -m uvicorn backend.server:app --host 127.0.0.1 --port 8767
```

После установки зависимостей откроется `.env.local` в Блокноте. Впишите `GIGACHAT_CREDENTIALS` и `YANDEX_RASP_API_KEY`, сохраните файл и нажмите Enter в PowerShell. Если `.env.local` уже есть, команда откроет его и не затрёт значения. Для просмотра интерфейса поля можно оставить пустыми. Откройте http://127.0.0.1:8767/mvp/. Не публикуйте ключи и пользовательскую базу.

Без `PRODUCT_DATABASE_PATH` обычная БД на Windows находится в `%LOCALAPPDATA%\SpasiboTravel\product.sqlite3`; в Docker укажите постоянный том для `/app/data` ([инструкция](docs/deployment.md)). Не публикуйте базы, cookies и ключи. Для нового учебного стенда не импортируйте рабочую базу.

Калькулятор, каталог и локальное объяснение не требуют GigaChat. Для живых интеграций заполняют собственный `.env.local` по `.env.local.example` или секреты на хостинге: Яндекс.Расписания и GigaChat настраиваются отдельно. Внешний ИИ вызывается только после явного согласия в интерфейсе; индикатор LOCAL/FALLBACK/GIGACHAT относится к конкретному ответу. Потолок запросов к модели (ходы диалога, **не** токены или рубли): `GIGACHAT_MAX_TURNS_PER_MINUTE` = 12 на клиента и `GIGACHAT_MAX_TURNS_PER_HOUR` = 120 на процесс по умолчанию. При нескольких процессах/экземплярах нужен общий лимит на стороне провайдера.

Новый перелёт создаётся только после повторной проверки прямого рейса в расписании. Если клиент отправил только номер, сервер проверяет, что на этом маршруте и дате ему соответствует ровно один прямой рейс. Пустое расписание и временный сбой источника отображаются по-разному; учебные рейсы не подставляются вместо расписания.

PDF формируется из сохранённой покупки, шрифт с кириллицей включён в сборку. Старые demo legacy-записи без установленного владельца сохраняются, но не публикуются и не приписываются текущему посетителю. Аккаунты и поездки v2 это не удаляет. [Что изменилось и что проверено](docs/AUDIT-FIXES-2026-12-17.md).


## Архитектура

```mermaid
flowchart LR
 U[Пассажир] --> F[HTML CSS JS]
 F --> B[FastAPI]
 B --> W[Open-Meteo]
 B --> R[Яндекс.Расписания]
 B --> G[GigaChat]
 B --> C[Rule Engine]
 B --> D[(SQLite)]
 G --> C
```
[Техническая документация](docs/architecture/TECHNICAL.md) · [Контракт MVP](docs/mvp-contract.md) · [Карточки и эталоны](docs/insurance/README.md).

## Команда

| Участник | Направление |
|---|---|
| [Ульяна](https://github.com/ylik-mal) | Тимлид, бэклог, приёмка |
| [Стёпа](https://github.com/volqiii) | Backend, интеграция |
| [Тимур](https://github.com/mrsolo743-dot) | Расчёты и ИИ |
| [Лера](https://github.com/strlklv) | Интерфейс и адаптация |
| [Диана](https://github.com/ildikaa) | Сценарий и аналитика |
| [Ксюша](https://github.com/ksusha134) | Страховые правила и разметка |
| [Артём](https://github.com/Temka0609) | Тестирование |


## Структура репозитория

| Папка | Материалы |
|---|---|
| [backend/](backend/) | API, правила, рекомендации, помощник |
| [mvp/](mvp/) | основной интерфейс и дизайн |
| [frontend/](frontend/) | дополнительный интерфейс |
| [tests/](tests/) | автоматические тесты и эксперименты |
| [docs/defense/](docs/defense/README.md) | финальные сценарий, слайды, приёмка |
| [docs/qa/](docs/qa/INDEX.md) | актуальные QA и исторические отчёты |
| [docs/analytics/](docs/analytics/INDEX.md) | CustDev, аналоги, токеномика |
| [docs/architecture/](docs/architecture/INDEX.md) | архитектура и развёртывание |
| [docs/insurance/](docs/insurance/README.md) | страховые правила, источники и эталоны |
| [docs/management/](docs/management/INDEX.md) | задачи, управление и критерии |

[Полный каталог](docs/README.md) · [Исторический пакет v13](docs/qa/archive/v13/README.md) · [Pull requests](https://github.com/Ctrl-aii/one-click-insurance/pulls).
