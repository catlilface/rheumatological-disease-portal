"""Generate contracts and test AI; --postgres uses an isolated disposable DB."""
import argparse
from contextlib import closing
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


def prepare(port, password, app_password):
    def conn(user='postgres', secret=password, db='postgres'):
        return connect(host='127.0.0.1', port=port, database=db,
                       user=user, password=secret, timeout=3)
    until = monotonic() + 45
    while True:
        try:
            admin = conn()
            break
        except (DatabaseError, InterfaceError, OSError):
            if monotonic() >= until:
                raise
            sleep(.25)
    with closing(admin) as db:
        db.autocommit = True
        c = db.cursor()
        c.execute(f"CREATE ROLE mis_ai_app LOGIN PASSWORD '{app_password}'")
        c.execute('CREATE ROLE mis_ai_migrator')
        c.execute('CREATE DATABASE mis_ai OWNER mis_ai_migrator')
        c.execute('REVOKE ALL ON DATABASE mis_ai FROM PUBLIC')
        c.execute('GRANT CONNECT ON DATABASE mis_ai TO mis_ai_app')
    with closing(conn(db='mis_ai')) as db:
        c = db.cursor()
        c.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
        c.execute('GRANT USAGE ON SCHEMA public TO mis_ai_app')
        c.execute('ALTER DEFAULT PRIVILEGES FOR ROLE mis_ai_migrator IN SCHEMA public '
                  'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO mis_ai_app')
        c.execute('SET ROLE mis_ai_migrator')
        for p in [ROOT/'infra/db/common/001_messaging.sql',
                  *sorted((ROOT/'services/ai/migrations').glob('*.sql'))]:
            c.execute(p.read_text().split('-- migrate:down', 1)[0])
        db.commit()
    with closing(conn('mis_ai_app', app_password, 'mis_ai')) as db:
        c = db.cursor()
        c.execute('SELECT revision FROM ai_conversations LIMIT 0')
        c.execute('SELECT fingerprint FROM ai_turns LIMIT 0')
        c.execute('SELECT version FROM result_projection LIMIT 0')
    print('AI migrations and app-role access: OK', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--postgres', action='store_true')
    p.add_argument('--worker', action='store_true')
    p.add_argument('--coverage', action='store_true')
    p.add_argument('--schema-only', action='store_true')
    args = p.parse_args()
    (ROOT/'.superpowers/ai').mkdir(parents=True,exist_ok=True)
    if args.worker:
        if args.schema_only:
            return 0
        if args.coverage:
            import coverage
            cov = coverage.Coverage(branch=True, source=['services.ai'],
                                    omit=['*/tests/*'], data_file=str(ROOT/'.superpowers/ai/.coverage'))
            cov.start()
        suite = unittest.defaultTestLoader.discover(str(ROOT/'services/ai/tests'), pattern='test_*.py')
        ok = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        if args.coverage:
            cov.stop()
            cov.save()
            percent = cov.report(show_missing=True)
            ok = ok and percent == 100
        return 0 if ok else 1
    with TemporaryDirectory(prefix='rdp-ai-proto-') as generated:
        protos = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT/'contracts').glob('*/v1/*.proto'))
        subprocess.run([sys.executable, '-m', 'grpc_tools.protoc', '-I.', f'--python_out={generated}',
                        f'--grpc_python_out={generated}', *protos], cwd=ROOT, check=True)
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join([generated, str(ROOT), str(ROOT/'packages/service-runtime')])}
        child = [sys.executable, str(Path(__file__).resolve()), '--worker']
        child += [v for enabled, v in [(args.coverage, '--coverage'), (args.schema_only, '--schema-only')] if enabled]
        if not args.postgres:
            return subprocess.run(child, cwd=ROOT, env=env).returncode
        password, app_password = secrets.token_hex(24), secrets.token_hex(24)
        container = docker('run', '-d', '--rm', '--name', 'rdp-ai-test-'+uuid7().hex,
                           '--tmpfs', '/var/lib/postgresql', '-e', 'POSTGRES_PASSWORD',
                           '-p', '127.0.0.1::5432', 'postgres:19.0-alpine3.24',
                           env={**os.environ, 'POSTGRES_PASSWORD': password})
        try:
            port = int(docker('port', container, '5432/tcp').rsplit(':', 1)[1])
            prepare(port, password, app_password)
            env.update(AI_TEST_PORT=str(port), AI_TEST_PASSWORD=app_password)
            return subprocess.run(child, cwd=ROOT, env=env).returncode
        finally:
            docker('stop', container)


if __name__ == '__main__':
    sys.exit(main())
