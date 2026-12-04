"""Deployment barriers, with a kubectl fake and no access to a cluster."""
import json
import io
from itertools import count
import subprocess
import unittest
from unittest.mock import Mock, patch

from infra.k8s.rollout import DEPLOY_RUN, deploy_in_order, main


def workload(name, kind='Deployment'):
    return {'apiVersion': 'apps/v1', 'kind': kind, 'metadata': {'name': name},
            'spec': {'selector': {'matchLabels': {'app': name}},
                     'template': {'metadata': {'labels': {'app': name}},
                                  'spec': {'containers': [{'name': name, 'image': 'fixture:mvp'}]}}}}


class Kubectl:
    def __init__(self, fail=None, terminating=None):
        self.fail = fail
        self.terminating = terminating or {}
        self.events = []
        self.applied = []

    def __call__(self, command, **kwargs):
        args = command[command.index('-n') + 2:]
        if args[:2] == ['apply', '-f']:
            for resource in json.loads(kwargs['input'])['items']:
                self.applied.append(resource)
                action = 'apply' if resource['kind'] in ('Deployment', 'StatefulSet', 'DaemonSet') else 'resource'
                self.events.append((action, resource['metadata']['name']))
        elif args[:2] == ['rollout', 'status']:
            name = args[2].split('/')[1]
            self.events.append(('ready', name))
            if self.fail == name:
                raise subprocess.CalledProcessError(1, command)
        elif args[:2] == ['get', 'pods']:
            name = args[args.index('-l') + 1].split('=')[1]
            pending = self.terminating.get(name, 0)
            self.events.append(('drain', name, pending))
            if pending:
                self.terminating[name] = pending - 1
            pods = [{'metadata': {'name': name + '-old', 'deletionTimestamp': '2026-01-01T00:00:00Z'}}] if pending else []
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps({'items': pods}))
        else:
            raise AssertionError(command)
        return subprocess.CompletedProcess(command, 0, stdout='')


class Rollout(unittest.TestCase):
    def manifest(self):
        # Deliberately mix order and include the generated Kafka ConfigMap.
        return {'apiVersion': 'v1', 'kind': 'List', 'items': [
            workload('bff'), workload('cabinet'), workload('iam'), workload('screening'),
            workload('kafka', 'StatefulSet'), workload('postgres', 'StatefulSet'), workload('content-cache'),
            {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'kafka-config-generated'}, 'data': {'fixture': 'value'}},
            {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'bff'}},
        ]}

    def test_consumers_and_iam_complete_before_bff_deployment(self):
        kubectl = Kubectl()
        deploy_in_order(self.manifest(), 'kind-test', run=kubectl, sleep=Mock())
        events = kubectl.events
        bff_apply = [i for i, event in enumerate(events) if event == ('apply', 'bff')][-1]
        self.assertLess(events.index(('ready', 'kafka')), events.index(('apply', 'iam')))
        self.assertLess(events.index(('ready', 'iam')), events.index(('apply', 'cabinet')))
        self.assertLess(events.index(('ready', 'cabinet')), bff_apply)
        self.assertLess(events.index(('ready', 'screening')), bff_apply)
        self.assertLess(events.index(('resource', 'kafka-config-generated')), events.index(('ready', 'kafka')))
        self.assertEqual(events.count(('ready', 'bff')), 1)

    def test_failed_dependency_never_exposes_new_bff(self):
        for dependency in ('kafka', 'iam', 'cabinet', 'screening'):
            with self.subTest(dependency=dependency):
                kubectl = Kubectl(fail=dependency)
                with self.assertRaises(subprocess.CalledProcessError):
                    deploy_in_order(self.manifest(), 'kind-test', run=kubectl, sleep=Mock())
                self.assertNotIn(('ready', 'bff'), kubectl.events)
                self.assertNotIn(('apply', 'bff'), kubectl.events)

    def test_ready_but_terminating_old_pods_are_drained_before_next_phase(self):
        kubectl = Kubectl(terminating={'iam': 1, 'cabinet': 2})
        sleep = Mock()
        deploy_in_order(self.manifest(), 'kind-test', run=kubectl, sleep=sleep)
        events = kubectl.events
        self.assertLess(events.index(('drain', 'iam', 0)), events.index(('apply', 'cabinet')))
        bff_apply = [i for i, event in enumerate(events) if event == ('apply', 'bff')][-1]
        self.assertLess(events.index(('drain', 'cabinet', 0)), bff_apply)
        self.assertEqual(sleep.call_count, 3)

    def test_stuck_old_consumer_blocks_bff(self):
        kubectl = Kubectl(terminating={'cabinet': 100})
        clock = Mock(side_effect=count(0, 301))
        with self.assertRaises(TimeoutError):
            deploy_in_order(self.manifest(), 'kind-test', run=kubectl, clock=clock, sleep=Mock())
        self.assertNotIn(('apply', 'bff'), kubectl.events)

    def test_missing_consumer_is_rejected_before_any_mutation(self):
        manifest = self.manifest()
        manifest['items'] = [r for r in manifest['items'] if r['metadata']['name'] != 'cabinet']
        kubectl = Kubectl()
        with self.assertRaises(ValueError):
            deploy_in_order(manifest, 'kind-test', run=kubectl)
        self.assertEqual(kubectl.events, [])

    def test_nonlocal_context_is_rejected_before_any_mutation(self):
        kubectl = Kubectl()
        with self.assertRaises(ValueError):
            deploy_in_order(self.manifest(), 'production', run=kubectl)
        self.assertEqual(kubectl.events, [])

    def test_mutable_image_tags_get_a_fresh_rollout_without_changing_rendered_input(self):
        manifest = self.manifest()
        original = json.dumps(manifest, sort_keys=True)
        first, second = Kubectl(), Kubectl()
        deploy_in_order(manifest, 'kind-test', run=first)
        deploy_in_order(manifest, 'kind-test', run=second)
        runs = []
        for kubectl in (first, second):
            tokens = []
            for resource in kubectl.applied:
                if resource['metadata']['name'] in ('iam', 'cabinet', 'screening', 'bff') and resource['kind'] == 'Deployment':
                    tokens.append(resource['spec']['template']['metadata']['annotations'][DEPLOY_RUN])
            self.assertEqual(len(tokens), 4)
            self.assertEqual(len(set(tokens)), 1)
            runs.append(tokens[0])
        self.assertNotEqual(*runs)
        self.assertEqual(json.dumps(manifest, sort_keys=True), original)

    def test_cli_accepts_the_kubectl_create_json_object_stream(self):
        kubectl = Kubectl()
        rendered = '\n'.join(json.dumps(r) for r in self.manifest()['items'])
        with patch('sys.argv', ['rollout.py', 'kind-test']), patch('sys.stdin', io.StringIO(rendered)), \
                patch('infra.k8s.rollout.subprocess.run', kubectl):
            main()
        self.assertIn(('ready', 'bff'), kubectl.events)

    def test_invalid_rendered_output_cannot_apply_a_valid_prefix(self):
        kubectl = Kubectl()
        rendered = json.dumps(self.manifest()) + '\nBROKEN'
        with patch('sys.argv', ['rollout.py', 'kind-test']), patch('sys.stdin', io.StringIO(rendered)), \
                patch('infra.k8s.rollout.subprocess.run', kubectl), self.assertRaises(SystemExit):
            main()
        self.assertEqual(kubectl.events, [])


if __name__ == '__main__':
    unittest.main()
