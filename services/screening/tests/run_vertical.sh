#!/usr/bin/env bash
# Disposable real HTTP -> BFF -> Kafka/mTLS IAM -> Screening -> PostgreSQL test.
set -euo pipefail
cd "$(dirname "$0")/../../.."
root=$PWD
tmp=$(mktemp -d)
project="screeningtest$(openssl rand -hex 12)"
export MIS_SECRET_DIR="$tmp/credentials" MIS_BFF_DB=true MIS_DOCUMENTS_TLS=1
export IAM_ADMIN_EMAIL='' IAM_ADMIN_PASSWORD='' BFF_CONTENT_COMMANDS_ENABLED=false
export SCREENING_KAFKA_BROKERS=kafka:19092 BFF_CONTENT_BROKERS=kafka:19092
cat > "$tmp/test.yaml" <<EOF
services:
  bff:
    image: $project-bff
    ports: ['127.0.0.1::8000']
  iam:
    image: $project-iam
  screening:
    image: $project-screening
    environment: {SCREENING_DEFAULT_SURVEY: example}
  db-bootstrap:
    environment: {MIS_BFF_DB: 'true'}
EOF
stack() { docker compose --env-file /dev/null -p "$project" -f "$root/compose.yaml" -f "$tmp/test.yaml" "$@"; }
cleanup() {
  if [ "$?" -ne 0 ]; then stack logs --tail=35 screening bff iam >&2; fi
  stack down --volumes --remove-orphans >/dev/null
  docker image rm "$project-bff" "$project-iam" "$project-screening" >/dev/null 2>&1 || :
  rm -rf "$tmp"
}
trap cleanup EXIT
# prepare may initialize .env; never do that in the checkout.
ln -s "$root/infra" "$tmp/infra"; touch "$tmp/.env"
(cd "$tmp" && sh infra/db/prepare.sh)
stack build bff iam screening
stack up -d --wait postgres kafka
stack run --rm --no-deps db-bootstrap
sh infra/db/migrate.sh --docker "$(stack ps -q postgres)"
stack up --no-build -d --wait iam screening bff
port=$(stack port bff 8000 | awk -F: '{print $NF}')
python3 "$root/services/screening/tests/journey.py" "$port" --empty
# Test-only explicit publication. No source material or approval is inferred.
stack exec -T screening sh -ec 'printf "%s" "Synthetic non-diagnostic test" >/tmp/test-disclaimer; python -m service.publish service/tests/fixtures/example_rules.json --disclaimer-file /tmp/test-disclaimer --disclaimer-version test-v1'
python3 "$root/services/screening/tests/journey.py" "$port" --pdf-probe "$project" "$MIS_SECRET_DIR/portal-tls-v2/documents"
