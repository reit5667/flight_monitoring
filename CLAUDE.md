# Flight Monitor — инструкции для Claude

## Что это за проект

Flight Price Intelligence Platform — система мониторинга цен на авиабилеты.
Полный PRD: `PRD_flight_price_final.md`. Читай его только когда нужна конкретная деталь.

## Как начинать каждую сессию

1. Прочитай `PROJECT_STATUS.md` — там активная задача и история
2. Прочитай нужные задачи из `tasks.json` (только те, что предстоит делать)
3. Выбери ONE задачу: `status=pending`, наивысший приоритет, все dependencies — `done`
4. Обнови `PROJECT_STATUS.md` — укажи задачу в "Активная задача"
5. Объясни пользователю что берёшь в работу и почему именно эту задачу

## Как заканчивать каждую сессию

1. Обнови `status` в `tasks.json` (только `done` если прошли все test_steps)
2. Обнови `PROJECT_STATUS.md` — активная задача, статистика, запись в истории
3. Обнови `CLAUDE.md` если что-то изменилось в архитектуре или подходе
4. Обнови memory-файл проекта (`~/.claude/projects/.../memory/project_flight_monitor.md`)
5. Обнови `docs/notes.md` — по каждой выполненной задаче: нетривиальные решения, проблемы и почему выбрали именно этот подход

## Стек

| Компонент | Решение |
|---|---|
| Язык | Python 3.12+ |
| Browser automation | Playwright (XHR-перехват, не HTML-парсинг) |
| HTTP-клиент | httpx |
| JSON | orjson |
| Валидация | Pydantic v2 |
| БД | PostgreSQL 16 |
| Оркестрация | Prefect 2 (docker) / Prefect 3.7 (venv локально) |
| Контейнеризация | Docker Compose |
| Мониторинг | Prometheus + Grafana |
| Уведомления | python-telegram-bot |

## Архитектура (кратко)

```
Prefect Scheduler
    → Search Planner (читает маршруты из БД)
        → Connectors (Aviasales / Trip / Agoda)
            → Raw Storage (JSON файлы)
                → Parsers (JSON → Flight objects)
                    → CDC Engine (сравнивает с предыдущим snapshot)
                        → PostgreSQL (flights_current, flights_history, cdc_events)
                            → Grafana (аналитика)
                            → Telegram Bot (уведомления)
```

Подробное объяснение на русском: `docs/HOW_IT_WORKS.md`

## Ключевые файлы

| Файл | Назначение |
|---|---|
| `tasks.json` | 30 задач с acceptance criteria и test_steps |
| `PROJECT_STATUS.md` | Текущий трек, история сессий |
| `migrations/` | SQL миграции (применяются через docker compose) |
| `models/` | Pydantic модели (Flight, Route, CdcEvent и др.) |
| `db.py` | Единый `get_conn()` для всего проекта |
| `connectors/` | Один файл на источник, все наследуют BaseConnector (сейчас: aviasales, trip) |
| `parser/` | Один файл на источник, raw JSON → list[Flight] (сейчас: aviasales, trip) |
| `cdc/engine.py` | Чистая функция: compare_snapshots → list[CdcEvent] |
| `warehouse/` | Запись в БД (current, history, events) |
| `planner/search_planner.py` | Оркестрация коннекторов для маршрута → dict[source, list[Flight]] |
| `scheduler/pipeline.py` | Полный цикл для маршрута: Search → CDC → Warehouse → PipelineResult |
| `scheduler/flow.py` | Prefect @flow + @task; деплой через scheduler/deploy.py |

## Важные решения

