"""Generate contracts and run Content against an isolated PostgreSQL 18."""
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
from uuid import uuid7

from pg8000.dbapi import connect, DatabaseError, InterfaceError

ROOT = Path(__file__).resolve().parents[3]


def docker(*args, env=None):
    return subprocess.check_output(['docker', *args], env=env, text=True).strip()


def prepare(port, password, app_password, legacy):
    def connection(user='postgres', secret=password, database='postgres'):
        return connect(host='127.0.0.1', port=port, user=user, password=secret, database=database, timeout=3)
    until = monotonic() + 45
    while True:
        try:
            admin = connection()
            break
        except (DatabaseError, InterfaceError, OSError):
            if monotonic() >= until:
                raise
            sleep(.5)
    migrator_password = secrets.token_hex(24)
    with closing(admin) as db:
        db.autocommit = True
        cur = db.cursor()
        cur.execute(f"CREATE ROLE mis_content_migrator LOGIN PASSWORD '{migrator_password}'")
        cur.execute(f"CREATE ROLE mis_content_app LOGIN PASSWORD '{app_password}'")
        cur.execute('CREATE DATABASE mis_content OWNER mis_content_migrator')
        cur.execute('REVOKE ALL ON DATABASE mis_content FROM PUBLIC')
        cur.execute('GRANT CONNECT ON DATABASE mis_content TO mis_content_app')
    with closing(connection(database='mis_content')) as db:
        cur = db.cursor()
        cur.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
        cur.execute('GRANT USAGE ON SCHEMA public TO mis_content_app')
        cur.execute('ALTER DEFAULT PRIVILEGES FOR ROLE mis_content_migrator IN SCHEMA public '
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mis_content_app')
        db.commit()
    migrations = [ROOT / 'infra/db/common/001_messaging.sql',
                  *sorted((ROOT / 'services/content/migrations').glob('*.sql'))]
    with closing(connection('mis_content_migrator', migrator_password, 'mis_content')) as db:
        cur = db.cursor()
        for path in migrations:
            cur.execute(path.read_text(encoding='utf-8').split('-- migrate:down', 1)[0])
            if path.name == '002_materials.sql':
                cur.execute("INSERT INTO materials(id,kind,slug) VALUES (%s,'article','legacy-mis34')", (legacy[0],))
                cur.execute("INSERT INTO material_versions(material_id,version,title,summary,body_markdown,author_id,status) "
                            "VALUES (%s,1,'Legacy draft','summary','body',%s,'draft') RETURNING id", (legacy[0], str(uuid7())))
                cur.execute("INSERT INTO material_sources(version_id,title,url) VALUES (%s,'Legacy source','https://example.org/legacy')", (cur.fetchone()[0],))
                cur.execute("INSERT INTO material_versions(material_id,version,title,summary,body_markdown,author_id,reviewer_id,reviewed_at,status) "
                            "VALUES (%s,2,'Legacy published','summary','body',%s,%s,now(),'published')",
                            (legacy[0], str(uuid7()), str(uuid7())))
                cur.execute('INSERT INTO inbox_messages(message_id,operation_id) VALUES (%s,%s)', (legacy[1], legacy[2]))
            db.commit()


def worker(unit):
    modules = ['services.content.tests.test_workflow', 'services.content.tests.test_contracts',
               'services.content.tests.test_delivery', 'services.content.tests.test_corpus',
               'services.content.tests.test_importer', 'services.content.tests.test_import_http',
               'services.content.tests.test_infrastructure', 'services.content.tests.test_setup',
               'services.content.tests.test_transport_probe', 'services.content.tests.test_go_container',
               'services.content.tests.test_command_auth', 'services.content.tests.test_command_auth_infra']
    if not unit:
        module = importlib.import_module('services.content.tests.test_postgres')
        module.CONNECT = lambda: connect(host='127.0.0.1', port=int(os.environ['CONTENT_TEST_PORT']),
                                        database='mis_content', user='mis_content_app',
                                        password=os.environ['CONTENT_TEST_PASSWORD'], timeout=5)
        modules.append(module.__name__)
        modules.extend(['services.content.tests.test_queries', 'services.content.tests.test_site_settings',
                        'services.content.tests.test_community'])
    suite = unittest.TestSuite()
    for name in modules:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(name)))
    return not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--unit', action='store_true', help='Run memory/contract tests without Docker')
    args = parser.parse_args()
    if args.worker:
        return worker(args.unit)
    with TemporaryDirectory(prefix='mis34-content-proto-') as generated:
        protos = [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / 'contracts').glob('*/v1/*.proto'))]
        subprocess.run([sys.executable, '-m', 'grpc_tools.protoc', '-I.', f'--python_out={generated}',
                        f'--grpc_python_out={generated}', *protos], cwd=ROOT, check=True)
        python_paths = [generated, str(ROOT), str(ROOT / 'packages/service-runtime')]
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join(python_paths), 'PYTHONUTF8': '1'}
        child = [sys.executable, str(Path(__file__).resolve()), '--worker']
        if args.unit:
            return subprocess.run([*child, '--unit'], cwd=ROOT, env=env).returncode
        password, app_password = secrets.token_hex(24), secrets.token_hex(24)
        legacy = [str(uuid7()) for _ in range(3)]
        container = docker('run', '--detach', '--rm', '--name', 'mis34-content-test-' + uuid7().hex,
                           '--tmpfs', '/var/lib/postgresql', '--env', 'POSTGRES_PASSWORD',
                           '--publish', '127.0.0.1::5432', 'postgres:18.7-alpine3.23',
                           env={**os.environ, 'POSTGRES_PASSWORD': password})
        try:
            port = int(docker('port', container, '5432/tcp').rsplit(':', 1)[1])
            prepare(port, password, app_password, legacy)
            env.update(CONTENT_TEST_PORT=str(port), CONTENT_TEST_PASSWORD=app_password,
                       CONTENT_TEST_LEGACY_MATERIAL=legacy[0], CONTENT_TEST_LEGACY_COMMAND=legacy[1],
                       CONTENT_TEST_LEGACY_OPERATION=legacy[2])
            return subprocess.run(child, cwd=ROOT, env=env).returncode
        finally:
            docker('stop', container)


if __name__ == '__main__':
    sys.exit(main())
