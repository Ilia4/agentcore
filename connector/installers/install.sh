#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root"
action=install
case "${1:-}" in
    install|enroll|status|diagnose|start|stop|update|uninstall)
        action=$1
        shift
        ;;
esac
for interpreter in python3.14 python3.13 python3.12 python3; do
    if command -v "$interpreter" >/dev/null 2>&1 &&
       "$interpreter" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] < (3, 15))'
    then
        exec "$interpreter" -m connector.install "$action" "$@"
    fi
done
printf '%s\n' 'Python 3.12, 3.13, or 3.14 is required.' >&2
exit 2
