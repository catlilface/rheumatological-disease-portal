#!/usr/bin/env bash
# Check the merged configs, including tools profiles, without starting containers.
set -euo pipefail
cd "$(dirname "$0")/../.."

check() {
  local ports
  ports=$(TAG_NAME=port-check docker compose --env-file .env.example --profile '*' "$@" config --format json | python3 -c '
import json,sys
stack = json.load(sys.stdin)
services = stack["services"]
assert stack["networks"]["content-cache"]["internal"]
assert set(services["content-cache"]["networks"]) == {"content-cache"}
assert {s for s,c in services.items() if "content-cache" in c["networks"]} == {"content", "content-cache"}
assert services["content"]["environment"]["CONTENT_PUBLIC_CACHE_HOST"] == "content-cache"
for name,config in services.items():
    if config.get("network_mode")=="host": print(name+" uses host networking")
    for port in config.get("ports",[]):
        print("{} {}:{}/{}".format(name,port["published"],port["target"],port["protocol"]))
')
  if [[ $ports != 'frontend 8080:80/tcp' ]]; then
    printf 'Unexpected host exposure (%s):\n%s\n' "$*" "$ports" >&2
    return 1
  fi
}

check -f compose.yaml
check -f compose.yaml -f infra/bff-delivery.compose.yaml
check -f compose.yaml -f infra/content-delivery.compose.yaml
check -f deploy.yml
