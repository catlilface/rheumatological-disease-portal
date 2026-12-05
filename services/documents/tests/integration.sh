#!/bin/sh
set -eu

cd "$(dirname "$0")/../../.."
export MIS_SECRET_DIR
MIS_SECRET_DIR=$(mktemp -d)
container=
cleanup() {
    if [ -n "$container" ]; then
        docker rm -f -v "$container" >/dev/null || true
    fi
    rm -rf "$MIS_SECRET_DIR"
}
trap cleanup EXIT

sh infra/db/prepare.sh
container=$(docker run -d --rm --hostname postgres -p 127.0.0.1::5432 \
    -e POSTGRES_PASSWORD_FILE=/run/secrets/postgres-password \
    -v "$MIS_SECRET_DIR/postgres-password:/run/secrets/postgres-password:ro" \
    -v "$MIS_SECRET_DIR/db:/credentials:ro" \
    -v "$PWD/infra/db/bootstrap.sh:/bootstrap.sh:ro" postgres:19.0-alpine3.24)
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 >/dev/null 2>&1; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 30 ]; then
        echo "Test PostgreSQL did not become ready" >&2
        exit 1
    fi
    sleep 1
done
docker exec "$container" sh /bootstrap.sh >/dev/null
sh infra/db/migrate.sh --docker "$container"
address=$(docker port "$container" 5432/tcp)
password=$(cat "$MIS_SECRET_DIR/db/apps/files")
export DOCUMENTS_TEST_DATABASE_URL="postgres://mis_files_app:$password@$address/mis_files?sslmode=disable"
cd services/documents
go test -race -count=1 ./...
