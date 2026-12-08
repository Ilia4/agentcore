# AgentCore. Ход работ

Последнее обновление — 8 декабря 2026 года. Результаты M00 приняты. Версия для GitHub содержит проверенные возможности и проектные решения.

| ID | Статус | Проверка и результат | Документ |
|---|---|---|---|
| M00.01 | done | Подтверждены версии установленных Hermes и OpenClaw по метаданным и локальному CLI. | [Инвентаризация](discovery.md#m0001-инвентаризация) |
| M00.02 | done | Прочитаны установленные skills обоих типов, два локальных helper-скрипта XLSX выполнены. Подключение клиента в сессии остаётся проверкой пилота. | [Формат skill](discovery.md#m0002-формат-skill-и-вызов-нашего-api) |
| M00.03 | done | Сопоставлены явный вызов, обёртка и официальные hooks по установкам. Границы видимости описаны. | [Сбор кода](discovery.md#m0003-путь-скрипта-и-границы-сборки) |
| M00.04 | done | Подтверждена фактическая структура usage, зафиксированы источники и ограничения корреляции. End-to-end сверка с провайдером отнесена к пилоту. | [Телеметрия](discovery.md#m0004-телеметрия-и-корреляция) |
| M00.05 | done | 24 синтетические спецификации с примерами и эталонными результатами. Реализация корпуса относится к будущим этапам. | [Корпус](m00-synthetic-corpus.md) |
| M00.06 | done | Ресурсы измерены. Граница и бюджет спроектированы, исполнение недоверенного кода блокируется до проверки отдельного вычислителя. | [Изоляция](discovery.md#m0006-изоляция) · [Пилот](m00-pilot.md) |
| M00.07 | done | Архитектурное решение подготовлено, активацию пилота и политику хранения подтвердят владельцы. | [ADR 0001](adr/0001-agentcore-connector.md) |

## M01. Основа проекта

| ID | Статус | Проверка и результат |
|---|---|---|
| M01.01 | done | Структура, Python editable-пакет, Ruff и Biome, lock-файлы. `uv sync --locked`, pytest 1 passed, Ruff check/format, `npm ci` и Biome прошли. |
| M01.02 | done | FastAPI, health, `/api/v1`, окружение, общий формат ошибки и JSON-журнал. Pytest 5 passed, Ruff check/format прошли. Readiness без БД отдаёт 503. |
| M01.03 | done | PostgreSQL, модели SQLAlchemy, Alembic `0001`. На выделенном PostgreSQL 18.4 прошли `alembic upgrade head`, `alembic check` и pytest 6 passed, включая downgrade/upgrade и readiness на пустой схеме. Docker daemon недоступен. |
| M01.04 | done | Внутренние учётные записи, Argon2id, сессии, роли, CSRF, интерактивный bootstrap. Alembic `0002`, pytest 8 passed на PostgreSQL, Ruff прошёл. В production для сессии требуется HTTPS. |
| M01.05 | done | Миграция `0003`, PostgreSQL-очередь, атомарный захват и восстановление lease, повторы, отмена и таймаут. Pytest 10 passed, `alembic check` и worker `--once` прошли. Worker выполняет встроенный `system.noop`. |
| M01.06 | done | Миграция `0004`, потоковая загрузка с лимитом, атомарная публикация, SHA-256, ACL владельца и очистка по TTL. Pytest 11 passed, `alembic check` и Ruff прошли. При неоднозначном сбое commit возможно появление файла без записи. |
| M01.07 | done | React/TypeScript/Vite, вход, выход, темы и состояние реального API. Biome, сборка и 3 UI-теста прошли. Chrome подтвердил вход, readiness PostgreSQL, мобильный экран и выход с CSRF. |
| M01.08 | done | Compose, отдельная миграция, healthchecks, локальные volumes и лимиты. `docker compose config --quiet` прошёл, локальный Docker daemon недоступен. На отдельном PostgreSQL прошли 11 тестов, Alembic и worker healthcheck. Ruff, mypy, Biome, TypeScript, сборка и 3 UI-теста прошли. |

Рабочий запуск через локальные FastAPI, PostgreSQL и Vite подтверждён в M01.07. Контейнерный сценарий проверяет отдельный job в [AgentCore CI](https://github.com/Ilia4/agentcore/actions/workflows/ci.yml). После первого запуска CI динамический адрес PostgreSQL перенесён в окружение шага миграций и тестов, которому доступен контекст `job.services`.

Следующий ID — `M02.01`.
