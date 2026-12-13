#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
env_file=${AGENTCORE_PRODUCTION_ENV:-"$root/.env.production"}
if [ -n "${AGENTCORE_PILOT_DIR:-}" ]; then
    set -- -f "$root/compose.ip-pilot.yaml" "$@"
fi
if [ -n "${AGENTCORE_MACHINE_DIR:-}" ]; then
    COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}machine-ingress"
    export COMPOSE_PROFILES
    set -- -f "$root/compose.machine.yaml" "$@"
fi
exec docker compose --env-file "$env_file" --project-name agentcore-production \
    -f "$root/compose.yaml" -f "$root/compose.production.yaml" "$@"
