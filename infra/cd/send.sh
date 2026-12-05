#!/usr/bin/env bash
# Actions-side sender. No secret values are printed or passed as SSH arguments.
set -euo pipefail
umask 077
script_dir=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=infra/cd/common.sh
source "$script_dir/common.sh"

: "${TAG_NAME:?Set TAG_NAME}"
: "${DEPLOY_HOST:?Set DEPLOY_HOST}"
: "${DEPLOY_USER:?Set DEPLOY_USER}"
: "${DEPLOY_PATH:?Set DEPLOY_PATH}"
: "${DEPLOY_SSH_KEY:?Set DEPLOY_SSH_KEY}"
: "${DEPLOY_KNOWN_HOSTS:?Set DEPLOY_KNOWN_HOSTS}"
: "${DEPLOY_ENV_FILE:?Set DEPLOY_ENV_FILE}"
DEPLOY_PORT=${DEPLOY_PORT:-22}
DEPLOY_PROJECT_NAME=${DEPLOY_PROJECT_NAME:-rheumatology-portal}
cd_tag "$TAG_NAME"
cd_project "$DEPLOY_PROJECT_NAME"
cd_root "$DEPLOY_PATH"
[[ "$DEPLOY_HOST" =~ ^[A-Za-z0-9][A-Za-z0-9_.:-]*$ ]] || cd_fail 'Invalid DEPLOY_HOST'
[[ "$DEPLOY_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || cd_fail 'Invalid DEPLOY_USER'
[[ "$DEPLOY_PORT" =~ ^[0-9]{1,5}$ ]] || cd_fail 'Invalid DEPLOY_PORT'
(( 10#$DEPLOY_PORT >= 1 && 10#$DEPLOY_PORT <= 65535 )) || cd_fail 'Invalid DEPLOY_PORT'

work=$(mktemp -d)
incoming=
remote() {
    local command
    printf -v command '%q ' "$@"
    ssh -F "$work/ssh_config" cd-target "$command"
}
cleanup() {
    status=$?
    trap - EXIT
    if [[ -n "$incoming" ]]; then remote rm -rf -- "$incoming" >/dev/null 2>&1 || true; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '%s\n' "$DEPLOY_SSH_KEY" > "$work/client_key"
printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$work/known_hosts"
printf '%s\n' "$DEPLOY_ENV_FILE" > "$work/.env"
unset DEPLOY_SSH_KEY DEPLOY_KNOWN_HOSTS DEPLOY_ENV_FILE
ssh-keygen -y -P '' -f "$work/client_key" >/dev/null 2>&1 || cd_fail 'DEPLOY_SSH_KEY must be an unencrypted SSH private key'
cat > "$work/ssh_config" <<EOF
Host cd-target
    HostName $DEPLOY_HOST
    User $DEPLOY_USER
    Port $DEPLOY_PORT
    IdentityFile "$work/client_key"
    UserKnownHostsFile "$work/known_hosts"
    BatchMode yes
    IdentitiesOnly yes
    StrictHostKeyChecking yes
    ConnectTimeout 10
    ServerAliveInterval 15
    ServerAliveCountMax 3
EOF

if [[ -n "${DEPLOY_BUNDLE:-}" ]]; then
    cp "$DEPLOY_BUNDLE" "$work/portal.tar.gz"
else
    : "${GH_REPO:?Set GH_REPO}"
    : "${GH_TOKEN:?Set GH_TOKEN}"
    gh release download "$TAG_NAME" --repo "$GH_REPO" \
        --pattern "portal-$TAG_NAME.tar.gz" --dir "$work"
    mv "$work/portal-$TAG_NAME.tar.gz" "$work/portal.tar.gz"
fi

files=("$work/portal.tar.gz" "$work/.env" "$script_dir/apply.sh" "$script_dir/common.sh"
       "$script_dir/prune-releases.py" "$script_dir/prune-incoming.py")
if [[ -n "${GH_TOKEN:-}" ]]; then
    : "${GHCR_USER:?Set GHCR_USER}"
    printf '%s' "$GH_TOKEN" > "$work/registry-token"
    printf '%s' "$GHCR_USER" > "$work/registry-user"
    files+=("$work/registry-token" "$work/registry-user")
fi

remote mkdir -p -m 700 -- "$DEPLOY_PATH/incoming"
candidate=$(remote mktemp -d "$DEPLOY_PATH/incoming/cd.XXXXXXXX")
[[ "$candidate" == "$DEPLOY_PATH"/incoming/cd.* &&
   "${candidate##*/}" =~ ^cd\.[A-Za-z0-9]+$ ]] || cd_fail 'Invalid incoming directory returned by server'
incoming=$candidate
scp -F "$work/ssh_config" "${files[@]}" "cd-target:$incoming/"
remote bash "$incoming/apply.sh" "$DEPLOY_PATH" "$TAG_NAME" "$DEPLOY_PROJECT_NAME" "$incoming"
