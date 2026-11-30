"""Real certificate upgrade, preserving the previous service identities."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

import grpc
from grpc_health.v1 import health, health_pb2_grpc

ROOT = Path(__file__).resolve().parents[3]


def bash():
    windows = Path('C:/Program Files/Git/bin/bash.exe')
    return str(windows) if os.name == 'nt' and windows.exists() else shutil.which('bash')


class CertificateUpgrade(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix='mis34-tls-upgrade-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, 'MIS_SECRET_DIR': self.root.as_posix(), 'MSYS_NO_PATHCONV': '1'}

    def provision(self):
        result = subprocess.run([bash(), 'infra/db/prepare-content-tls.sh'], cwd=ROOT, env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.root / 'portal-tls-v3'

    def hashes(self, path):
        return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in path.rglob('*') if p.is_file()}

    def test_add_content_without_changing_old_keys_and_repeat_without_rotation(self):
        legacy = subprocess.run([bash(), 'infra/db/prepare-iam.sh'], cwd=ROOT, env=self.env, capture_output=True)
        self.assertEqual(legacy.returncode, 0, legacy.stderr.decode(errors='replace'))
        old = self.root / 'portal-tls-v2'
        before = self.hashes(old)
        bundle = self.provision()
        self.assertEqual(before, self.hashes(old))
        for name in ('iam', 'bff', 'screening'):
            for leaf in ('tls.key', 'tls.crt'):
                self.assertEqual((old / name / leaf).read_bytes(), (bundle / name / leaf).read_bytes())
        self.assertNotEqual((bundle / 'content/tls.key').read_bytes(), (bundle / 'bff/tls.key').read_bytes())
        after = self.hashes(bundle)
        self.provision()
        self.assertEqual(after, self.hashes(bundle))
        self.assertFalse(list(self.root.rglob('ca.key')))

    def test_partial_bundle_is_not_replaced(self):
        folder = self.root / 'portal-tls-v3/content'
        folder.mkdir(parents=True)
        marker = folder / 'tls.key'
        marker.write_text('do not overwrite', encoding='ascii')
        result = subprocess.run([bash(), 'infra/db/prepare-content-tls.sh'], cwd=ROOT, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(marker.read_text(encoding='ascii'), 'do not overwrite')

    def test_generated_password_files_have_canonical_lf_for_linux_readers(self):
        result = subprocess.run([bash(), 'infra/db/prepare.sh'], cwd=ROOT, env=self.env, capture_output=True)
        self.assertEqual(result.returncode, 0, 'prepare failed')
        paths = [self.root / 'postgres-password', self.root / 'iam-key', *list((self.root / 'db').rglob('*'))]
        for path in paths:
            if path.is_file():
                data = path.read_bytes()
                self.assertTrue(b'\r' not in data and data.endswith(b'\n'), path.name + ' must use LF')

    def test_missing_leaf_key_is_rejected_without_regeneration(self):
        bundle = self.provision()
        path = bundle / 'content/tls.key'
        path.chmod(0o600)
        path.unlink()
        result = subprocess.run([bash(), 'infra/db/prepare-content-tls.sh'], cwd=ROOT, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(path.exists())

    def test_mismatched_leaf_key_is_rejected_without_replacement(self):
        bundle = self.provision()
        path = bundle / 'content/tls.key'
        path.chmod(0o600)
        wrong = (bundle / 'bff/tls.key').read_bytes()
        path.write_bytes(wrong)
        result = subprocess.run([bash(), 'infra/db/prepare-content-tls.sh'], cwd=ROOT, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(path.read_bytes() == wrong, 'Existing key must not be overwritten')

    def test_bff_and_content_mutual_tls_health_with_the_new_trust_bundle(self):
        bundle = self.provision()
        spec = importlib.util.spec_from_file_location('private_health', ROOT / 'packages/service-runtime/private_health.py')
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        def start(name):
            server = grpc.server(ThreadPoolExecutor(max_workers=2))
            health_pb2_grpc.add_HealthServicer_to_server(health.HealthServicer(), server)
            folder = bundle / name
            credentials = grpc.ssl_server_credentials([((folder / 'tls.key').read_bytes(), (folder / 'tls.crt').read_bytes())],
                root_certificates=(folder / 'ca.crt').read_bytes(), require_client_auth=True)
            port = server.add_secure_port('127.0.0.1:0', credentials)
            server.start()
            self.addCleanup(lambda: server.stop(0).wait())
            return f'localhost:{port}'
        probe.check('content', target=start('content'), tls_dir=bundle / 'bff')
        probe.check('iam', target=start('iam'), tls_dir=bundle / 'content')
        with self.assertRaises(grpc.RpcError):
            probe.check('wrong-host', target=start('content'), tls_dir=bundle / 'bff')
