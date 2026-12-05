"""Run IAM tests with generated contracts and an isolated PostgreSQL 18 container.

No project secrets, running Compose services or persistent volumes are used.
"""
import argparse
from contextlib import closing
import importlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid4

from pg8000.dbapi import connect, DatabaseError, InterfaceError

ROOT = Path(__file__).resolve().parents[3]


def docker(*args, env=None):
    return subprocess.check_output(['docker', *args], env=env, text=True).strip()


def worker(modules):
    from services.iam import sessions

    def test_connection():
        return connect(host='127.0.0.1', port=int(os.environ['IAM_TEST_PORT']),
                       database='mis_iam', user='mis_iam_app',
                       password=os.environ['IAM_TEST_PASSWORD'], timeout=5)

    # Existing tests import connect_db from sessions; bind it before importing them.
    sessions.connect_db = test_connection
    suite = unittest.TestSuite()
    for module in modules:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(module)))
    return not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def prepare(port, admin_password, app_password):
    def connection(user='postgres', password=admin_password, database='postgres'):
        return connect(host='127.0.0.1', port=port, user=user, password=password,
                       database=database, timeout=3)

    deadline = monotonic() + 45
    while True:
        try:
            admin = connection()
            break
        except (DatabaseError, InterfaceError, OSError):
            if monotonic() >= deadline:
                raise
            sleep(.5)
    migrator_password = secrets.token_hex(24)
    with closing(admin) as db:
        db.autocommit = True
        cur = db.cursor()
        cur.execute(f"CREATE ROLE mis_iam_migrator LOGIN PASSWORD '{migrator_password}'")
        cur.execute(f"CREATE ROLE mis_iam_app LOGIN PASSWORD '{app_password}'")
        cur.execute('CREATE DATABASE mis_iam OWNER mis_iam_migrator')
        cur.execute('REVOKE ALL ON DATABASE mis_iam FROM PUBLIC')
        cur.execute('GRANT CONNECT ON DATABASE mis_iam TO mis_iam_app')
    with closing(connection(database='mis_iam')) as db:
        cur = db.cursor()
        cur.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
        cur.execute('GRANT USAGE ON SCHEMA public TO mis_iam_app')
        cur.execute('ALTER DEFAULT PRIVILEGES FOR ROLE mis_iam_migrator IN SCHEMA public '
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mis_iam_app')
        db.commit()
    paths = [ROOT / 'infra/db/common/001_messaging.sql',
             *sorted((ROOT / 'services/iam/migrations').glob('*.sql'))]
    with closing(connection('mis_iam_migrator', migrator_password, 'mis_iam')) as db:
        for path in paths:
            db.cursor().execute(path.read_text(encoding='utf-8').split('-- migrate:down', 1)[0])
            db.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--tests', nargs='+', default=[
        'services.iam.tests.test_policy', 'services.iam.tests.test_sessions',
        'services.iam.tests.test_content_policy', 'services.iam.tests.test_content_access',
        'services.iam.tests.test_service_access', 'services.content.tests.test_contracts',
        'services.iam.tests.test_content_setup', 'services.iam.tests.test_cabinet_email',
        'services.iam.tests.test_publication_restrictions',
    ])
    args = parser.parse_args()
    if args.worker:
        return worker(args.tests)

    with TemporaryDirectory(prefix='mis34-iam-proto-') as generated:
        protos = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / 'contracts').glob('*/v1/*.proto'))
        subprocess.run([sys.executable, '-m', 'grpc_tools.protoc', '-I.',
                        f'--python_out={generated}', f'--grpc_python_out={generated}', *protos],
                       cwd=ROOT, check=True)
        admin_password, app_password = secrets.token_hex(24), secrets.token_hex(24)
        name = 'mis34-iam-test-' + uuid4().hex
        container = docker('run', '--detach', '--rm', '--name', name,
                           '--tmpfs', '/var/lib/postgresql', '--env', 'POSTGRES_PASSWORD',
                           '--publish', '127.0.0.1::5432', 'postgres:18.7-alpine3.23',
                           env={**os.environ, 'POSTGRES_PASSWORD': admin_password})
        try:
            port = int(docker('port', container, '5432/tcp').rsplit(':', 1)[1])
            prepare(port, admin_password, app_password)
            env = {**os.environ, 'IAM_TEST_PORT': str(port), 'IAM_TEST_PASSWORD': app_password,
                   'PYTHONPATH': os.pathsep.join([generated, str(ROOT), str(ROOT / 'packages/service-runtime')]),
                   'PYTHONUTF8': '1'}
            return subprocess.run([sys.executable, str(Path(__file__).resolve()),
                                   '--worker', '--tests', *args.tests], cwd=ROOT, env=env).returncode
        finally:
            docker('stop', container)


if __name__ == '__main__':
    sys.exit(main())
