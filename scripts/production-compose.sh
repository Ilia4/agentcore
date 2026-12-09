#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
env_file=${AGENTCORE_PRODUCTION_ENV:-"$root/.env.production"}
exec docker compose --env-file "$env_file" --project-name agentcore-production \
    -f "$root/compose.yaml" -f "$root/compose.production.yaml" "$@"
