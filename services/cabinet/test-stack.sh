#!/usr/bin/env bash
# Disposable integration test only. No default project, .env, reusable DB,
# image tag or published application port. Run from repository root.
set -euo pipefail
umask 077
mkdir -p .build-cabinet
tmp=$(mktemp -d "$PWD/.build-cabinet/stack.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
export MIS_SECRET_DIR="$tmp/credentials" COMPOSE_PROJECT_NAME="cabinet-test-$(basename "$tmp" | tr '[:upper:].' '[:lower:]-')"
# Use production bootstrap for all transport keys and restricted roles, without
# initializing .env in the caller's checkout or opening a developer volume.
ln -s "$PWD/infra" "$tmp/infra"; touch "$tmp/.env"
(cd "$tmp" && sh infra/db/prepare.sh)
cat > "$tmp/test.yml" <<EOF
services:
  bff:
    image: $COMPOSE_PROJECT_NAME-bff:test
    environment: {BFF_CONTENT_COMMANDS_ENABLED: 'false', DEBUG: 'false'}
    ports: ['127.0.0.1::8000']
  frontend:
    image: $COMPOSE_PROJECT_NAME-frontend:test
    ports: !override ['127.0.0.1::80']
  cabinet: {image: $COMPOSE_PROJECT_NAME-bff:test}
  iam: {image: $COMPOSE_PROJECT_NAME-iam:test}
EOF
dc=(docker compose --env-file /dev/null -p "$COMPOSE_PROJECT_NAME" -f compose.yaml -f "$tmp/test.yml")
cleanup(){ code=$?; if [ "$code" != 0 ]; then "${dc[@]}" logs --no-color --tail 60 bff cabinet iam >&2 || :; fi; "${dc[@]}" down -v --remove-orphans; docker image rm "$COMPOSE_PROJECT_NAME-bff:test" "$COMPOSE_PROJECT_NAME-iam:test" "$COMPOSE_PROJECT_NAME-frontend:test" >/dev/null 2>&1 || :; rm -rf -- "$tmp"; exit "$code"; }; trap cleanup EXIT
"${dc[@]}" build bff iam
"${dc[@]}" up -d --wait postgres kafka
"${dc[@]}" run --rm db-bootstrap
sh infra/db/migrate.sh --docker "$("${dc[@]}" ps -q postgres)"
"${dc[@]}" up -d --wait iam cabinet bff
url=http://$("${dc[@]}" port bff 8000)
python3 services/cabinet/test-flow.py "$url" "$tmp/restart.json"
"${dc[@]}" logs --no-color postgres > "$tmp/postgres.log"
python3 - "$tmp/postgres.log" <<'CHECK_SNILS_LOG'
from pathlib import Path
import sys
log = Path(sys.argv[1]).read_text()
assert '002-003-004 05' not in log and '009-008-007 06' not in log, 'Duplicate SNILS leaked into PostgreSQL logs'
print('PASS: expected SNILS conflicts do not expose identifiers in PostgreSQL logs')
CHECK_SNILS_LOG
"${dc[@]}" restart cabinet bff
"${dc[@]}" up -d --wait cabinet bff
python3 services/cabinet/test-flow.py "http://$("${dc[@]}" port bff 8000)" "$tmp/restart.json" resume
docker run --rm --network "${COMPOSE_PROJECT_NAME}_rpc" -v "$PWD/services/cabinet/test-private.py:/app/check.py:ro" -v "$MIS_SECRET_DIR/portal-tls-cabinet-v4/bff:/test-certs/bff:ro" -v "$MIS_SECRET_DIR/portal-tls-cabinet-v4/cabinet:/test-certs/cabinet:ro" -v "$MIS_SECRET_DIR/portal-tls-cabinet-v4/reporting:/test-certs/reporting:ro" "$COMPOSE_PROJECT_NAME-iam:test" python /app/check.py
"${dc[@]}" exec -T iam python -m unittest service.tests.test_content_access service.tests.test_policy
if [ "${CABINET_TEST_BROWSER:-0}" = 1 ]; then
 "${dc[@]}" build frontend
 "${dc[@]}" up -d --wait frontend
 node frontend/tests/integration/cabinet.mjs "http://$("${dc[@]}" port frontend 80)"
fi
