#!/usr/bin/env bash
set -euo pipefail
: "${TAG_NAME:?Usage: make test-deploy TAG_NAME=vX.Y.Z}"

# Use only release inputs: no compose.yaml, Dockerfiles, local .env or secrets.
work=$(mktemp -d)
export COMPOSE_PROJECT_NAME="deploy-test-$(openssl rand -hex 8)"
export PORTAL_HTTP_PORT=127.0.0.1:0 MIS_SECRET_DIR=.secrets
compose=(docker compose -f deploy.yml -f deploy.apparmor.yaml)
cleanup() {
    status=$?
    if [[ -f $work/deploy.yml ]]; then
        cd "$work"
        if (( status != 0 )); then "${compose[@]}" ps -a >&2 || true; fi
        "${compose[@]}" down -v --remove-orphans || status=1
    fi
    rm -rf "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
tar cf - Makefile deploy.yml deploy.apparmor.yaml infra/README.md infra/apparmor .env.example infra/db infra/k8s/kafka.env services/*/migrations | tar xf - -C "$work"
cd "$work"
# Do not propagate make command-line overrides (especially secret/project paths).
unset MAKEFLAGS MAKEOVERRIDES MFLAGS COMPOSE_PROFILES
"${compose[@]}" config --format json | jq -e --arg tag ":$TAG_NAME" '
    all(.services[]; has("build") | not) and
    ([.services[].image | select(startswith("ghcr.io/catlilface/"))] |
        length > 0 and all(.[]; endswith($tag)))' >/dev/null
# Require the registry copies even when CI has just built images locally.
"${compose[@]}" pull
make deploy-with-armor

for container in $("${compose[@]}" ps -q); do
    [[ $(docker inspect --format '{{.AppArmorProfile}}' "$container") == mis-selfhost ]]
done

diff -u <("${compose[@]}" config --services | sort) <("${compose[@]}" ps --status running --services | sort)
base="http://$("${compose[@]}" port frontend 80)"
curl -fsS --max-time 10 "$base/" -o index.html
grep -iq '<html' index.html
# Exercises nginx -> BFF -> Content -> migrated database, not just a health URL.
curl -fsS --retry 8 --retry-all-errors --retry-delay 2 --max-time 10 "$base/api/v1/knowledge-base/articles" |
    jq -e '.items == [] and .total == 0' >/dev/null
