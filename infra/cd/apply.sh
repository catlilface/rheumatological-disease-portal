#!/usr/bin/env bash
# SSH-side receiver. All mutable state belongs to this deployment root.
set -euo pipefail
umask 077
script_dir=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=infra/cd/common.sh
source "$script_dir/common.sh"

root=${1:?Deployment root required}
tag=${2:?Release tag required}
project=${3:?Compose project required}
incoming=${4:?Incoming directory required}
cd_root "$root"
[[ "$incoming" == "$root"/incoming/cd.* &&
   "${incoming##*/}" =~ ^cd\.[A-Za-z0-9]+$ && -d "$incoming" && ! -L "$incoming" ]] || cd_fail 'Invalid incoming directory'

registry_dir=
release=
cleanup() {
    status=$?
    trap - EXIT
    # A release is created only after acquiring deploy.lock. Keep that lock
    # through pruning, including on failure, and preserve the deployment result.
    if [[ -n "$release" ]]; then
        if ! python3 "$script_dir/prune-releases.py" "$root" "$release"; then
            echo 'Release cleanup skipped or incomplete; inspect Docker access and release permissions' >&2
        fi
    fi
    rm -rf -- "$incoming"
    if [[ -n "$registry_dir" ]]; then rm -rf -- "$registry_dir"; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cd_tag "$tag"
cd_project "$project"

mkdir -p "$root/releases" "$root/shared"
[[ ! -e "$root/current" || -L "$root/current" ]] || cd_fail 'current must be a symlink'
exec 9>"$root/deploy.lock"
# flock locks the shared open file description, inherited by this Python child.
# Descriptor 9 stays open in Bash until deployment ends, including on macOS.
if ! python3 -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(1)'; then
    cd_fail 'Another deployment is already running'
fi

if [[ -f "$root/project-name" ]]; then
    [[ $(cat "$root/project-name") == "$project" ]] || cd_fail 'Compose project cannot change for an existing deployment root'
fi
python3 - "$root" "$tag" <<'PY'
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
current = root / "current"
if current.exists():
    marker = current / ".cd-tag"
    if not marker.is_file():
        raise SystemExit("Current release identity is missing")
    previous = tuple(map(int, marker.read_text().strip().removeprefix("v").split(".")))
    requested = tuple(map(int, sys.argv[2][1:].split(".")))
    if requested < previous:
        raise SystemExit("An older release cannot replace the current release")
    manifest = root / "shared/secret-files.json"
    if not manifest.is_file():
        raise SystemExit("Persistent secrets manifest is missing")
    for name in json.loads(manifest.read_text()):
        if not (root / "shared/secrets" / name).is_file():
            raise SystemExit("Persistent secrets are missing; restore them before deployment")
PY

if ! python3 "$script_dir/prune-incoming.py" "$root" "$incoming"; then
    echo 'Incoming cleanup skipped or incomplete; inspect upload directory permissions' >&2
fi

release=$(mktemp -d "$root/releases/$tag.XXXXXXXX")
python3 - "$incoming/portal.tar.gz" "$release" <<'PY'
import shutil
import sys
import tarfile
from pathlib import Path, PurePosixPath

with tarfile.open(sys.argv[1], "r:gz") as archive:
    members = archive.getmembers()
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
            raise SystemExit("Unsafe release archive member")
    for member in members:
        target = Path(sys.argv[2]) / member.name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        if member.isdir():
            target.mkdir(exist_ok=True, mode=0o755)
        else:
            with archive.extractfile(member) as source, target.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
PY
[[ -f "$release/infra/cd/restart.sh" && -f "$incoming/.env" ]] || cd_fail 'Incomplete deployment bundle'
install -m 600 "$incoming/.env" "$release/.env"
printf '%s\n' "$tag" > "$release/.cd-tag"
# Bind before any Docker operations, also covering a failed first startup.
printf '%s\n' "$project" > "$root/project-name"

if [[ -f "$incoming/registry-token" ]]; then
    [[ -s "$incoming/registry-user" && -s "$incoming/registry-token" ]] || cd_fail 'Registry credentials required'
    original_docker_config=${DOCKER_CONFIG:-"$HOME/.docker"}
    registry_dir=$(mktemp -d "$root/registry.XXXXXXXX")
    export DOCKER_CONFIG="$registry_dir"
    # Avoid docker login: it may auto-select a persistent credential helper.
    # An explicit auth entry keeps credentials solely in this private directory;
    # the pre-shutdown image pulls validate access to the registry.
    python3 - "$incoming" "$registry_dir/config.json" "$original_docker_config" <<'PY'
import base64
import json
import sys
from pathlib import Path
incoming = Path(sys.argv[1])
original = Path(sys.argv[3]).resolve()
try:
    original_config = json.loads((original / "config.json").read_text())
except FileNotFoundError:
    original_config = {}
extra_dirs = original_config.get("cliPluginsExtraDirs") or []
if not isinstance(extra_dirs, list) or any(not isinstance(path, str) for path in extra_dirs):
    raise SystemExit("Invalid Docker plugin directories")
credential = (incoming / "registry-user").read_text() + ":" + (incoming / "registry-token").read_text()
auth = base64.b64encode(credential.encode()).decode()
# Keep the original plugin search order, followed by Docker's system defaults.
# Carry only discovery paths and daemon selection, never persistent registry
# credentials or credential helpers.
config = {"auths": {"ghcr.io": {"auth": auth}},
          "cliPluginsExtraDirs": [*extra_dirs, str(original / "cli-plugins")]}
if "currentContext" in original_config:
    config["currentContext"] = original_config["currentContext"]
# Keep metadata and TLS material available for both currentContext and an
# explicit DOCKER_CONTEXT override, without duplicating context private keys.
# Cleanup unlinks this reference; it does not remove the original context store.
contexts = original / "contexts"
if contexts.is_dir():
    (Path(sys.argv[2]).parent / "contexts").symlink_to(contexts, target_is_directory=True)
Path(sys.argv[2]).write_text(json.dumps(config))
PY
fi

export TAG_NAME="$tag" COMPOSE_PROJECT_NAME="$project"
export DEPLOY_DIR="$release" MIS_SECRET_DIR="$root/shared/secrets"
bash "$release/infra/cd/restart.sh"

python3 - "$root/shared" <<'PY'
import json
import os
import sys
from pathlib import Path
shared = Path(sys.argv[1])
secrets = shared / "secrets"
files = sorted(str(path.relative_to(secrets)) for path in secrets.rglob("*") if path.is_file())
temporary = shared / "secret-files.json.next"
temporary.write_text(json.dumps(files))
os.replace(temporary, shared / "secret-files.json")
PY

python3 - "$release" "$root/current" <<'PY'
import os
import sys
temporary = sys.argv[2] + ".next"
try:
    os.unlink(temporary)
except FileNotFoundError:
    pass
os.symlink(sys.argv[1], temporary)
os.replace(temporary, sys.argv[2])
PY
echo "Current release: $tag"
