#!/usr/bin/env bash
# Disposable integration test only. No default project, .env, reusable DB,
# image tag or published application port. Run from repository root.
set -euo pipefail
umask 077
mkdir -p .build-cabinet
tmp=$(mktemp -d "$PWD/.build-cabinet/stack.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
export MIS_SECRET_DIR="$tmp/credentials" COMPOSE_PROJECT_NAME="cabinet-test-$(basename "$tmp" | tr '[:upper:].' '[:lower:]-')"
mkdir -p "$MIS_SECRET_DIR/db/apps" "$MIS_SECRET_DIR/db/migrators"
for owner in iam cabinet content files screening reporting ai; do openssl rand -hex 32 > "$MIS_SECRET_DIR/db/apps/$owner"; chmod 444 "$MIS_SECRET_DIR/db/apps/$owner"; openssl rand -hex 32 > "$MIS_SECRET_DIR/db/migrators/$owner"; done
openssl rand -hex 32 > "$MIS_SECRET_DIR/postgres-password"; openssl rand -hex 32 > "$MIS_SECRET_DIR/iam-key"; chmod 444 "$MIS_SECRET_DIR/iam-key"
sh infra/db/prepare-content-tls.sh cabinet
sh infra/db/prepare-command-auth.sh
sh infra/db/prepare-command-auth.sh cabinet
cat > "$tmp/test.yml" <<EOF
services:
  bff:
    image: $COMPOSE_PROJECT_NAME-bff:test
    environment: {BFF_CONTENT_COMMANDS_ENABLED: 'false'}
    ports: ['127.0.0.1::8000']
  frontend:
    image: $COMPOSE_PROJECT_NAME-frontend:test
    ports: !override ['127.0.0.1::80']
  cabinet: {image: $COMPOSE_PROJECT_NAME-bff:test}
  iam: {image: $COMPOSE_PROJECT_NAME-iam:test}
EOF
dc=(docker compose --env-file /dev/null -p "$COMPOSE_PROJECT_NAME" -f compose.yaml -f "$tmp/test.yml")
cleanup(){ "${dc[@]}" down -v --remove-orphans; docker image rm "$COMPOSE_PROJECT_NAME-bff:test" "$COMPOSE_PROJECT_NAME-iam:test" "$COMPOSE_PROJECT_NAME-frontend:test" >/dev/null 2>&1 || :; rm -rf -- "$tmp"; }; trap cleanup EXIT
"${dc[@]}" build bff iam
"${dc[@]}" up -d --wait postgres kafka
"${dc[@]}" run --rm db-bootstrap
for owner in iam cabinet; do
 docker run --rm --network "container:$("${dc[@]}" ps -q postgres)" -e DATABASE_URL="postgres://mis_${owner}_migrator@127.0.0.1/mis_$owner?sslmode=disable&search_path=migration" -v "$MIS_SECRET_DIR/db/migrators/$owner:/password:ro" -v "$PWD/infra/db/common:/common:ro" -v "$PWD/services/$owner/migrations:/migrations:ro" --entrypoint sh ghcr.io/amacneil/dbmate:2.38.2 -c 'export PGPASSWORD=$(cat /password); dbmate --no-dump-schema -d /common -d /migrations migrate --strict'
done
"${dc[@]}" up -d --wait iam cabinet bff
url=http://$("${dc[@]}" port bff 8000)
python3 services/cabinet/test-flow.py "$url" "$tmp/restart.json"
"${dc[@]}" restart cabinet bff
"${dc[@]}" up -d --wait cabinet bff
python3 services/cabinet/test-flow.py "http://$("${dc[@]}" port bff 8000)" "$tmp/restart.json" resume
docker run --rm --network "${COMPOSE_PROJECT_NAME}_rpc" -v "$PWD/services/cabinet/test-private.py:/app/check.py:ro" -v "$MIS_SECRET_DIR/portal-tls-v4/bff:/test-certs/bff:ro" -v "$MIS_SECRET_DIR/portal-tls-v4/cabinet:/test-certs/cabinet:ro" -v "$MIS_SECRET_DIR/portal-tls-v4/reporting:/test-certs/reporting:ro" "$COMPOSE_PROJECT_NAME-iam:test" python /app/check.py
if [ "${CABINET_TEST_BROWSER:-0}" = 1 ]; then
 "${dc[@]}" build frontend
 "${dc[@]}" up -d --wait frontend
 node frontend/tests/integration/cabinet.mjs "http://$("${dc[@]}" port frontend 80)"
fi
