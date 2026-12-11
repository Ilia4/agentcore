#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    printf 'Usage: sh check-tls-expiry.sh CERTIFICATE_FILE\n' >&2
    exit 2
fi

if ! expiry=$(openssl x509 -in "$1" -noout -enddate 2>/dev/null); then
    printf 'tls_certificate_status=unknown\n'
    exit 2
fi

if openssl x509 -in "$1" -noout -checkend 604800 >/dev/null 2>&1; then
    printf 'tls_certificate_status=valid_window\n'
else
    printf 'tls_certificate_status=renewal_due\n'
    printf '%s\n' "$expiry"
    exit 1
fi
printf '%s\n' "$expiry"
