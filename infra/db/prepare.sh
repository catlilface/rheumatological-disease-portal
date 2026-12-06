#!/bin/sh
# The enclosing directories are private; only the individually mounted app
# password must be readable by container UID 10001 on Linux bind mounts.
set -eu
umask 077
. infra/db/openssl3.sh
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
secret "$root/ai-settings-key" 444
sh infra/db/prepare-command-auth.sh
sh infra/db/prepare-command-auth.sh screening
sh infra/db/prepare-command-auth.sh cabinet
sh infra/db/prepare-command-auth.sh report
sh infra/db/prepare-ai-tls.sh
sh infra/db/prepare-command-auth.sh snapshot
sh infra/db/prepare-artifact-signing.sh
for owner in iam screening content reporting files ai bff cabinet; do
    secret "$root/db/apps/$owner" 444
    secret "$root/db/migrators/$owner" 600
done
