# Local infrastructure

This directory contains deployment definitions and scripts for the trusted local stack. Agent profiles and the isolated executor have separate operating boundaries. See the [pilot plan](../docs/m00-pilot.md).

Compose starts PostgreSQL, runs Alembic in a one-shot service, then starts the API and worker. The UI serves the built Vite application and proxies API and health requests on one loopback port. The database and API have no published host ports. PostgreSQL 18 persists its versioned data directory under the parent volume. [PostgreSQL Docker image documentation](https://hub.docker.com/_/postgres)

The worker healthcheck verifies database readiness without leasing work. Lease recovery and execution are covered by the PostgreSQL integration tests. See [the launch instructions](../README.md#local-launch-with-docker-compose).