- **Connectors не парсят HTML** — только перехватывают XHR запросы через Playwright
- **Aviasales — исключение**: использует AWS WAF + WebSocket/Centrifuge, Playwright блокируется. Вместо скрапинга — **Travelpayouts API** (httpx). Токен: `TRAVELPAYOUTS_TOKEN` в `.env`. Подробнее: `docs/notes.md` секция TASK-012/013.
- **Travelpayouts API: формат даты** — `departure_at` передаётся как `%Y-%m` (месяц), не `%Y-%m-%d`. Конкретная дата возвращает пустой ответ если нет кэша; месяц возвращает топ дешёвых вариантов за весь месяц.
- **`flights_history.provider`** — колонка называется `provider` (не `source`). `source` используется в маппингах и raw storage, но не в таблицах рейсов.
- **Trip.com XHR-паттерн**: `/flights/api/` → `data.flightItineraryList`
- **Agoda удалён** — WAF блокировал headless Playwright (302→404), функционально дублировал Trip.com. Оставлены Aviasales + Trip.com.
- **Trip.com WAF (known limitation)** — headless=True получает 432, данных нет. Коннектор сообщает о сбое (`None`), прошлые цены сохраняются. Решение: playwright-stealth или proxy (не реализовано).
- **`db.py`** — единый `get_conn()` для всего проекта. Импортировать как `from db import get_conn`. Раньше было 5 копий по модулям.
- **Notifications подключены в pipeline.py** — `check_notification_rules` вызывается внутри `if events:` блока, ДО `apply_cdc_to_current`. Соединение открывается отдельно через `_get_conn()`.
- **CDC — pure function** — engine.py не обращается к БД, только сравнивает списки
- **Warehouse — три функции**: `apply_cdc_to_current` (flights_current), `append_history` (SCD Type 2), `save_cdc_events` (batch insert)
- **Сбой источника ≠ пустой результат** — `fetch()` возвращает `None` при сбое и `[]`, когда рейсов нет. `None` не доходит до CDC, иначе все рейсы получили бы DELETE. Сбой одного месяца = сбой всего запроса
- **Единая валюта — RUB** — `routes.currency`, подписки, бот и мини-приложение. Чтения `flights_history` фильтруют по `currency`: в старой истории есть USD
- **Окно маршрута** — Aviasales опрашивается за каждый месяц от сегодня до `date_to` (`Route.search_months`). Подписка из бота продлевает окно и добавляет маппинг `aviasales`
- **Подписки сравнивают лучшую цену в своём окне дат** до и после запуска, а не отдельные рейсы (`notifications/subscriptions.py`)
- **Raw Storage всегда сохраняется** — можно перепарсить без повторного запроса
- **source_route_mappings** — каждый источник может использовать свои коды аэропортов
- **SCD Type 2 в flights_history** — история никогда не удаляется, только добавляется
- **Prefect worker** — монтирует код проекта через volume + pip install в entrypoint; PostgreSQL как backend сервера (не SQLite)
- **Prefect версии расходятся** — venv локально имеет Prefect 3.7, docker image — Prefect 2. `prefect_test_harness` не работает в v3; тесты flow вызываются через `.fn()`. `get_run_logger()` требует Prefect контекст — в flow.py используется стандартный `logging.getLogger`
- **Search Planner** — коннекторы запускаются последовательно (не параллельно): Playwright создаёт тяжёлые браузерные процессы, параллельный запуск перегружает систему
- **Pipeline устойчив к ошибкам** — ошибка в одном источнике не прерывает другие; фиксируется в `PipelineResult.errors`
- **Notifications — умный уведомлятор**: два правила — HISTORICAL_MIN (приоритет) и SIGNIFICANT_DROP (≥15% ниже rolling avg 30 дней). `check_notification_rules` вызывается **до** warehouse write — иначе новый минимум попадёт в history и не обнаружит сам себя
- **Telegram: ParseMode.HTML** — не MarkdownV2; MarkdownV2 требует экранирования `$`, `-`, `(`, `)` что ломает сообщения с ценами
- **Dedup in-memory** — `notifications/dedup.py` хранит TTL-кэш в dict; `DEDUP_WINDOW_HOURS` читается в runtime (не на уровне модуля), иначе monkeypatch в тестах не работает
