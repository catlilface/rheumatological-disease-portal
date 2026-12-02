#!/bin/sh
# The enclosing directories are private; only the individually mounted app
# password must be readable by container UID 10001 on Linux bind mounts.
set -eu
umask 077
# macOS ships LibreSSL as /usr/bin/openssl; it cannot generate Ed25519 keys.
openssl3() { case $(openssl version 2>/dev/null) in 'OpenSSL 3.'*) return 0 ;; *) return 1 ;; esac; }
if ! openssl3 && [ "$(uname -s)" = Darwin ] && command -v brew >/dev/null 2>&1; then
    prefix=$(brew --prefix openssl@3 2>/dev/null) || prefix=
    if [ -n "$prefix" ] && [ -x "$prefix/bin/openssl" ]; then PATH=$prefix/bin:$PATH; export PATH; fi
fi
openssl3 || { echo 'prepare: OpenSSL 3 is required (on macOS: brew install openssl@3).' >&2; exit 1; }
root=${MIS_SECRET_DIR:-.secrets}
mkdir -p "$root/db/apps" "$root/db/migrators"
[ -e .env ] || cp .env.example .env
secret() {
    if [ ! -e "$1" ]; then
        openssl rand -hex 32 | tr -d '\r' > "$1"
        chmod "$2" "$1"
    fi
    [ -s "$1" ] || { echo "Empty secret: $1" >&2; exit 1; }
}
secret "$root/postgres-password" 600
secret "$root/iam-key" 444
sh infra/db/prepare-command-auth.sh
sh infra/db/prepare-command-auth.sh screening
sh infra/db/prepare-command-auth.sh cabinet
sh infra/db/prepare-command-auth.sh report
sh infra/db/prepare-content-tls.sh documents
sh infra/db/prepare-command-auth.sh snapshot
sh infra/db/prepare-artifact-signing.sh
for owner in iam screening content reporting files ai bff cabinet; do
    secret "$root/db/apps/$owner" 444
    secret "$root/db/migrators/$owner" 600
done
