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
for svc in bff documents reporting iam; do
  printf '  %s:\n    image: %s-%s\n' "$svc" "$COMPOSE_PROJECT_NAME" "$svc" >> "$override"
  if [[ $svc == bff ]]; then printf '    ports: ["127.0.0.1::8000"]\n' >> "$override"; fi
done
cleanup(){ docker compose down -v --remove-orphans; rm -rf "$MIS_SECRET_DIR"; }
trap cleanup EXIT
make migrate
docker compose up --build -d --wait postgres kafka seaweedfs iam documents reporting bff
uv run --with pypdf python services/documents/tests/artifact_recovery.py
