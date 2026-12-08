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
