# AgentCore

[![AgentCore CI](https://github.com/Ilia4/agentcore/actions/workflows/ci.yml/badge.svg)](https://github.com/Ilia4/agentcore/actions/workflows/ci.yml) · [English guide](README.en.md) · [Архитектура](docs/m14-architecture.md) · [OpenAPI](docs/openapi-m15.json)

AgentCore помогает команде повторно использовать инструменты и навыки AI-агентов. Если один агент уже написал скрипт для обработки таблиц, другой может найти проверенную версию в общем реестре. Перед публикацией ревьюер видит исходный код, результаты тестов и историю изменений.

**Стек** · Python · FastAPI · PostgreSQL · Alembic · React · TypeScript · Docker Compose · GitHub Actions

## Как навык попадает в библиотеку

В пилоте с Hermes оператор выбирает каталог с разрешёнными навыками. Коннектор находит в нём пакет с инструкциями в `SKILL.md` и передаёт его в карантин. Команда проверяет конкретную версию пакета и решает, кому разрешить её использование.

```mermaid
flowchart LR
    H[Hermes] --> C[Connector]
    C --> Q[Карантин]
    Q --> T[Анализ и тесты]
    T --> R{Решение ревьюера}
    R -->|Одобрено| L[Библиотека версий]
    R -->|Доработка| B[Новая версия]
    B --> T
    L --> A[Другой агент]
```

При установке оператор указывает идентификатор версии и контрольную сумму SHA-256. Это позволяет проверить, что агент получил тот пакет, который прошёл ревью. Подробности и ограничения пилота описаны в [руководстве по обмену навыками](docs/m15-exchange.md).

## Что посмотреть в коде

| Задача | Реализация |
| --- | --- |
| Найти инструмент и выбрать версию | [Реестр](backend/agentcore/registry) и [каталог в интерфейсе](frontend/src/agent-catalog.tsx) |
| Проверить права пользователя и согласовать публикацию | [Учётные записи](backend/agentcore/identity) и [согласования](backend/agentcore/approvals) |
| Проследить путь от исходного скрипта до тестов | [Конвейер сборки](backend/agentcore/pipeline) и [проверки](backend/agentcore/testing) |
| Оценить расход токенов при повторном использовании | [Аналитика](backend/agentcore/analytics) и [методика расчёта](docs/m11-analytics.md) |
| Разобраться в границах исполнения кода | [Модель угроз](docs/m05-threat-model.md) и [изоляция](docs/m10-sandbox.md) |

## Локальный запуск

Для запуска понадобятся Git и Docker с Compose. Команды рассчитаны на локальный пилот с тестовыми данными.

```sh
git clone https://github.com/Ilia4/agentcore.git
cd agentcore
cp .env.example .env
```

В PowerShell для копирования используйте `Copy-Item .env.example .env`. В файле `.env` задайте новый пароль из латинских букв и цифр в `AGENTCORE_POSTGRES_PASSWORD`. Подставьте тот же пароль вместо `<password>` в строку подключения.

```dotenv
AGENTCORE_DATABASE_URL=postgresql+psycopg://agentcore:<password>@db:5432/agentcore
```

Запустите сервисы и создайте первую учётную запись администратора.

```sh
docker compose config --quiet
docker compose up --build --wait
docker compose exec api python -m agentcore.identity.bootstrap admin
```

Откройте [веб-интерфейс](http://127.0.0.1:8080) и войдите под созданной учётной записью. Проверить доступность API можно через [health/ready](http://127.0.0.1:8080/health/ready). Команда `docker compose down` остановит сервисы и сохранит базу и артефакты в именованных томах.

## Проверки и документация

GitHub Actions запускает тесты Python с PostgreSQL, проверяет миграции и типы, собирает интерфейс и проверяет запуск через Compose. Для тестов интерфейса используются синтетические ответы API. [Конфигурация CI](.github/workflows/ci.yml) · [Тесты бэкенда](tests)

Для первого знакомства с интерфейсом откройте [краткое руководство](docs/m14-quick-start.md). Для развёртывания доступны [инструкции по миграциям](docs/m14-infrastructure.md), [резервному копированию и TLS](docs/m14-operations.md). В [отчёте о приёмке](docs/m14-acceptance.md) указано, какие сценарии проверены на тестовых данных и какие ещё требуют пилота с сотрудниками.
