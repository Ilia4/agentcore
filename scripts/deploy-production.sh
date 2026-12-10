#!/bin/sh
# Run directly on the AgentCore node using operator-staged, checked release files.
set -eu
umask 077

if [ "$#" -ne 2 ] || ! printf '%s\n' "$2" | grep -Eq '^[0-9a-f]{40}$'; then
    printf 'Usage: %s INSTALL_ROOT FULL_COMMIT_SHA\n' "$0" >&2
    exit 2
fi

root=$(realpath -e -- "$1")
sha=$2
release="$root/releases/$sha"
prod="$root/.env.production"
image="agentcore-$sha.tar.gz"
exec 9>"$root/.deploy.lock"
flock -n 9
previous=$(realpath -e -- "$root/current")
case "$previous" in "$root/releases/"*) ;; *) exit 2 ;; esac
[ "$previous" != "$release" ]
[ "$(realpath -e -- "$release")" = "$release" ]
[ -f "$prod" ] && [ ! -L "$prod" ]
grep -Fxq "AGENTCORE_RELEASE=${previous##*/}" "$prod"

cd -- "$release"
awk -v name="$image" 'NF == 2 && ($2 == name || $2 == "./" name) { matched++ } END { exit !(NR == 1 && matched == 1) }' SHA256SUMS
sha256sum -c SHA256SUMS
docker image load -i "$image"
docker image inspect "agentcore-backend:$sha" "agentcore-ui:$sha" >/dev/null

unset AGENTCORE_RELEASE AGENTCORE_DEPLOYED_AT AGENTCORE_TELEGRAM_ENABLED COMPOSE_PROFILES
if grep -Fxq 'AGENTCORE_TELEGRAM_ENABLED=true' "$prod"; then
    export COMPOSE_PROFILES=telegram
fi
export AGENTCORE_PRODUCTION_ENV="$prod"
candidate=$(mktemp "$root/.release.XXXXXXXX")
next_link="$root/.current-$sha"
trap 'rm -f -- "$candidate" "$next_link"' EXIT
trap 'exit 1' HUP INT TERM
sed '/^AGENTCORE_RELEASE=/d; /^AGENTCORE_DEPLOYED_AT=/d' "$prod" > "$candidate"
printf 'AGENTCORE_RELEASE=%s\nAGENTCORE_DEPLOYED_AT=%s\n' "$sha" "$(date -u +%FT%TZ)" >> "$candidate"
AGENTCORE_PRODUCTION_ENV="$candidate" scripts/production-compose.sh config --quiet
ln -s -- "$release" "$next_link"

backup=$(AGENTCORE_BACKUP_COMPOSE="$previous/scripts/production-compose.sh" \
    scripts/backup-production.sh "$root/backups" --keep-paused)
printf 'Recovery backup: %s\n' "$backup"
if ! (cd -- "$backup" && sha256sum -c SHA256SUMS && cp -p -- "$prod" release.env); then
    (cd -- "$previous" && scripts/production-compose.sh up -d --no-build)
    exit 1
fi

printf 'Updating AgentCore to %s\n' "$sha"
mv -f -- "$candidate" "$prod"
smoke() {
    binding=$(scripts/production-compose.sh port ui 8080) || return 1
    case "$binding" in 127.0.0.1:[0-9]*) ;; *) return 1 ;; esac
    curl --fail --silent --show-error --max-time 10 "http://$binding/health/ready"
}
if ! scripts/production-compose.sh up --no-build --wait --wait-timeout 120 || ! smoke ||
    ! mv -Tf -- "$next_link" "$root/current"; then
    printf 'Upgrade failed. Follow the recovery runbook with %s.\n' "$backup" >&2
    exit 1
fi
printf '\nDeployed %s\n' "$sha"
