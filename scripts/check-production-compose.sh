#!/bin/sh
# Run exclusively in disposable CI. This exercises persistence and a restore
# to a separate database on the disposable PostgreSQL instance.
set -eu
compose="$(dirname -- "$0")/production-compose.sh"
backup="$(dirname -- "$0")/backup-production.sh"
directory=$(mktemp -d)

endpoint="http://127.0.0.1:${AGENTCORE_UI_PORT:-18080}"
curl --fail --silent --show-error "$endpoint/" | grep -q '<title>AgentCore</title>'
curl --fail --silent --show-error "$endpoint/health/ready" | grep -q '"status":"ready"'
code=$(curl --silent --show-error --output /dev/null --write-out '%{http_code}' \
    "$endpoint/api/v1/auth/session")
test "$code" = 401
"$compose" exec -T api python -c "from agentcore.main import create_app; assert create_app().openapi_url is None"

"$compose" exec -T api sh -c 'printf "%s" "synthetic-persistence-marker" > /var/lib/agentcore/artifacts/.ci-marker'
"$compose" restart api worker
archive=$("$backup" "$directory")
curl --fail --silent --show-error --retry 6 --retry-all-errors \
    "$endpoint/health/ready" | grep -q '"status":"ready"'
(cd -- "$archive" && sha256sum -c SHA256SUMS)
tar -xOzf "$archive/artifacts.tar.gz" ./.ci-marker | grep -q '^synthetic-persistence-marker$'
"$compose" exec -T db createdb --username agentcore agentcore_restore_test
"$compose" exec -T db pg_restore --username agentcore --dbname agentcore_restore_test \
    --exit-on-error < "$archive/database.dump"
"$compose" exec -T db psql --username agentcore --dbname agentcore_restore_test \
    --no-align --tuples-only --command 'SELECT version_num FROM alembic_version' |
    grep -Eq '^[0-9]{4}$'
"$compose" run --rm --no-deps -T cleanup
