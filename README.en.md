# AgentCore

AgentCore is a platform for collecting and reusing verified tools across independently operated agents. See the [specification](docs/spec/01_FULL_SPEC.md), [M00 findings](docs/discovery.md), and [progress](docs/progress.md).

## Repository

| Path | Responsibility |
|---|---|
| `backend/agentcore` | Python modular monolith, organized by domain. |
| `frontend` | Web UI and its independent dependency lock. |
| `connector` | Versioned Hermes Connector, helper and Agent Bridge. |
| `tests` | Backend tests and locally supplied synthetic fixtures. |
| `infra` | Local infrastructure and migration support. |
| `docs` | Specification, decisions, operational guidance and progress. |

## Local launch with Docker Compose

1. Copy `.env.example` to `.env`. Set `AGENTCORE_POSTGRES_PASSWORD` to a new URL-safe local password. Set `AGENTCORE_DATABASE_URL` to `postgresql+psycopg://agentcore:<local-password>@db:5432/agentcore` using the same password. Leave `AGENTCORE_ENVIRONMENT=development` for the HTTP loopback stack.
2. From the repository root, validate the configuration, start the stack, then create the first administrator.

   ```text
   docker compose config --quiet
   docker compose up --build --wait
   docker compose exec api python -m agentcore.identity.bootstrap admin
   ```

