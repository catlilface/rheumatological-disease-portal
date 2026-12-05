"""Apply rendered Kustomize objects, keeping producers behind their consumers."""
import argparse
from copy import deepcopy
import json
import subprocess
import sys
import time
from uuid import uuid4

WORKLOADS = {'Deployment', 'StatefulSet', 'DaemonSet'}
INFRASTRUCTURE = {'postgres', 'kafka', 'qdrant', 'seaweedfs', 'content-cache'}
DEPLOY_RUN = 'rheuma.local/deploy-run'


def read_manifest(stream):
    # kubectl create -o json prints each object separately, not one JSON List.
    # Parse the complete output before any application resource is changed.
    encoded = stream.read()
    decoder = json.JSONDecoder()
    items, offset = [], 0
    while offset < len(encoded):
        if encoded[offset].isspace():
            offset += 1
            continue
        resource, offset = decoder.raw_decode(encoded, offset)
        if not isinstance(resource, dict):
            raise ValueError('Expected Kubernetes objects')
        if resource.get('kind') == 'List':
            if not isinstance(resource.get('items'), list):
                raise ValueError('Expected a Kubernetes List with items')
            items.extend(resource['items'])
        else:
            items.append(resource)
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def deploy_in_order(manifest, context, *, run=None, clock=time.monotonic, sleep=time.sleep):
    if not context.startswith(('kind-', 'k3d-')):
        raise ValueError(f'Refusing non-local context: {context}')
    if manifest.get('kind') != 'List' or not isinstance(manifest.get('items'), list):
        raise ValueError('Expected a rendered Kubernetes List')
    manifest = deepcopy(manifest)
    run = run or subprocess.run
    kubectl = ['kubectl', '--context', context, '-n', 'rdp-mvp']
    stages = {name: [] for name in ('infrastructure', 'iam', 'consumers', 'bff')}
    workloads = [r for r in manifest['items'] if r['kind'] in WORKLOADS]
    for required in ('iam', 'cabinet', 'bff'):
        if sum(r['metadata']['name'] == required for r in workloads) != 1:
            raise ValueError(f'Expected exactly one {required} workload')
    # Validate all selectors before applying anything; they also identify old
    # terminating pods that rollout status can stop counting before deletion.
    for resource in workloads:
        selector = resource['spec'].get('selector', {})
        if not selector.get('matchLabels') or selector.get('matchExpressions'):
            raise ValueError(f"Unsupported pod selector for {resource['metadata']['name']}")
    deploy_run = str(uuid4())
    for resource in manifest['items']:
        name = resource['metadata']['name']
        if resource['kind'] not in WORKLOADS or name in INFRASTRUCTURE:
            stage = 'infrastructure'
        elif name in ('iam', 'bff'):
            stage = name
        else:
            stage = 'consumers'
        if resource['kind'] in WORKLOADS and stage != 'infrastructure':
            # Local images use mutable :mvp tags. A no-op apply must not leave
            # the previous binaries running while a later stage gets new code.
            template = resource['spec']['template'].setdefault('metadata', {})
            template.setdefault('annotations', {})[DEPLOY_RUN] = deploy_run
        stages[stage].append(resource)

    for resources in stages.values():
        if not resources:
            continue
        run([*kubectl, 'apply', '-f', '-'], check=True, text=True,
            input=json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': resources}))
        for resource in resources:
            if resource['kind'] not in WORKLOADS:
                continue
            name = resource['metadata']['name']
            run([*kubectl, 'rollout', 'status', f"{resource['kind'].lower()}/{name}", '--timeout=300s'],
                check=True)
            labels = resource['spec']['selector']['matchLabels']
            selector = ','.join(f'{key}={value}' for key, value in sorted(labels.items()))
            deadline = clock() + 300
            while True:
                result = run([*kubectl, 'get', 'pods', '-l', selector, '-o', 'json'],
                             check=True, text=True, capture_output=True)
                pods = json.loads(result.stdout)['items']
                terminating = [p['metadata']['name'] for p in pods if p['metadata'].get('deletionTimestamp')]
                if not terminating:
                    break
                if clock() >= deadline:
                    raise TimeoutError(f'Old pods still terminating for {name}: {", ".join(terminating)}')
                sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('context', help='Explicit kind-* or k3d-* context')
    args = parser.parse_args()
    try:
        deploy_in_order(read_manifest(sys.stdin), args.context)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None
    except (ValueError, TimeoutError) as error:
        raise SystemExit(str(error)) from None


if __name__ == '__main__':
    main()
