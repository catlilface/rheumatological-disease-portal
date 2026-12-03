#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${KUBECONFIG:?Set an explicit kubeconfig for the test cluster}"
case $(kubectl config current-context) in kind-*|k3d-*) ;; *) echo 'Refusing non-local cluster' >&2; exit 1;; esac
for owner in iam screening content reporting files ai bff cabinet; do
  probe=(kubectl -n rdp-mvp exec -i "deploy/$owner" --)
  if [[ $owner == reporting || $owner == bff || $owner == cabinet ]]; then
    # Reporting is a Go image. Keep the SQL test and role isolation intact
    # without installing a Python runtime into the production worker.
    pod="$owner-db-check-$$"
    patch='{"spec":{"automountServiceAccountToken":false,"volumes":[{"name":"db","secret":{"secretName":"db-app-reporting","items":[{"key":"password","path":"db-password"}]}}],"containers":[{"name":"POD","volumeMounts":[{"name":"db","mountPath":"/run/secrets","readOnly":true}]}]}}'
    patch=${patch/db-app-reporting/db-app-$owner}
    probe=(kubectl -n rdp-mvp run "$pod" --image=rdp-iam:mvp --image-pull-policy=IfNotPresent --labels=app=dbmate --env=PGHOST=postgres --restart=Never -i --rm --override-type=strategic --overrides="${patch/POD/$pod}" --command --)
  fi
  "${probe[@]}" python -c "$(<infra/k8s/check-db.py)" "$owner" < "infra/db/tests/$owner.sql"
done
