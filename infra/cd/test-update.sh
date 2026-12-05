#!/usr/bin/env bash
# Disposable real-Compose integration; --ssh also exercises the actual sender.
set -euo pipefail
cd "$(dirname "$0")/../.."
repo=$PWD
mode=${1:---ssh}
[[ "$mode" == --ssh || "$mode" == --local ]] || { echo 'Use --ssh or --local' >&2; exit 1; }
work=$(mktemp -d)
export DEPLOY_PATH="$work/target" DEPLOY_PROJECT_NAME
DEPLOY_PROJECT_NAME="cd-test-$(openssl rand -hex 6)"
export COMPOSE_PROJECT_NAME="$DEPLOY_PROJECT_NAME"
fixture="$work/fixture"
compose=(docker compose --project-name "$COMPOSE_PROJECT_NAME" -f "$fixture/deploy.yml")
cleanup() {
    status=$?
    trap - EXIT
    if (( status != 0 )); then
        # This fixture contains synthetic settings only; retain useful failure
        # diagnostics before deleting its private temporary directories.
        for log in "$DEPLOY_PATH"/releases/*/deploy.log; do
            if [[ -f "$log" ]]; then tail -n 40 "$log" >&2; fi
        done
    fi
    # -v is intentional ONLY for this newly generated disposable project.
    if [[ -f "$fixture/deploy.yml" ]]; then
        "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || status=1
    fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$fixture/infra/cd" "$fixture/infra/db" "$DEPLOY_PATH/incoming"
cp infra/cd/restart.sh infra/cd/common.sh "$fixture/infra/cd/"
cp -R infra/apparmor "$fixture/infra/"
cp Makefile "$fixture/release.mk"

cat > "$fixture/deploy.yml" <<'YAML'
x-service: &service
  image: ${TEST_IMAGE:-alpine:3.25.0}
  environment:
    REVISION: ${REVISION:-old}
  volumes: [data:/data]
  command:
    - sh
    - -ec
    - |
      trap 'printf "%s stop\n" "$$REVISION" >> /data/events; exit 0' TERM INT
      printf '%s start\n' "$$REVISION" >> /data/events
      touch /tmp/ready
      while :; do sleep 1 & wait $$! || true; done
  healthcheck:
    test: [CMD, test, -f, /tmp/ready]
    interval: 1s
    timeout: 1s
    retries: 10
services:
  one: *service
  two: *service
volumes:
  data:
YAML
cat > "$fixture/deploy.apparmor.yaml" <<'YAML'
services:
  one: &armor
    security_opt: [apparmor=mis-selfhost]
  two: *armor
YAML
cat > "$fixture/Makefile" <<'MAKE'
deploy-with-armor:
	$(MAKE) -f release.mk deploy-with-armor
prepare:
	@mkdir -p "$$MIS_SECRET_DIR"
	@test -f "$$MIS_SECRET_DIR/test-key" || printf stable-key > "$$MIS_SECRET_DIR/test-key"
deploy: prepare
	$(COMPOSE) up -d --no-build --wait --wait-timeout 60
MAKE
cat > "$fixture/infra/db/migrate.sh" <<'SH'
#!/bin/sh
set -eu
[ "$1" = --pull ]
exec docker pull alpine:3.25.0
SH
export DEPLOY_BUNDLE="$work/bundle.tar.gz"
tar czf "$DEPLOY_BUNDLE" -C "$fixture" .
export GH_TOKEN='' GHCR_USER=''
if [[ "$mode" == --ssh ]]; then
    : "${CD_TEST_SSH_KEY_PATH:?Set CD_TEST_SSH_KEY_PATH}"
    : "${CD_TEST_KNOWN_HOSTS_PATH:?Set CD_TEST_KNOWN_HOSTS_PATH}"
    export DEPLOY_HOST=127.0.0.1 DEPLOY_PORT="${CD_TEST_SSH_PORT:-22}" DEPLOY_USER
    DEPLOY_USER=$(id -un)
    export DEPLOY_SSH_KEY DEPLOY_KNOWN_HOSTS
    DEPLOY_SSH_KEY=$(cat "$CD_TEST_SSH_KEY_PATH")
    DEPLOY_KNOWN_HOSTS=$(cat "$CD_TEST_KNOWN_HOSTS_PATH")
fi
deliver() {
    if [[ "$mode" == --ssh ]]; then
        bash "$repo/infra/cd/send.sh"
    else
        local incoming
        incoming=$(mktemp -d "$DEPLOY_PATH/incoming/cd.XXXXXXXX")
        cp "$DEPLOY_BUNDLE" "$incoming/portal.tar.gz"
        printf '%s\n' "$DEPLOY_ENV_FILE" > "$incoming/.env"
        bash "$repo/infra/cd/apply.sh" "$DEPLOY_PATH" "$TAG_NAME" "$DEPLOY_PROJECT_NAME" "$incoming"
    fi
}

export TAG_NAME=v0.0.1 DEPLOY_ENV_FILE='REVISION=old'
deliver
"${compose[@]}" exec -T one sh -ec 'printf persistent-data > /data/sentinel'
key_before=$(cat "$DEPLOY_PATH/shared/secrets/test-key")

export TAG_NAME=v0.0.2 DEPLOY_ENV_FILE='REVISION=new'
# Change the configuration too: old service "two" is now an orphan and must be
# stopped before either replacement starts.
python3 - "$fixture/deploy.yml" "$fixture/deploy.apparmor.yaml" <<'PY'
import sys
from pathlib import Path
for path in map(Path, sys.argv[1:]):
    path.write_text(path.read_text().replace("  two:", "  replacement:"))
PY
tar czf "$DEPLOY_BUNDLE" -C "$fixture" .
deliver
"${compose[@]}" exec -T one cat /data/events > "$work/events"
python3 - "$work/events" <<'PY'
import sys
from pathlib import Path
events = Path(sys.argv[1]).read_text().splitlines()
stops = [i for i, event in enumerate(events) if event == "old stop"]
starts = [i for i, event in enumerate(events) if event == "new start"]
assert len(stops) == len(starts) == 2, events
assert max(stops) < min(starts), events
print("OK: both old containers stopped before either new container started")
PY
[[ $("${compose[@]}" exec -T one cat /data/sentinel) == persistent-data ]]
[[ $(cat "$DEPLOY_PATH/shared/secrets/test-key") == "$key_before" ]]
echo 'OK: volume data and persistent keys survived the update'

before=$("${compose[@]}" ps -q | sort)
previous=$(readlink "$DEPLOY_PATH/current")
# Age out the current directory and add obsolete attempts. Retention must keep
# the running release even when it is outside the five most recent attempts.
python3 - "$DEPLOY_PATH" <<'PY'
import os
import sys
from pathlib import Path
root = Path(sys.argv[1])
os.utime((root / "current").resolve(), (1, 1))
for index in range(8):
    attempt = root / "releases" / f"v0.0.1.obsolete{index}"
    attempt.mkdir()
    (attempt / ".env").write_text("SYNTHETIC_OLD_SECRET=old")
    os.utime(attempt, (100 + index, 100 + index))
PY
export TAG_NAME=v0.0.3
export DEPLOY_ENV_FILE
DEPLOY_ENV_FILE="TEST_IMAGE=alpine:cd-missing-$(openssl rand -hex 12)"
if deliver > "$work/failed-pull.log" 2>&1; then
    echo 'FAIL: nonexistent image was accepted' >&2
    exit 1
fi
[[ $("${compose[@]}" ps -q | sort) == "$before" ]]
[[ $(readlink "$DEPLOY_PATH/current") == "$previous" ]]
[[ $("${compose[@]}" exec -T one cat /data/sentinel) == persistent-data ]]
[[ -z $(find "$DEPLOY_PATH/incoming" -mindepth 1 -maxdepth 1 -print) ]]
echo 'OK: failed image download kept the running version and cleaned incoming files'
[[ ! -e "$DEPLOY_PATH/releases/v0.0.1.obsolete0" ]]
[[ -f "$previous/.env" ]]
[[ $(find "$DEPLOY_PATH/releases" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ') == 6 ]]
echo 'OK: failed attempt pruned obsolete releases and preserved the current release'
