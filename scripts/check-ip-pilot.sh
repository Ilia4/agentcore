#!/bin/sh
# Run against the disposable production Compose project in CI.
set -eu
script_dir=$(dirname -- "$0")
compose="$script_dir/production-compose.sh"

AGENTCORE_PILOT_DIR=$(mktemp -d)
export AGENTCORE_PILOT_DIR
mkdir -- "$AGENTCORE_PILOT_DIR/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=AgentCore synthetic test' \
    -addext 'subjectAltName=IP:127.0.0.1' \
    -keyout "$AGENTCORE_PILOT_DIR/tls/server.key" \
    -out "$AGENTCORE_PILOT_DIR/tls/server.crt" 2>/dev/null
python3 "$script_dir/render-ip-pilot.py" 192.0.2.1 "$AGENTCORE_PILOT_DIR/agentcore.conf"
"$compose" up -d --no-deps ip-edge
endpoint='https://127.0.0.1:18443'
cert="$AGENTCORE_PILOT_DIR/tls/server.crt"
deny=$(curl --cacert "$cert" --silent --show-error --retry 5 --retry-all-errors \
    --header 'X-Forwarded-For: 192.0.2.1' --output /dev/null --write-out '%{http_code}' \
    "$endpoint/")
test "$deny" = 403

gateway=$(docker network inspect agentcore-production_default \
    --format '{{(index .IPAM.Config 0).Gateway}}')
python3 "$script_dir/render-ip-pilot.py" "$gateway" "$AGENTCORE_PILOT_DIR/agentcore.conf"
"$compose" restart ip-edge
edge=$("$compose" ps -q ip-edge)
edge_ip=$(docker inspect "$edge" \
    --format '{{(index .NetworkSettings.Networks "agentcore-production_default").IPAddress}}')
trusted_curl() {
    curl --cacert "$cert" --interface "$gateway" \
        --connect-to "127.0.0.1:18443:$edge_ip:8443" "$@"
}
trusted_curl --fail --silent --show-error --retry 5 --retry-all-errors \
    "$endpoint/" | grep -q '<title>AgentCore</title>'
trusted_curl --fail --silent --show-error --retry 6 --retry-all-errors \
    "$endpoint/health/ready" | grep -q '"status":"ready"'
trusted_curl --silent --show-error --dump-header "$AGENTCORE_PILOT_DIR/headers" \
    --output /dev/null "$endpoint/"
grep -iq '^content-security-policy: ' "$AGENTCORE_PILOT_DIR/headers"
code=$(trusted_curl --silent --show-error --output /dev/null \
    --write-out '%{http_code}' "$endpoint/api/v1/auth/session")
test "$code" = 401
code=$(trusted_curl --silent --show-error --output /dev/null \
    --write-out '%{http_code}' "$endpoint/openapi.json")
test "$code" = 404

public_curl() {
    curl --cacert "$cert" --silent --show-error --max-time 3 "$@"
}

reload_edge() {
    "$compose" exec -T ip-edge nginx -t
    "$compose" exec -T ip-edge nginx -s reload
}

wait_for_status() {
    path="$1"
    expected="$2"
    for attempt in 1 2 3 4 5; do
        code=$(public_curl --output /dev/null --write-out '%{http_code}' "$endpoint$path") || code=000
        if [ "$code" = "$expected" ]; then
            return 0
        fi
        sleep 1
    done
    printf 'Expected %s on %s after proxy reload, received %s\n' "$expected" "$path" "$code" >&2
    return 1
}

python3 "$script_dir/render-ip-pilot.py" 192.0.2.1 "$AGENTCORE_PILOT_DIR/agentcore.conf"
reload_edge
wait_for_status / 403
python3 "$script_dir/render-ip-pilot.py" --public "$AGENTCORE_PILOT_DIR/agentcore.conf"
reload_edge
wait_for_status / 200
public_curl --fail "$endpoint/" | grep -q '<title>AgentCore</title>'
public_curl --fail "$endpoint/api/v1/auth/registration" | grep -q '"mode":"closed"'
for path in /health/ready /api/v1/agents/enroll /api/v1/agents/me /api/v1/events \
    /api/v1/ai/bridges/register /api/v1/ai/jobs/claim /api/v1/connector/releases/0.3.1/connector; do
    code=$(public_curl --output /dev/null --write-out '%{http_code}' "$endpoint$path")
    if [ "$code" != 404 ]; then
        printf 'Expected 404 on %s, received %s\n' "$path" "$code" >&2
        exit 1
    fi
done
code=$(public_curl --output /dev/null --write-out '%{http_code}' "$endpoint/api/v1/auth/session")
test "$code" = 401
"$compose" stop ip-edge
