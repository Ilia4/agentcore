#!/bin/sh
# Read-only inventory for the host selected by the operator.
set -eu

section() { printf '\n%s\n' "$1"; }

section "Operating system and CPU"
if [ -r /etc/os-release ]; then
    awk -F= '/^(ID|VERSION_ID)=/ { print }' /etc/os-release
fi
uname -m
getconf _NPROCESSORS_ONLN

section "Memory and swap (KiB)"
awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree):/ { print }' /proc/meminfo

section "Storage (KiB) and load"
df -Pk "${1:-/}"
awk '{ print $1, $2, $3 }' /proc/loadavg

section "Listeners"
if command -v ss >/dev/null 2>&1; then
    ss -lntuH | awk '{ print $1, $5 }'
else
    printf 'ss unavailable\n'
fi

section "Reverse proxy processes"
if command -v ps >/dev/null 2>&1; then
    ps -e -o comm= | awk '/^(nginx|caddy|traefik|haproxy|apache2|httpd)$/ { print }' | sort -u
fi

section "Docker and running containers"
if command -v docker >/dev/null 2>&1; then
    if docker version --format '{{.Server.Version}}' 2>/dev/null; then
        docker compose version 2>/dev/null || printf 'Compose unavailable\n'
        docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}\t{{.Status}}' 2>/dev/null ||
            printf 'Container inventory unavailable for this account\n'
    else
        printf 'Docker daemon unavailable for this account\n'
    fi
else
    printf 'Docker unavailable\n'
fi

section "Backup tools"
for tool in pg_dump pg_restore tar sha256sum; do
    if command -v "$tool" >/dev/null 2>&1; then
        printf '%s available\n' "$tool"
    fi
done
