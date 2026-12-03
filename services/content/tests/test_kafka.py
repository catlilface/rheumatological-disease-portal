"""Actual broker, actual IAM mTLS and Go sender interoperability/recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from time import sleep
from threading import Event
import unittest
from uuid import uuid7
from unittest.mock import Mock

import grpc
from confluent_kafka import Consumer, Producer
from confluent_kafka.admin import AdminClient, NewTopic
from pg8000.dbapi import connect
from contracts.common.v1 import metadata_pb2 as meta
from contracts.events.v1.content_pb2 import ContentEvent
from contracts.grpc.v1 import iam_pb2_grpc as rpc

from services.iam.main import IAM
from services.iam.sessions import Authority
from services.iam.tests.fixtures import staff_fixture
from services.iam.tests.test_service_access import certificates
from services.content.command_auth import load_command_key, sign_record
from services.content.messaging import ContentConsumer, Record, consume_one, envelope_for, HEADER
from services.content.outbox import OutboxPublisher, KafkaPublisher, PublishFailure
from services.content.postgres_store import PostgresContentStore
from services.content.transport import CommandAuthorizer, ContentTransport, DeliverySettings
from services.content.workflow import ContentWorkflow
from . import test_postgres
from .test_workflow import command
from .go_container import go_container_args

ROOT = Path(__file__).resolve().parents[3]


class KafkaRecovery(unittest.TestCase):
    def test_go_python_delivery_recovery_and_revocation(self):
        with TemporaryDirectory(prefix='mis34-kafka-tls-') as temporary:
            tls = Path(temporary)
            certificates(tls)
            client_tls = tls / 'content'
            client_tls.mkdir()
            for source, target in (('ca.crt', 'ca.crt'), ('content.key', 'tls.key'), ('content.crt', 'tls.crt')):
                (client_tls / target).write_bytes((tls / source).read_bytes())
            def iam_connection():
                return connect(host='127.0.0.1', port=int(os.environ['CONTENT_TEST_PORT']), database='mis_iam',
                               user='mis_iam_app', password=os.environ['CONTENT_TEST_IAM_PASSWORD'], timeout=5)
            authority = Authority(iam_connection, secrets.token_bytes(32))
            staff_fixture(authority, 'editor@example.test', 'test-editor-password', 'editor')
            staff_fixture(authority, 'admin@example.test', 'test-admin-password', 'admin')
            editor = authority.sign_in('editor@example.test', 'test-editor-password')
            admin = authority.sign_in('admin@example.test', 'test-admin-password')
            server = grpc.server(ThreadPoolExecutor(max_workers=4))
            rpc.add_IamServiceServicer_to_server(IAM(authority), server)
            credentials = grpc.ssl_server_credentials([((tls / 'iam.key').read_bytes(), (tls / 'iam.crt').read_bytes())],
                                                       root_certificates=(tls / 'ca.crt').read_bytes(), require_client_auth=True)
            port = server.add_secure_port('127.0.0.1:0', credentials)
            server.start()
            self.addCleanup(lambda: server.stop(0).wait())
            authorizer = CommandAuthorizer(f'localhost:{port}', client_tls)
            self.addCleanup(authorizer.close)
            store = PostgresContentStore(test_postgres.CONNECT)
            workflow = ContentWorkflow(store, authorizer)
            prefix = os.environ['CONTENT_TEST_TOPIC_PREFIX']
            topic, events, dead = [prefix + '.' + x for x in ('commands', 'events', 'dead')]
            command_key_file = os.environ['CONTENT_TEST_COMMAND_KEY_FILE']
            command_key = load_command_key(command_key_file)
            handler = ContentConsumer(store, workflow, command_key=command_key, topic=topic)
            producer = Producer({'bootstrap.servers': os.environ['CONTENT_TEST_KAFKA_BROKERS'], 'log_level': 0})
            publish = KafkaPublisher(producer)
            def publish_command(cmd, key):
                envelope = envelope_for(cmd, 'knowledge_article')
                record = sign_record(Record(topic, key, cmd.SerializeToString(),
                                            [(HEADER, json.dumps(envelope).encode())], 0, 0), command_key)
                publish(record.topic, record.key, record.value, record.headers)
            def reader(target, group):
                client = Consumer({'bootstrap.servers': os.environ['CONTENT_TEST_KAFKA_BROKERS'], 'group.id': group,
                                   'auto.offset.reset': 'earliest', 'enable.auto.commit': False,
                                   'enable.auto.offset.store': False, 'log_level': 0})
                client.subscribe([target]); return client
            def next_message(client):
                deadline = monotonic() + 20
                while monotonic() < deadline:
                    message = client.poll(1)
                    if message is not None:
                        self.assertIsNone(message.error())
                        return message
                self.fail('Kafka message was not delivered')
            wire_path = ROOT / '.superpowers/mis34-go/wire-receipt.json'
            def go_test(package, pattern, extra=None):
                env = {**os.environ, 'TEST_KAFKA_BROKERS': 'broker:19092', 'BFF_TEST_DSN': os.environ['TEST_DELIVERY_DSN'],
                       'MIS34_WIRE_OUTPUT': '/src/.superpowers/mis34-go/wire-receipt.json',
                       'MIS34_SUBJECT_ID': editor.principal.actor.subject_id,
                       'MIS34_SESSION_ID': editor.principal.actor.session_id, 'MIS34_COMMAND_TOPIC': topic,
                       **(extra or {})}
                flags = [part for name in ('TEST_KAFKA_BROKERS', 'TEST_DELIVERY_DSN', 'BFF_TEST_DSN', 'MIS34_WIRE_OUTPUT',
                                           'MIS34_SUBJECT_ID', 'MIS34_SESSION_ID', 'MIS34_COMMAND_TOPIC', 'MIS34_COMMAND_KEY_FILE',
                                           *(extra or {}).keys()) for part in ('--env', name)]
                subprocess.run(['docker', 'run', '--rm', '--network', os.environ['CONTENT_TEST_NETWORK'],
                                *go_container_args(ROOT),
                                *flags, os.environ['CONTENT_TEST_GO_IMAGE'], 'go', 'test', '-count=1', '-v',
                                package, '-run', pattern],
                               check=True, env=env)
            go_test('./internal/repo/content', '^TestEmitInteroperabilityRecord$')
            receipt = json.loads(wire_path.read_text(encoding='utf-8'))
            client = reader(topic, prefix + '.worker')
            first = next_message(client)
            # Crash window: domain committed, Kafka offset deliberately not committed.
            result = handler.handle(Record.from_message(first))
            self.assertEqual(result.state, meta.OPERATION_STATE_SUCCEEDED)
            self.assertEqual(result.operation_id, receipt['operation_id'])
            client.close()
            client = reader(topic, prefix + '.worker')
            try:
                replay = next_message(client)
                self.assertEqual(replay.value(), first.value())
                handler.handle(Record.from_message(replay))
                client.commit(message=replay, asynchronous=False)
                mid = receipt['material_id']
                for action, version, login in [('submit_for_review', 1, editor), ('approve', 2, admin),
                                                ('publish', 3, admin), ('unpublish', 4, admin)]:
                    cmd = command(action, mid, version)
                    cmd.metadata.actor.CopyFrom(login.principal.actor)
                    publish_command(cmd, 'knowledge_article:' + mid)
                    self.assertTrue(consume_one(client, handler, timeout=5))
                with store.transaction() as tx:
                    self.assertEqual(tx.get_current(mid).version, 5)
                    self.assertFalse(tx.get_current(mid).is_public)
                    tx.cursor.execute('SELECT count(*) FROM outbox_events WHERE entity_id=%s', (mid,))
                    self.assertEqual(tx.cursor.fetchone()[0], 5)
                unavailable = Producer({'bootstrap.servers': '127.0.0.1:1', 'message.timeout.ms': 1000, 'log_level': 0})
                with self.assertRaises(PublishFailure):
                    OutboxPublisher(store, KafkaPublisher(unavailable, timeout=2), topic=events, dead_topic=dead).publish_one()
                def ack_then_crash(*args):
                    publish(*args)
                    raise OSError('crash after broker ack')
                with self.assertRaises(OSError):
                    OutboxPublisher(store, ack_then_crash, topic=events, dead_topic=dead).publish_one()
                publisher = OutboxPublisher(store, publish, topic=events, dead_topic=dead)
                while publisher.publish_one():
                    pass
                observed = reader(events, prefix + '.observe')
                try:
                    messages = [next_message(observed) for _ in range(6)]
                    snapshots = [ContentEvent.FromString(message.value()) for message in messages]
                    self.assertEqual([e.metadata.entity_version for e in snapshots], [1, 1, 2, 3, 4, 5])
                    self.assertEqual(snapshots[0].metadata.event_id, snapshots[1].metadata.event_id)
                    self.assertEqual(snapshots[-1].article_changed.article.status, 1)
                finally:
                    observed.close()
                # A command waiting in Kafka must lose permission after logout.
                stale = command('submit_for_review', mid, 5)
                stale.metadata.actor.CopyFrom(editor.principal.actor)
                authority.end(editor.access_token)
                publish_command(stale, 'knowledge_article:' + mid)
                self.assertTrue(consume_one(client, handler, timeout=5))
                with store.transaction() as tx:
                    rejected = meta.Operation.FromString(tx.get_operation(stale.metadata.operation_id).response)
                    self.assertEqual(rejected.error.code, 'ACCESS_DENIED')
                    self.assertEqual(tx.get_current(mid).version, 5)
                self.assertTrue(publisher.publish_one())
                dlq = reader(dead, prefix + '.dlq')
                try:
                    body = json.loads(next_message(dlq).value())
                    self.assertEqual(body['code'], 'ACCESS_DENIED')
                    self.assertNotIn('payload', body)
                finally:
                    dlq.close()
                go_test('./internal/repo/content', '^TestConsumePythonEvents$',
                        {'MIS34_EVENT_TOPIC': events, 'MIS34_EVENT_ENTITY': mid})
                # Run the same production worker loops, including graceful stop.
                fresh = authority.sign_in('editor@example.test', 'test-editor-password')
                settings = DeliverySettings(True, os.environ['CONTENT_TEST_KAFKA_BROKERS'], topic, events, dead,
                                            prefix + '.runtime', .1, command_key_file=command_key_file)
                transport, stopped = ContentTransport(store, authorizer, settings), Event()
                with ThreadPoolExecutor(max_workers=2) as workers:
                    futures = [workers.submit(transport.consume, stopped), workers.submit(transport.publish, stopped)]
                    try:
                        fresh_cmd = command()
                        fresh_cmd.metadata.actor.CopyFrom(fresh.principal.actor)
                        publish_command(fresh_cmd, 'knowledge_article:' + fresh_cmd.metadata.command_id)
                        deadline = monotonic() + 20
                        while True:
                            with store.transaction() as tx:
                                tx.cursor.execute('SELECT published_at FROM outbox_events WHERE operation_id=%s',
                                                  (fresh_cmd.metadata.operation_id,))
                                row = tx.cursor.fetchone()
                            if row and row[0]:
                                break
                            if monotonic() >= deadline:
                                self.fail('Production workers did not publish the accepted command')
                            sleep(.1)
                    finally:
                        stopped.set()
                        for future in futures:
                            future.result(timeout=15)
                # Both tests drain the shared BFF outbox. Run them sequentially
                # so the HTTP command stays pending until its publisher restarts.
                go_test('./pkg/delivery', '^TestDeliveryRecovery$')
                go_test('./app', '^TestDeliveryHTTPRecovery$')
                # Unsigned/forged records must not reserve IDs or call IAM. A
                # later authentic command with the exact IDs must still work.
                auth_topic = prefix + '.authenticated-commands'
                admin_client = AdminClient({'bootstrap.servers': os.environ['CONTENT_TEST_KAFKA_BROKERS'], 'log_level': 0})
                for future in admin_client.create_topics([NewTopic(auth_topic, 1, 1)]).values():
                    future.result(timeout=20)
                checked_authorizer = Mock(wraps=authorizer)
                authenticated = ContentConsumer(store, ContentWorkflow(store, checked_authorizer),
                                                command_key=command_key, topic=auth_topic)
                candidate = command('delete', mid, 5)
                candidate.metadata.actor.CopyFrom(admin.principal.actor)
                envelope = envelope_for(candidate, 'knowledge_article')
                unsigned = Record(auth_topic, 'knowledge_article:' + mid,
                                  candidate.SerializeToString(),
                                  [(HEADER, json.dumps(envelope).encode())], 0, 0)
                observer = reader(auth_topic, prefix + '.authentication')
                try:
                    for attack in (unsigned, sign_record(unsigned, secrets.token_bytes(32))):
                        publish(attack.topic, attack.key, attack.value, attack.headers)
                        self.assertIsNone(authenticated.handle(Record.from_message(next_message(observer))))
                        checked_authorizer.assert_not_called()
                        with store.transaction() as tx:
                            self.assertIsNone(tx.get_operation(candidate.metadata.operation_id))
                            self.assertIsNone(tx.get_receipt(candidate.metadata.command_id))
                            self.assertFalse(tx.get_current(mid).deleted)
                            self.assertEqual(tx.get_current(mid).version, 5)
                    authentic = sign_record(unsigned, command_key)
                    publish(authentic.topic, authentic.key, authentic.value, authentic.headers)
                    result = authenticated.handle(Record.from_message(next_message(observer)))
                    self.assertEqual(result.state, meta.OPERATION_STATE_SUCCEEDED)
                    with store.transaction() as tx:
                        self.assertTrue(tx.get_current(mid).deleted)
                        self.assertEqual(tx.get_current(mid).version, 6)
                    checked_authorizer.assert_called_once()
                finally:
                    observer.close()
            finally:
                client.close()
