#!/bin/sh
# Private signing key for Reporting; Documents receives only the public key.
set -eu
umask 077
root=${MIS_SECRET_DIR:-.secrets}
sign=$root/artifact-signing-v1
if [ ! -e "$sign" ]; then
    tmp=$(mktemp -d "$root/.artifact-signing.XXXXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    openssl genpkey -algorithm ED25519 -out "$tmp/private.pem"
    openssl pkey -in "$tmp/private.pem" -pubout -out "$tmp/public.pem"
    chmod 444 "$tmp"/*.pem
    mkdir "$sign"; mv "$tmp/private.pem" "$tmp/public.pem" "$sign/"
fi
openssl pkey -in "$sign/private.pem" -pubout | cmp - "$sign/public.pem"
