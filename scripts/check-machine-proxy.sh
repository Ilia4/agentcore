#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
AGENTCORE_MACHINE_DIR=$(mktemp -d)
export AGENTCORE_MACHINE_DIR
AGENTCORE_CONNECTOR_MACHINE_ORIGIN=https://127.0.0.1:18444
export AGENTCORE_CONNECTOR_MACHINE_ORIGIN

machine() {
    "$root/scripts/production-compose.sh" "$@"
}

cleanup() {
    machine stop machine-edge >/dev/null 2>&1 || true
    machine rm -f machine-edge >/dev/null 2>&1 || true
    rm -f -- "$AGENTCORE_MACHINE_DIR/agentcore.conf" "$AGENTCORE_MACHINE_DIR/synthetic-body" \
        "$AGENTCORE_MACHINE_DIR/archive.zip" "$AGENTCORE_MACHINE_DIR/headers" \
        "$AGENTCORE_MACHINE_DIR/tls/server.crt" "$AGENTCORE_MACHINE_DIR/tls/server.key"
    rmdir -- "$AGENTCORE_MACHINE_DIR/tls" "$AGENTCORE_MACHINE_DIR"
}
trap cleanup EXIT

mkdir "$AGENTCORE_MACHINE_DIR/tls"
cert="$AGENTCORE_MACHINE_DIR/tls/server.crt"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=AgentCore synthetic machine' \
    -addext 'subjectAltName=IP:127.0.0.1' \
    -keyout "$AGENTCORE_MACHINE_DIR/tls/server.key" -out "$cert" 2>/dev/null
python3 "$root/scripts/render-machine-proxy.py" "$AGENTCORE_MACHINE_DIR/agentcore.conf" \
    --source 192.0.2.1
machine config --quiet
(
    export COMPOSE_PROFILES=telegram
    services=$(machine config --services)
    printf '%s\n' "$services" | grep -Fxq telegram
    printf '%s\n' "$services" | grep -Fxq machine-edge
)
machine up -d --wait --wait-timeout 60 api machine-edge

origin='https://127.0.0.1:18444'
denied=$(curl --cacert "$cert" --silent --show-error --retry 4 --retry-all-errors \
    --output /dev/null --write-out '%{http_code}' "$origin/api/v1/agents/me")
test "$denied" = 403

gateway=$(docker network inspect agentcore-production_machine \
    --format '{{(index .IPAM.Config 0).Gateway}}')
python3 "$root/scripts/render-machine-proxy.py" "$AGENTCORE_MACHINE_DIR/agentcore.conf" \
    --source "$gateway"
machine restart machine-edge
machine exec -T machine-edge nginx -t
edge=$(machine ps -q machine-edge)
address=$(docker inspect "$edge" \
    --format '{{(index .NetworkSettings.Networks "agentcore-production_machine").IPAddress}}')

request() {
    curl --cacert "$cert" --interface "$gateway" \
        --connect-to "127.0.0.1:18444:$address:8443" \
        --silent --show-error --output /dev/null --write-out '%{http_code}' "$@"
}

test "$(request "$origin/api/v1/agents/me")" = 401
test "$(request "$origin/api/v1")" = 200
test "$(request "$origin/api/v1/connector/releases/0.1.0/connector")" = 404
test "$(request "$origin/api/v1/admin/connector-releases")" = 404
for kind in connector bridge; do
    curl --cacert "$cert" --interface "$gateway" \
        --connect-to "127.0.0.1:18444:$address:8443" --fail --silent --show-error \
        --dump-header "$AGENTCORE_MACHINE_DIR/headers" \
        --output "$AGENTCORE_MACHINE_DIR/archive.zip" \
        "$origin/api/v1/connector/releases/0.3.1/$kind"
    sum=$(sha256sum "$AGENTCORE_MACHINE_DIR/archive.zip" | cut -d ' ' -f 1)
    tr -d '\r' < "$AGENTCORE_MACHINE_DIR/headers" | grep -iq "^x-connector-sha256: $sum$"
done
test "$(request "$origin/")" = 404
test "$(request "$origin/api/v1/admin/agents")" = 404
test "$(request "$origin/api/v1/auth/session")" = 404
test "$(request "$origin/health/ready")" = 404
test "$(request "$origin/api/v1/events")" = 404
test "$(request "$origin/api/v1/tools/aggregate_table/versions/1.0.0/source")" = 404
test "$(request -X POST -H 'Content-Type: application/json' --data '{}' \
    "$origin/api/v1/agents/enroll")" = 422
dd if=/dev/zero of="$AGENTCORE_MACHINE_DIR/synthetic-body" bs=1024 count=257 2>/dev/null
test "$(request --data-binary "@$AGENTCORE_MACHINE_DIR/synthetic-body" \
    "$origin/api/v1/events")" = 413
