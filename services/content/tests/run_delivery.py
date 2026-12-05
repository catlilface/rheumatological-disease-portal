"""Disposable Kafka/PostgreSQL/IAM + Go/Python transport integration."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid7

from pg8000.dbapi import connect
from confluent_kafka.admin import AdminClient, NewTopic

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from services.content.tests.run_postgres import prepare as prepare_content, docker
from services.iam.tests.run_local import prepare as prepare_iam


def prepare_bff(port, password, app_password):
    def connection(user='postgres', secret=password, database='postgres'):
        return connect(host='127.0.0.1', port=port, user=user, password=secret, database=database)
    migrator_password = secrets.token_hex(24)
    with closing(connection()) as db:
        db.autocommit = True
        cur = db.cursor()
        cur.execute(f"CREATE ROLE mis_bff_migrator LOGIN PASSWORD '{migrator_password}'")
        cur.execute(f"CREATE ROLE mis_bff_app LOGIN PASSWORD '{app_password}'")
        cur.execute('CREATE DATABASE mis_bff OWNER mis_bff_migrator')
    with closing(connection(database='mis_bff')) as db:
        cur = db.cursor()
        cur.execute('REVOKE ALL ON SCHEMA public FROM PUBLIC')
        cur.execute('GRANT USAGE ON SCHEMA public TO mis_bff_app')
        cur.execute('ALTER DEFAULT PRIVILEGES FOR ROLE mis_bff_migrator IN SCHEMA public '
                    'GRANT SELECT,INSERT,UPDATE,DELETE ON TABLES TO mis_bff_app')
        cur.execute('ALTER DEFAULT PRIVILEGES FOR ROLE mis_bff_migrator IN SCHEMA public '
                    'GRANT USAGE ON SEQUENCES TO mis_bff_app')
        db.commit()
    with closing(connection('mis_bff_migrator', migrator_password, 'mis_bff')) as db:
        for path in [ROOT / 'infra/db/common/001_messaging.sql', *sorted((ROOT / 'services/bff/migrations').glob('*.sql'))]:
            db.cursor().execute(path.read_text(encoding='utf-8').split('-- migrate:down', 1)[0])
            db.commit()


def main():
    if '--worker' in sys.argv:
        from services.content.tests import test_postgres, test_kafka, test_read_transport, test_import_integration, test_go_container_permissions
        test_postgres.CONNECT = lambda: connect(host='127.0.0.1', port=int(os.environ['CONTENT_TEST_PORT']),
                                                database='mis_content', user='mis_content_app',
                                                password=os.environ['CONTENT_TEST_PASSWORD'], timeout=5)
        if '--community' in sys.argv:
            suite = unittest.TestSuite(test_read_transport.ReadTransport(name) for name in (
                'test_community_revoked_session_at_consumption',
                'test_publication_ban_at_consumption_preserves_session_and_original_outcome',
                'test_http_bff_commands_and_published_reads'))
            return not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        suite = unittest.defaultTestLoader.loadTestsFromModule(test_go_container_permissions)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(test_kafka))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(test_read_transport))
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(test_import_integration))
        return not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    go_image = 'rdp-content-go-tests:mis34'
    if '--community' not in sys.argv:
        subprocess.run(['docker', 'build', '-f', str(ROOT / 'infra/tests/content-go.Dockerfile'),
                        '-t', go_image, str(ROOT)], check=True)
    workspace = ROOT / '.superpowers/mis34-go'
    workspace.mkdir(parents=True, exist_ok=True)
    with (TemporaryDirectory(prefix='mis34-delivery-proto-') as generated,
          TemporaryDirectory(prefix='command-auth-', dir=workspace) as command_auth):
        command_key_file = Path(command_auth) / 'key'
        command_key_file.write_text(secrets.token_hex(32) + '\n', encoding='ascii')
        command_key_file.chmod(0o600)
        protos = [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / 'contracts').glob('*/v1/*.proto'))]
        subprocess.run([sys.executable, '-m', 'grpc_tools.protoc', '-I.', f'--python_out={generated}',
                        f'--grpc_python_out={generated}', *protos], cwd=ROOT, check=True)
        password, app_password, iam_password, bff_password = [secrets.token_hex(24) for _ in range(4)]
        suffix = uuid7().hex
        network = docker('network', 'create', 'mis34-delivery-' + suffix)
        pg = kafka = None
        try:
            pg = docker('run', '--detach', '--rm', '--network', network, '--network-alias', 'database',
                        '--tmpfs', '/var/lib/postgresql', '--env', 'POSTGRES_PASSWORD',
                        '--publish', '127.0.0.1::5432', 'postgres:18.7-alpine3.23',
                        env={**os.environ, 'POSTGRES_PASSWORD': password})
            port = int(docker('port', pg, '5432/tcp').rsplit(':', 1)[1])
            legacy = [str(uuid7()) for _ in range(3)]
            prepare_content(port, password, app_password, legacy)
            # Keep the PDF corpus and transport fixtures in separate disposable databases.
            with closing(connect(host='127.0.0.1', port=port, user='postgres', password=password, database='postgres')) as db:
                db.autocommit = True
                cur = db.cursor()
                cur.execute('CREATE DATABASE mis_content_corpus TEMPLATE mis_content OWNER mis_content_migrator')
                cur.execute('REVOKE ALL ON DATABASE mis_content_corpus FROM PUBLIC')
                cur.execute('GRANT CONNECT ON DATABASE mis_content_corpus TO mis_content_app')
            prepare_iam(port, password, iam_password)
            prepare_bff(port, password, bff_password)
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                kafka_port = reservation.getsockname()[1]
            options = {
                'KAFKA_NODE_ID': '1', 'KAFKA_PROCESS_ROLES': 'broker,controller',
                'KAFKA_LISTENERS': 'CLIENT://:9092,DOCKER://:19092,CONTROLLER://:9093',
                'KAFKA_ADVERTISED_LISTENERS': f'CLIENT://127.0.0.1:{kafka_port},DOCKER://broker:19092',
                'KAFKA_LISTENER_SECURITY_PROTOCOL_MAP': 'CLIENT:PLAINTEXT,DOCKER:PLAINTEXT,CONTROLLER:PLAINTEXT',
                'KAFKA_INTER_BROKER_LISTENER_NAME': 'DOCKER', 'KAFKA_CONTROLLER_LISTENER_NAMES': 'CONTROLLER',
                'KAFKA_CONTROLLER_QUORUM_VOTERS': '1@localhost:9093',
                'KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR': '1', 'KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS': '0',
                'KAFKA_HEAP_OPTS': '-Xms128m -Xmx256m',
            }
            flags = [value for key, value in options.items() for value in ('--env', key + '=' + value)]
            kafka = docker('run', '--detach', '--rm', '--network', network, '--network-alias', 'broker',
                           '--publish', f'127.0.0.1:{kafka_port}:9092', *flags, 'apache/kafka:4.4.0')
            brokers = f'127.0.0.1:{kafka_port}'
            admin = AdminClient({'bootstrap.servers': brokers, 'log_level': 0})
            deadline = monotonic() + 60
            while True:
                try:
                    if admin.list_topics(timeout=2).brokers:
                        break
                except Exception:
                    if monotonic() >= deadline:
                        raise
                    sleep(.5)
            prefix = 'mis34.' + suffix
            for future in admin.create_topics([NewTopic(prefix + '.' + tail, 2, 1) for tail in ('commands', 'events', 'dead')]).values():
                future.result(timeout=20)
            env = {**os.environ, 'PYTHONPATH': os.pathsep.join([generated, str(ROOT)]), 'PYTHONUTF8': '1',
                   'CONTENT_TEST_PORT': str(port), 'CONTENT_TEST_PASSWORD': app_password,
                   'BFF_TEST_DSN': f'postgres://mis_bff_app:{bff_password}@127.0.0.1:{port}/mis_bff?sslmode=disable',
                   'CONTENT_TEST_LEGACY_MATERIAL': legacy[0],
                   'CONTENT_TEST_IAM_PASSWORD': iam_password, 'CONTENT_TEST_KAFKA_BROKERS': brokers,
                   'CONTENT_TEST_TOPIC_PREFIX': prefix, 'CONTENT_TEST_NETWORK': network,
                   'CONTENT_TEST_GO_IMAGE': go_image,
                   'CONTENT_TEST_COMMAND_KEY_FILE': str(command_key_file),
                   'MIS34_COMMAND_KEY_FILE': '/src/' + command_key_file.relative_to(ROOT).as_posix(),
                   'TEST_DELIVERY_DSN': f'postgres://mis_bff_app:{bff_password}@database:5432/mis_bff?sslmode=disable'}
            mode = ['--community'] if '--community' in sys.argv else []
            env['COMMUNITY_LOCAL_GO'] = '1' if mode else '0'
            return subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', *mode], cwd=ROOT, env=env).returncode
        finally:
            if kafka:
                docker('stop', kafka)
            if pg:
                docker('stop', pg)
            docker('network', 'rm', network)


if __name__ == '__main__':
    sys.exit(main())
