#!/bin/sh
set -eu

dbmate_image=ghcr.io/amacneil/dbmate:2.38.2
if [ "${1:-}" = "--pull" ]; then
    exec docker pull "$dbmate_image"
fi

if [ "${1:-}" = "--docker" ]; then
    postgres_container=${2:?PostgreSQL container ID is required}
    credentials=${MIS_SECRET_DIR:-.secrets}/db/migrators
    case $credentials in
        /*) ;;
        *) credentials=$PWD/$credentials ;;
    esac
    host_root=$PWD
    case $(uname -s) in
        MINGW*|MSYS*)
            host_root=$(cygpath -am "$PWD")
            credentials=$(cygpath -am "$credentials")
            export MSYS_NO_PATHCONV=1
            ;;
    esac

    set -- --rm --network "container:$postgres_container" \
        -e DBMATE_HOST=127.0.0.1 \
        -v "$host_root/infra/db:/db:ro" -v "$credentials:/credentials:ro"

    for owner in iam screening content reporting files ai bff cabinet; do
        set -- "$@" -v "$host_root/services/$owner/migrations:/services/$owner/migrations:ro"
    done

    if [ "${MIS_DEPLOY_WITH_ARMOR:-0}" = 1 ]; then
        set -- "$@" --security-opt apparmor=mis-selfhost
    fi
    exec docker run "$@" --entrypoint sh "$dbmate_image" /db/migrate.sh
fi

for owner in iam screening content reporting files ai bff cabinet; do
    echo "Migrating mis_$owner"
    PGPASSWORD=$(cat "/credentials/$owner"); export PGPASSWORD
    export DATABASE_URL="postgres://mis_${owner}_migrator@${DBMATE_HOST:-postgres}:5432/mis_${owner}?sslmode=disable&search_path=migration"
    dbmate --no-dump-schema --migration-lock -d /db/common -d "/services/$owner/migrations" migrate --strict
done
