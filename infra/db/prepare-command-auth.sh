#!/bin/sh
# Persist a separate signing key; Kafka workloads must never share IAM's key.
set -eu
umask 077
root=${MIS_SECRET_DIR:-.secrets}
mkdir -p "$root"
chmod 700 "$root"
owner=${1:-content}
case "$owner" in content|screening|cabinet|report|snapshot) ;; *) exit 2 ;; esac
key=$root/$owner-command-key
state=$root/.$owner-command-auth
lock=$root/.$owner-command-auth.lock
if ! mkdir "$lock" 2>/dev/null; then
    echo 'Command authentication preparation is already running; refusing replacement' >&2
    exit 1
fi
tmp=
cleanup() {
    [ -z "$tmp" ] || rm -f -- "$tmp"
    rmdir "$lock"
}
trap cleanup EXIT
invalid() {
    echo 'Command authentication key is missing, unreadable or invalid; refusing replacement' >&2
    exit 1
}
validate() {
    [ -f "$key" ] && [ ! -L "$key" ] && [ -r "$key" ] || invalid
    [ "$(wc -c < "$key" | tr -d '[:space:]')" = 65 ] || invalid
    # Inspect bytes so grep's handling of binary/NUL input cannot accept it.
    bytes=$(od -An -v -tx1 "$key" | tr -d '[:space:]')
    printf '%s\n' "$bytes" | LC_ALL=C grep -Eq '^(3[0-9]|6[1-6]){64}0a$' || invalid
}
if [ -e "$key" ] || [ -L "$key" ]; then
    validate
    chmod 444 "$key"
    # Adopt a previously provisioned valid key without changing its contents.
    [ -d "$state" ] || mkdir "$state"
    exit 0
fi
# Leave the state marker after an interrupted first generation too. Operators
# must restore the original key or explicitly repair that incomplete state.
[ ! -e "$state" ] && [ ! -L "$state" ] || invalid
mkdir "$state"
tmp=$(mktemp "$state/.key.XXXXXXXX")
openssl rand -hex 32 > "$tmp"
# OpenSSL may use CRLF on Windows; the on-disk contract is always one LF.
tr -d '\r' < "$tmp" > "$tmp.lf"
mv "$tmp.lf" "$tmp"
chmod 444 "$tmp"
# Hard linking fails if anything has appeared at the destination; never rotate.
ln "$tmp" "$key"
validate
