#!/bin/sh
# Keep the database dump and artifact archive from the same quiescent interval.
set -eu
umask 077

if [ "$#" -ne 1 ]; then
    printf 'Usage: %s BACKUP_DIRECTORY\n' "$0" >&2
    exit 2
fi

compose="$(dirname -- "$0")/production-compose.sh"
mkdir -p -- "$1"
target=$(CDPATH='' cd -- "$1" && pwd)
staging=$(mktemp -d "$target/incomplete.XXXXXXXX")
running=$("$compose" ps --status running --services)

restart_services() {
    status=$?
    trap - EXIT
    for service in worker api telegram; do
        if printf '%s\n' "$running" | grep -Fxq "$service"; then
            "$compose" start "$service" >&2 || status=1
        fi
    done
    exit "$status"
}
trap restart_services EXIT
trap 'exit 1' HUP INT TERM

for service in api worker telegram; do
    if printf '%s\n' "$running" | grep -Fxq "$service"; then
        "$compose" stop "$service" >&2
    fi
done

"$compose" exec -T db pg_dump --username agentcore --dbname agentcore --format custom \
    > "$staging/database.dump"
"$compose" run --rm --no-deps -T --entrypoint tar api \
    -C /var/lib/agentcore/artifacts -czf - . > "$staging/artifacts.tar.gz"
(
    cd -- "$staging"
    sha256sum database.dump artifacts.tar.gz > SHA256SUMS
)
complete="$target/agentcore-$(date -u +%Y%m%dT%H%M%SZ)-${staging##*.}"
mv -- "$staging" "$complete"
printf '%s\n' "$complete"
