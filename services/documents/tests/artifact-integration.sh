#!/usr/bin/env bash
# Disposable real transport verification. Never reuse an existing project, port, image tag or volume.
set -euo pipefail
cd "$(dirname "$0")/../../.."
mkdir -p .secrets
MIS_SECRET_DIR=$(mktemp -d "$PWD/.secrets/artifacts.XXXXXXXX")
export MIS_SECRET_DIR
export COMPOSE_PROJECT_NAME=rdp-artifact-it-$(basename "$MIS_SECRET_DIR" | tr '[:upper:].' '[:lower:]-')
override=$MIS_SECRET_DIR/stack.yaml
export COMPOSE_FILE="compose.yaml:$override"
printf 'services:\n' > "$override"
export IAM_ADMIN_EMAIL='' IAM_ADMIN_PASSWORD=''
for svc in bff documents reporting iam screening; do
  printf '  %s:\n    image: %s-%s\n' "$svc" "$COMPOSE_PROJECT_NAME" "$svc" >> "$override"
  if [[ $svc == bff ]]; then printf '    ports: ["127.0.0.1::8000"]\n' >> "$override"; fi
done
printf '  cabinet:\n    image: %s-bff\n' "$COMPOSE_PROJECT_NAME" >> "$override"
cleanup(){ docker compose down -v --remove-orphans; rm -rf "$MIS_SECRET_DIR"; }
trap cleanup EXIT
make migrate
docker compose build bff documents reporting iam screening
docker compose up -d --wait postgres kafka seaweedfs iam documents reporting bff cabinet screening
docker compose exec -T screening python - --disposable-test-db <infra/tests/seed-screening.py
uv run --project packages/service-runtime --locked --group test python services/documents/tests/artifact_recovery.py