3. Open [AgentCore](http://127.0.0.1:8080) and sign in. To verify the API separately, open [liveness](http://127.0.0.1:8080/health/live) and [readiness](http://127.0.0.1:8080/health/ready). Use the configured UI port if you changed it.
4. Stop the local stack with `docker compose down`. The named volumes retain PostgreSQL rows and artifacts.

The migration service runs separately and completes before the API and worker start. If Docker is unavailable, the [native database and API](#database), [worker](#worker) and [Vite](#web-ui) commands provide the same core functionality on a dedicated local PostgreSQL instance.

## Development setup

Use Python 3.12–3.14, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js 22. Run these commands from the repository root.

```text
uv sync --locked
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
cd frontend
npm ci
npm run check
```

`uv.lock` and `frontend/package-lock.json` record exact resolved dependencies. The example environment file has empty credentials. Give each development environment its own database and place private configuration in the ignored `.env` file.

## API

The [M02 gateway guide](docs/m02-gateway.md) describes the versioned event contract
and two synthetic client walkthroughs. The checked-in [OpenAPI schema](docs/openapi-m02.json)
documents the endpoints. Production Hermes and OpenClaw instances are not connected.

The [M03 collector guide](docs/m03-collector.md) covers script intake, the Scripts
catalog, the synthetic import and retention. See the [M03 API snapshot](docs/openapi-m03.json).

The [M04 registry guide](docs/m04-registry.md) covers tool manifests, bilingual
search and the three reviewed synthetic fixtures. See [OpenAPI M04](docs/openapi-m04.json)
for the M04 API snapshot.

```text
uv run uvicorn agentcore.main:create_app --factory --host 127.0.0.1 --no-access-log
```

`GET /health/live` reports process liveness, `GET /health/ready` checks the migrated PostgreSQL database, and `GET /api/v1` identifies the API. The application emits JSON request logs with a generated `X-Request-ID`, route template, status and timing. Keep the Uvicorn access log disabled to avoid logging raw request URLs.

## Database

Set `AGENTCORE_DATABASE_URL` in the environment or local `.env` to a PostgreSQL connection URL. Run migrations separately before starting the API.

```text
uv run --env-file .env alembic upgrade head
uv run --env-file .env alembic check
uv run --env-file .env uvicorn agentcore.main:create_app --factory --host 127.0.0.1 --no-access-log
```

Integration tests require a dedicated PostgreSQL database with a name ending in `_test`. Set `AGENTCORE_TEST_DATABASE_URL` to that database. Tests create and remove independent synthetic schemas. Database-dependent checks are reported as skipped when that variable is absent.

## Internal administrator

After migrations, run the bootstrap command in an interactive terminal. It prompts twice with echo disabled and refuses to create another administrator once one exists.

```text
uv run --env-file .env python -m agentcore.identity.bootstrap admin
```

The UI session API accepts internal accounts. Use HTTPS with `AGENTCORE_ENVIRONMENT=production` for Secure cookies. Sign-in requires the `X-AgentCore-Request: 1` header. Authenticated mutations require the CSRF token from the companion cookie in `X-CSRF-Token`.

## Worker

```text
uv run --env-file .env python -m agentcore.jobs.worker
```

Use `--once` to poll once. The worker claims jobs under PostgreSQL row locks
and records results while it owns the lease. The fixed `system.noop` job can
retry up to its attempt limit. Trusted fixture executions have one attempt
and are disabled by default. See [Compute Engine and Playground](docs/m05-compute.md)
and [OpenAPI M05](docs/openapi-m05.json).

## AgentCore Connector

The optional Hermes skill connects through an operator-owned helper. Open
**Connect Agent** as an administrator to issue an invitation and download the
versioned archive. [Installation, privacy and monitoring](docs/m06-connector.md)
· [Synthetic Hermes pilot](docs/m06-pilot.md) · [OpenAPI M06](docs/openapi-m06.json)

## Agent Bridge and Build Pipeline

The M09 synthetic profile uses a separate Hermes Bridge for Builder and
Reviewer jobs. Enable it only in a local development or test environment.
[Run AgentCore and connect a Bridge](docs/m09-agent-bridge.md#локальный-запуск) ·
[OpenAPI M09](docs/openapi-m09.json)

## Token Analytics

Open **Token Analytics** after signing in. The synthetic contour is opt-in.
[Analytics architecture, data and API](docs/m11-analytics.md) ·
[Acceptance checks and local walkthrough](docs/m11-acceptance.md) ·
[OpenAPI M11](docs/openapi-m11.json)

## Artifacts

Administrators and reviewers send raw bytes to `POST /api/v1/artifacts` with a supported Content-Type and CSRF header. The API generates the UUID, computes SHA-256, applies the size limit and publishes the file atomically within the private storage directory. Only the owner can retrieve its metadata and download content. The directory must be writable only by the service account. Expired artifacts cease to be accessible. To remove an expired batch, run:

```text
uv run --env-file .env python -m agentcore.artifacts.cleanup --limit 100
```

The cleanup command also expires script records and execution payloads and reconciles artifact files with their
PostgreSQL metadata. See the [retention and recovery procedure](docs/m03-collector.md#удаление-и-восстановление).

## Web UI

Start the API with a migrated database and create an internal administrator. In another terminal, run from `frontend/`:

```text
npm ci
npm run dev
```

Open the loopback address printed by Vite. Its default API target is `http://127.0.0.1:8000`. Set `AGENTCORE_DEV_API` for the Vite process if you choose another local API port. The interface reads service status directly from the API and uses the same-origin proxy for its session cookie.

Run `npm run check`, `npm run test`, and `npm run build` from `frontend/` to validate changes.

## Pilot documentation

- [Быстрый старт, сотруднику и администратору](docs/m14-quick-start.md)
- [Components, PostgreSQL, permissions and OpenAPI](docs/m14-architecture.md)
- [Release readiness and migrations](docs/m14-infrastructure.md)
- [Backup, restore, incidents and TLS checks](docs/m14-operations.md)
- [Acceptance evidence and outstanding pilot decisions](docs/m14-acceptance.md)

## Verification

With `AGENTCORE_TEST_DATABASE_URL` set, the backend suite exercises fresh migrations, existing records, readiness, authorization, lease recovery and artifact ownership against PostgreSQL. `npm run test` exercises the browser UI with explicitly synthetic API fixtures. The [GitHub Actions workflow](.github/workflows/ci.yml) runs both suites, Python and TypeScript checks, a frontend build and a separate Compose smoke check. The local Compose stack is intended for trusted AgentCore components and synthetic test inputs.
