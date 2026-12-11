# AgentCore. Компоненты, данные и контракты

```text
Браузер ── HTTPS / IP allowlist ── UI ── FastAPI ── PostgreSQL
Hermes ── локальный IPC ── Connector ── Gateway ───┘
Hermes Bridge ── claim / heartbeat / complete ─────┘
                               PostgreSQL ── worker ── хранилище артефактов
                                              └── доверенный Harness
                                                   └── Supervisor (BLOCKED)
```

UI передаёт сессионные и CSRF credentials. Gateway идентифицирует
конкретного агента по его ключу и проверяет владельца, проект и scopes
на каждом запросе. Локальный helper хранит ключ отдельно от модели.
Режим исходящих соединений, TLS и отдельный машинный ingress описаны
в [M14.00](m14-infrastructure.md#машинный-вход-m140003).

Worker получает задания с арендой PostgreSQL. Идемпотентность и
завершение ограничены контекстом владельца и проекта, идентификатором
попытки и сроком аренды. Bridge получает задания с разрешённым
контекстом роли. Поздние результаты после отмены и отзыва не дают
права на выполнение следующего этапа. Закрытые эталоны остаются в
доверенном Harness и Evaluation Lab.

## Схема PostgreSQL

| Область | Основные таблицы | Граница |
|---|---|---|
| Доступ | `users`, `ui_sessions`, `registration_invites`, `registration_notices` | Владелец, роль и отзыв сессии |
| Gateway | `agents`, `agent_keys`, `agent_invitations`, `agent_connections`, `events` | Ключ с разрешёнными scopes и проектом, дедупликация по источнику |
| Collector | `scripts`, `script_runs`, `script_submissions`, `artifacts` | Разрешение, digest, срок хранения и проверка владельца |
| Доказательства и решения | `script_groups`, `skill_candidates`, `candidate_evidence`, `approval_decisions`, `approval_build_requests` | Актуальные версия требований и evidence digest |
| Конвейер | `agent_bridges`, `ai_jobs`, `ai_pipeline_runs`, `ai_review_results`, `ai_tester_requests` | Аренда роли и проверка пакета |
| Registry и исполнение | `skills`, `skill_packages`, `skill_versions`, `tool_executions`, `jobs` | Точная версия, digest, разрешённая активная запись |
| Usage и A/B | `model_calls`, `session_usage_snapshots`, `ai_budget_reservations`, `economic_measurements`, `benchmark_suites`, `evaluation_runs`, `evaluation_results` | Источник, лимиты, раздельные синтетические данные и неизвестные значения |

Источник структуры — [миграции Alembic](../infra/migrations/versions)
и ORM. Ревизия M14 остаётся 0039. Резервная копия артефактов должна
соответствовать поколению записи в PostgreSQL. Штатный retention и
audit receipts описаны в [Collector](m03-collector.md).

## Протоколы и границы

- [Gateway, scopes, события v1 и usage](m02-gateway.md) · [OpenAPI Gateway](openapi-m02.json)
- [Connector, ручная отправка и heartbeat](m06-connector.md) · [OpenAPI Connector](openapi-m06.json)
- [Bridge, аренда, роли и бюджет](m09-agent-bridge.md) · [OpenAPI Bridge](openapi-m09.json)
- [Правила тестирования](m10-testing.md) · [OpenAPI Testing](openapi-m10.json) · [Sandbox](adr/0003-isolated-execution.md)
- [Token Analytics](m11-analytics.md) · [OpenAPI Analytics](openapi-m11.json)
- [Evaluation Lab](m12-evaluation.md) · [OpenAPI Evaluation](openapi-m12.json) · [M14 A/B](m14-ab.md)
- [Dashboard и метрики](m13-dashboard.md) · [OpenAPI Dashboard](openapi-m13.json) · [OpenAPI Access](openapi-d01.json)
- [Модель угроз](m05-threat-model.md) · [Негативные проверки M14](m14-negative.md) · [Операции и ротации](m14-operations.md)

Корпоративный пилот зависит от защищённого машинного входа, проверки
изоляции, одобрения источников и владельца, бюджета и рабочего
восстановления. Административный ключ не заменяет членство в общем
проекте. OpenClaw остаётся вне нативного контура этого выпуска.
