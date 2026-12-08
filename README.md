# AgentCore

AgentCore is a platform for collecting and reusing verified tools across independently operated agents. See the [specification](docs/spec/01_FULL_SPEC.md), [M00 findings](docs/discovery.md), and [progress](docs/progress.md).

## Repository

| Path | Responsibility |
|---|---|
| `backend/agentcore` | Python modular monolith, organized by domain. |
| `frontend` | Web UI and its independent dependency lock. |
| `connector` | Future AgentCore Connector skill and client, specified in M06. |
| `tests` | Backend tests and locally supplied synthetic fixtures. |
| `infra` | Local infrastructure and migration support. |
| `docs` | Specification, decisions, operational guidance and progress. |

## Development setup

Use Python 3.12–3.14, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js 22. Run these commands from the repository root.

```text
uv sync --locked
uv run ruff check
uv run ruff format --check
uv run pytest
cd frontend
npm ci
npm run check
```

`uv.lock` and `frontend/package-lock.json` record exact resolved dependencies. The example environment file has empty credentials. Give each development environment its own database and place private configuration in the ignored `.env` file.

## API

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

Use `--once` to poll once. Job enqueueing is internal in M01. The worker claims jobs under PostgreSQL row locks and marks results only while it owns the lease. It retries failed jobs up to their recorded attempt limit and recovers expired leases. Its sole executable handler at this stage is the fixed `system.noop` operation.

## Artifacts

Authenticated UI users send raw bytes to `POST /api/v1/artifacts` with a supported Content-Type and CSRF header. The API generates the UUID, computes SHA-256, applies the size limit and publishes the file atomically within the private storage directory. Only the owner can retrieve its metadata and download content. The directory must be writable only by the service account. Expired artifacts cease to be accessible. To remove an expired batch, run:

```text
uv run --env-file .env python -m agentcore.artifacts.cleanup --limit 100
```

An interrupted publication can leave an unreferenced file. Backups and operational cleanup should treat artifact files and the database as one storage boundary.

## Web UI

Start the API with a migrated database and create an internal administrator. In another terminal, run from `frontend/`:

```text
npm ci
npm run dev
```

Open the loopback address printed by Vite. Its default API target is `http://127.0.0.1:8000`. Set `AGENTCORE_DEV_API` for the Vite process if you choose another local API port. The interface reads service status directly from the API and uses the same-origin proxy for its session cookie.

Run `npm run check`, `npm run test`, and `npm run build` from `frontend/` to validate changes.
