"""Command authentication keys are persistent and confined to their two users."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / 'infra/db/prepare-command-auth.sh'


class CommandKeyPreparation(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix='mis34-command-key-')
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.secret_dir = self.folder / 'private-secrets'
        self.key = self.secret_dir / 'content-command-key'

    def prepare(self):
        return subprocess.run(['sh', str(HELPER)], cwd=self.folder,
                              env={**os.environ, 'MIS_SECRET_DIR': str(self.secret_dir)},
                              capture_output=True, text=True)

    def provision(self):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.key.read_bytes()

    def test_random_canonical_key_is_readable_by_container_uid_and_preserved(self):
        first = self.provision()
        self.assertRegex(first, rb'\A[0-9a-f]{64}\n\Z')
        self.assertEqual(len(bytes.fromhex(first.decode('ascii'))), 32)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o444)
        self.assertEqual(self.secret_dir.stat().st_mode & 0o777, 0o700)
        inode = self.key.stat().st_ino
        self.assertEqual(first, self.provision())
        self.assertEqual(inode, self.key.stat().st_ino)
        self.secret_dir = self.folder / 'other-private-secrets'
        self.key = self.secret_dir / 'content-command-key'
        self.assertNotEqual(first, self.provision())

    def test_invalid_existing_key_is_never_replaced(self):
        self.secret_dir.mkdir(mode=0o700)
        for invalid in (b'', b'x' * 64 + b'\n', b'A' * 64 + b'\n', b'0' * 64,
                        b'0' * 64 + b'\r\n', b'0' * 64 + b'\n\n', b'0' * 62 + b'\n',
                        b'0' * 64 + b'\x00'):
            with self.subTest(length=len(invalid)):
                self.key.write_bytes(invalid)
                result = self.prepare()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.key.read_bytes(), invalid)

    def test_existing_valid_upgrade_key_is_adopted_without_rotation(self):
        self.secret_dir.mkdir(mode=0o700)
        original = b'12' * 32 + b'\n'
        self.key.write_bytes(original)
        self.assertEqual(self.provision(), original)
        self.key.unlink()
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertFalse(self.key.exists())

    def test_deleted_or_partial_key_is_rejected_without_regeneration(self):
        self.provision()
        self.key.unlink()
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertFalse(self.key.exists())
        self.key.write_bytes(b'partial')
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertEqual(self.key.read_bytes(), b'partial')

    def test_symlink_key_is_rejected_without_touching_target(self):
        self.secret_dir.mkdir(mode=0o700)
        target = self.folder / 'target'
        original = b'34' * 32 + b'\n'
        target.write_bytes(original)
        self.key.symlink_to(target)
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertTrue(self.key.is_symlink())
        self.assertEqual(target.read_bytes(), original)

    @unittest.skipIf(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
                     'Host permission denial requires a non-root POSIX user')
    def test_unreadable_key_is_rejected_without_replacement(self):
        self.provision()
        self.key.chmod(0o000)
        try:
            self.assertNotEqual(self.prepare().returncode, 0)
            self.assertEqual(self.key.stat().st_mode & 0o777, 0)
        finally:
            self.key.chmod(0o600)

    def test_failed_first_generation_is_not_silently_retried(self):
        binaries = self.folder / 'bin'
        binaries.mkdir()
        broken = binaries / 'openssl'
        broken.write_text('#!/bin/sh\nprintf partial\nexit 1\n', encoding='ascii')
        broken.chmod(0o700)
        result = subprocess.run(['sh', str(HELPER)], cwd=self.folder, capture_output=True,
                                env={**os.environ, 'MIS_SECRET_DIR': str(self.secret_dir),
                                     'PATH': str(binaries) + os.pathsep + os.environ['PATH']})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.key.exists())
        self.assertNotEqual(self.prepare().returncode, 0)
        self.assertFalse(self.key.exists())

    def test_main_prepare_provisions_key_in_synthetic_workspace(self):
        scripts = self.folder / 'infra/db'
        scripts.mkdir(parents=True)
        for name in ('prepare.sh', 'openssl3.sh', 'prepare-command-auth.sh', 'prepare-content-tls.sh', 'prepare-ai-tls.sh', 'prepare-iam.sh', 'prepare-artifact-signing.sh'):
            shutil.copyfile(ROOT / 'infra/db' / name, scripts / name)
        (self.folder / '.env.example').write_text('SYNTHETIC=true\n', encoding='ascii')
        result = subprocess.run(['sh', 'infra/db/prepare.sh'], cwd=self.folder,
                                env={**os.environ, 'MIS_SECRET_DIR': str(self.secret_dir)},
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(self.key.read_bytes(), rb'\A[0-9a-f]{64}\n\Z')


class CommandKeyMounts(unittest.TestCase):
    @unittest.skipUnless(shutil.which('docker'), 'Docker Compose is needed to parse merged configs')
    def test_parsed_compose_and_compatibility_mount_only_bff_and_content(self):
        with TemporaryDirectory(prefix='mis34-command-config-') as temporary:
            env_file = Path(temporary) / 'synthetic.env'
            env_file.write_text('TAG_NAME=test\n', encoding='ascii')
            for base in ('compose.yaml', 'deploy.yml'):
                for overlay in (None, 'infra/content-delivery.compose.yaml', 'infra/bff-delivery.compose.yaml'):
                    with self.subTest(base=base, overlay=overlay):
                        command = ['docker', 'compose', '--env-file', str(env_file), '-f', base]
                        if overlay:
                            command += ['-f', overlay]
                        command += ['config', '--format', 'json']
                        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                                env={**os.environ, 'MIS_SECRET_DIR': temporary, 'TAG_NAME': 'test'})
                        self.assertEqual(result.returncode, 0, result.stderr)
                        services = json.loads(result.stdout)['services']
                        users = {}
                        for name, service in services.items():
                            mounts = [v for v in service.get('volumes', [])
                                      if Path(v.get('source', '')).name == 'content-command-key']
                            if mounts:
                                self.assertEqual(len(mounts), 1)
                                self.assertEqual(mounts[0]['target'], '/run/command-auth/key')
                                self.assertTrue(mounts[0]['read_only'])
                                users[name] = service
                        self.assertEqual(set(users), {'bff', 'content'})
                        for service, variable in (('bff', 'BFF_CONTENT_COMMAND_KEY_FILE'),
                                                  ('content', 'CONTENT_COMMAND_KEY_FILE')):
                            self.assertEqual(users[service]['environment'][variable], '/run/command-auth/key')

    @unittest.skipUnless(shutil.which('ruby'), 'Ruby YAML parser is optional for Kubernetes config validation')
    def test_parsed_kubernetes_secret_is_read_only_and_confined_to_two_pods(self):
        files = sorted((ROOT / 'infra/k8s').glob('*.yaml'))
        result = subprocess.run(['ruby', '-rjson', '-ryaml', '-e',
                                 'puts JSON.generate(ARGV.flat_map { |f| YAML.load_stream(File.read(f)) })',
                                 *map(str, files)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        users = set()
        for document in json.loads(result.stdout):
            if not isinstance(document, dict) or document.get('kind') not in ('Deployment', 'StatefulSet', 'Job'):
                continue
            pod = document['spec']['template']['spec']
            secrets = {v['name']: v['secret'] for v in pod.get('volumes', [])
                       if v.get('secret', {}).get('secretName') == 'content-command-auth'}
            if not secrets:
                continue
            name = document['metadata']['name']
            users.add(name)
            self.assertEqual(len(secrets), 1)
            for secret in secrets.values():
                self.assertEqual(secret['items'], [{'key': 'key', 'path': 'key'}])
            for container in pod['containers']:
                mounts = [m for m in container.get('volumeMounts', []) if m['name'] in secrets]
                self.assertEqual(len(mounts), 1)
                self.assertEqual(mounts[0]['mountPath'], '/run/command-auth')
                self.assertTrue(mounts[0]['readOnly'])
                environment = {entry['name']: entry.get('value') for entry in container.get('env', [])}
                variable = 'BFF_CONTENT_COMMAND_KEY_FILE' if name == 'bff' else 'CONTENT_COMMAND_KEY_FILE'
                self.assertEqual(environment[variable], '/run/command-auth/key')
        self.assertEqual(users, {'bff', 'content'})
