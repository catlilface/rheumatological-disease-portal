#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/bin" "$work/release" "$work/secrets"
mkdir -p "$work/release/infra/db"
cp infra/db/migrate.sh "$work/release/infra/db/migrate.sh"
touch "$work/release/.env"
touch "$work/release/deploy.yml" "$work/release/deploy.apparmor.yaml"
mkdir -p "$work/release/infra/apparmor"
touch "$work/release/infra/apparmor/mis-selfhost"
touch "$work/release/Makefile"

export CD_TEST_EVENTS="$work/events"
export CD_TEST_FAIL_PULL=0
export CD_TEST_FAIL_CONFIG=0 CD_TEST_FAIL_STOP=0 CD_TEST_FAIL_START=0
touch "$CD_TEST_EVENTS"

cat > "$work/bin/docker" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail

case "$1" in
    ps) printf '%s\n' "${CD_TEST_PG_CONTAINER:-}"; exit 0 ;;
    exec) printf '%s\n' "${CD_TEST_PG_MAJOR:?}"; exit 0 ;;
    image) [[ ${!#} == postgres-target ]] || exit 1; printf 'PG_MAJOR=19\n'; exit 0 ;;
esac
for arg; do
    case "$arg" in
        pull)
            echo pull >> "$CD_TEST_EVENTS"
            if [[ "$CD_TEST_FAIL_PULL" == 1 ]]; then
                echo "Simulated image download failure" >&2
                exit 42
            fi
            ;;
        down|stop)
            echo stop >> "$CD_TEST_EVENTS"
            [[ "$CD_TEST_FAIL_STOP" == 0 ]] || exit 43
            ;;
        config)
            [[ "$CD_TEST_FAIL_CONFIG" == 0 ]] || exit 44
            if [[ $* == *'config --images postgres' ]]; then printf 'postgres-target\n'; fi
            ;;
        -v|--volumes)
            echo "Volume deletion is forbidden during deployment" >&2
            exit 90
            ;;
    esac
done
MOCK

cat > "$work/bin/make" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail

for arg; do
    if [[ "$arg" == deploy ]]; then exit 46; fi
    if [[ "$arg" == deploy-with-armor ]]; then
        echo start >> "$CD_TEST_EVENTS"
        [[ "$CD_TEST_FAIL_START" == 0 ]] || exit 45
    fi
done
MOCK

chmod +x "$work/bin/docker" "$work/bin/make"

export PATH="$work/bin:$PATH"
export TAG_NAME=v1.6.2
export DEPLOY_DIR="$work/release"
export MIS_SECRET_DIR="$work/secrets"
export COMPOSE_PROJECT_NAME=cd-test

# Successful update must download, stop, then start.
if ! bash infra/cd/restart.sh > "$work/output" 2>&1; then
    cat "$work/output" >&2
    echo "FAIL: deployment did not complete" >&2
    exit 1
fi

python3 - "$CD_TEST_EVENTS" <<'PY'
import sys
from pathlib import Path

events = Path(sys.argv[1]).read_text().splitlines()
assert all(event in events for event in ("pull", "stop", "start")), events

last_pull = max(i for i, event in enumerate(events) if event == "pull")
first_stop = events.index("stop")
first_start = events.index("start")

assert last_pull < first_stop < first_start, events
print("OK: download -> stop -> start")
PY

# An unattended major upgrade must not stop a running PostgreSQL 18 cluster.
: > "$CD_TEST_EVENTS"
if CD_TEST_PG_CONTAINER=pg CD_TEST_PG_MAJOR=18 bash infra/cd/restart.sh > "$work/output" 2>&1; then
    echo 'FAIL: PostgreSQL major upgrade accepted without migration' >&2; exit 1
fi
grep -q 'PostgreSQL' "$work/output"
if grep -qx stop "$CD_TEST_EVENTS"; then echo 'FAIL: old database stopped' >&2; exit 1; fi
CD_TEST_PG_CONTAINER=pg CD_TEST_PG_MAJOR=19 bash infra/cd/restart.sh > "$work/output" 2>&1
echo 'OK: only matching PostgreSQL major can be restarted unattended'

# A download error must leave the old version running.
: > "$CD_TEST_EVENTS"
export CD_TEST_FAIL_PULL=1

if bash infra/cd/restart.sh > "$work/output" 2>&1; then
    echo "FAIL: download failure was reported as success" >&2
    exit 1
fi

python3 - "$CD_TEST_EVENTS" <<'PY'
import sys
from pathlib import Path

events = Path(sys.argv[1]).read_text().splitlines()
assert "pull" in events, events
assert "stop" not in events, events
assert "start" not in events, events
print("OK: download failure prevents shutdown")
PY

export CD_TEST_FAIL_PULL=0
for failure in CONFIG STOP START; do
    : > "$CD_TEST_EVENTS"
    export "CD_TEST_FAIL_$failure=1"
    if bash infra/cd/restart.sh > "$work/output" 2>&1; then
        echo "FAIL: $failure failure was reported as success" >&2
        exit 1
    fi
    python3 - "$failure" "$CD_TEST_EVENTS" <<'PY'
import sys
from pathlib import Path
failure, path = sys.argv[1:]
events = Path(path).read_text().splitlines()
if failure == "CONFIG":
    assert not events, events
elif failure == "STOP":
    assert "stop" in events and "start" not in events, events
else:
    assert "start" in events, events
print(f"OK: {failure.lower()} failure stops deployment")
PY
    export "CD_TEST_FAIL_$failure=0"
done

: > "$CD_TEST_EVENTS"
if TAG_NAME='latest; echo unsafe' bash infra/cd/restart.sh > "$work/output" 2>&1; then
    echo 'FAIL: invalid release tag accepted' >&2
    exit 1
fi
[[ ! -s "$CD_TEST_EVENTS" ]] || { echo 'FAIL: commands ran for invalid tag' >&2; exit 1; }
echo 'OK: invalid tag rejected before Docker commands'

for setting in 'COMPOSE_PROFILES: legacy' 'DOCKER_HOST: tcp://wrong:2375' 'COMPOSE_FILE=other.yml'; do
    : > "$CD_TEST_EVENTS"
    printf '%s\n' "$setting" > "$work/release/.env"
    if bash infra/cd/restart.sh > "$work/output" 2>&1; then
        echo 'FAIL: reserved .env setting accepted' >&2
        exit 1
    fi
    [[ ! -s "$CD_TEST_EVENTS" ]] || { echo 'FAIL: commands ran for reserved setting' >&2; exit 1; }
done
: > "$work/release/.env"
echo 'OK: reserved settings rejected for both dotenv separators'
