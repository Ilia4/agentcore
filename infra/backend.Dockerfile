FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}" PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock alembic.ini ./
COPY backend ./backend
COPY connector ./connector
COPY infra/migrations ./infra/migrations
RUN uv sync --locked --no-dev --no-editable \
    && python -m connector.distribution \
    && python -m connector.distribution --with-bridge \
    && groupadd --system agentcore \
    && useradd --system --gid agentcore --no-create-home agentcore \
    && install -d -m 0700 -o agentcore -g agentcore /var/lib/agentcore/artifacts
USER agentcore
