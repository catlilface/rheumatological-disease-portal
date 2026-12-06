#!/usr/bin/env bash
# Run inside an extracted release. apply.sh owns the deployment-wide lock.
set -euo pipefail
umask 077

: "${TAG_NAME:?Set TAG_NAME}"
: "${DEPLOY_DIR:?Set DEPLOY_DIR}"
: "${MIS_SECRET_DIR:?Set MIS_SECRET_DIR}"
: "${COMPOSE_PROJECT_NAME:?Set COMPOSE_PROJECT_NAME}"

[[ "$TAG_NAME" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Invalid release tag' >&2; exit 1; }
[[ "$COMPOSE_PROJECT_NAME" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || { echo 'Invalid Compose project name' >&2; exit 1; }
[[ "$DEPLOY_DIR" == /* && "$MIS_SECRET_DIR" == /* ]] || { echo 'Deployment paths must be absolute' >&2; exit 1; }
cd "$DEPLOY_DIR"
for file in Makefile deploy.yml deploy.apparmor.yaml infra/apparmor/mis-selfhost .env infra/db/migrate.sh; do
    [[ -f "$file" ]] || { echo "Missing release input: $file" >&2; exit 1; }
done

# The .env is data for Compose, never executable shell code. These settings are
# owned by CD, so a secret cannot accidentally switch projects or Docker hosts.
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?(TAG_NAME|MIS_SECRET_DIR|COMPOSE_[A-Z_]+|DOCKER_[A-Z_]+)[[:space:]]*[:=]' .env; then
    echo '.env must not override CD, Compose or Docker settings' >&2
    exit 1
fi
export TAG_NAME MIS_SECRET_DIR COMPOSE_PROJECT_NAME
unset MAKEFLAGS MAKEOVERRIDES MFLAGS COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES

log="$DEPLOY_DIR/deploy.log"
: > "$log"
chmod 600 "$log" .env
run() {
    if ! "$@" >> "$log" 2>&1; then
        echo "Deployment failed; inspect $log on the server" >&2
        exit 1
    fi
}
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" -f deploy.yml -f deploy.apparmor.yaml)

echo "Preparing release $TAG_NAME"
run make prepare
run "${compose[@]}" config --quiet
echo 'Downloading service and migration images'
run "${compose[@]}" --profile tools pull
run sh infra/db/migrate.sh --pull

# A new Postgres major rejects an old data directory. Detect this while the
# previous release can still serve traffic; leave the offline migration to the operator.
check_pg_major() {
    local pg current image target
    pg=$(docker ps -q --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
        --filter label=com.docker.compose.service=postgres --filter label=com.docker.compose.oneoff=False) || return 1
    [[ -n $pg ]] || return 0
    current=$(docker exec "$pg" sh -ec 'cat "$PGDATA/PG_VERSION"') || return 1
    image=$("${compose[@]}" config --images postgres) || return 1
    target=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$image" | awk -F= '$1=="PG_MAJOR" {print $2}') || return 1
    printf 'PostgreSQL major: running data %s, target image %s\n' "$current" "$target"
    [[ $current =~ ^[0-9]+$ && $current == "$target" ]]
}
if ! check_pg_major >> "$log" 2>&1; then
    echo 'PostgreSQL data/target major mismatch or unreadable version. Old services were not stopped. See infra/README.md (PostgreSQL 18 → 19) before retrying.' >&2
    exit 1
fi

# down completes for every old service, including orphans, before make deploy-with-armor
# starts PostgreSQL, runs migrations and starts the application. No -v here.
echo 'Stopping the previous version'
run "${compose[@]}" --profile '*' down --remove-orphans --timeout 30
echo 'Migrating and starting the new version'
run make deploy-with-armor
echo "Release $TAG_NAME is ready"
