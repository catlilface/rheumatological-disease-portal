"""Real Content/IAM mTLS, persisted revisions and fresh editorial authorization."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread, Event
import unittest
from uuid import uuid7

import grpc
from pg8000.dbapi import connect
from contracts.common.v1 import metadata_pb2 as meta
from contracts.grpc.v1 import content_pb2 as api, content_pb2_grpc as rpc
from contracts.grpc.v1 import iam_pb2_grpc as iam_rpc
from services.content.query_service import Content
from services.content.queries import ContentQueries
from services.content.postgres_store import PostgresContentStore
from services.content.transport import CommandAuthorizer, ContentTransport, DeliverySettings
from services.content.workflow import ContentWorkflow
from services.iam.main import IAM
from services.iam.sessions import Authority, POLICY
from contracts.grpc.v1 import iam_pb2
from services.iam.tests.fixtures import staff_fixture
from services.iam.tests.test_service_access import certificates
from . import test_postgres
from .test_workflow import command
from .go_container import go_container_args, host_go_build_env


class TransportFixture:
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='mis34-reads-')
        self.addCleanup(self.temp.cleanup)
        self.tls = Path(self.temp.name)
        self.command_key_file = os.environ['CONTENT_TEST_COMMAND_KEY_FILE']
        certificates(self.tls)
        for identity in ('content', 'bff'):
            folder = self.tls / identity
            folder.mkdir()
            for source, target in (('ca.crt', 'ca.crt'), (identity + '.key', 'tls.key'), (identity + '.crt', 'tls.crt')):
                (folder / target).write_bytes((self.tls / source).read_bytes())
        def connection():
            return connect(host='127.0.0.1', port=int(os.environ['CONTENT_TEST_PORT']), database='mis_iam',
                           user='mis_iam_app', password=os.environ['CONTENT_TEST_IAM_PASSWORD'], timeout=5)
        self.authority = Authority(connection, secrets.token_bytes(32))
        self.logins = {}
        self.emails = {}
        for role in ('editor', 'admin', 'patient'):
            email = f'{uuid7()}@example.test'
            self.emails[role] = email
            if role == 'patient':
                self.logins[role] = self.authority.register(iam_pb2.RegisterPatientRequest(
                    request_id=str(uuid7()), email=email, password='test-read-password', consent_version=POLICY))
            else:
                staff_fixture(self.authority, email, 'test-read-password', role)
                self.logins[role] = self.authority.sign_in(email, 'test-read-password')
        self.iam = grpc.server(ThreadPoolExecutor(max_workers=4))
        iam_rpc.add_IamServiceServicer_to_server(IAM(self.authority), self.iam)
        def credentials(name):
            return grpc.ssl_server_credentials([((self.tls / (name + '.key')).read_bytes(),
                                                  (self.tls / (name + '.crt')).read_bytes())],
                                               root_certificates=(self.tls / 'ca.crt').read_bytes(), require_client_auth=True)
        self.iam_port = self.iam.add_secure_port('127.0.0.1:0', credentials('iam'))
        self.iam.start()
        self.addCleanup(lambda: self.iam.stop(0).wait())
        self.authorizer = CommandAuthorizer(f'localhost:{self.iam_port}', self.tls / 'content')
        self.addCleanup(self.authorizer.close)
        self.store = PostgresContentStore(getattr(self, 'content_connection', test_postgres.CONNECT))
        self.workflow = ContentWorkflow(self.store, self.authorizer)
        self.loop = asyncio.new_event_loop()
        self.thread = Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        async def start():
            self.server = grpc.aio.server()
            self.service = Content(ContentQueries(self.store), self.authorizer)
            rpc.add_ContentQueryServiceServicer_to_server(self.service, self.server)
            self.port = self.server.add_secure_port('127.0.0.1:0', credentials('content'))
            await self.server.start()
        asyncio.run_coroutine_threadsafe(start(), self.loop).result(10)
        def stop():
            asyncio.run_coroutine_threadsafe(self.server.stop(0), self.loop).result(10)
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
            self.loop.close()
        self.addCleanup(stop)

    def client(self, identity='bff'):
        creds = grpc.ssl_channel_credentials(root_certificates=(self.tls / 'ca.crt').read_bytes(),
                                             private_key=(self.tls / (identity + '.key')).read_bytes(),
                                             certificate_chain=(self.tls / (identity + '.crt')).read_bytes())
        channel = grpc.secure_channel(f'localhost:{self.port}', creds)
        self.addCleanup(channel.close)
        return rpc.ContentQueryServiceStub(channel)

    def create(self):
        cmd = command()
        cmd.metadata.actor.CopyFrom(self.logins['editor'].principal.actor)
        self.assertEqual(self.workflow.execute(cmd).state, meta.OPERATION_STATE_SUCCEEDED)
        return cmd

    def request(self, cmd, role='editor'):
        req = api.GetCurrentArticleRequest(article_id=cmd.metadata.command_id)
        req.context.request_id = str(uuid7())
        req.context.actor.CopyFrom(self.logins[role].principal.actor)
        return req

    def metadata(self, role='editor'):
        return [('cookie', 'portal_session=' + self.logins[role].access_token)]

    def denied(self, method, req, status, **kwargs):
        with self.assertRaises(grpc.RpcError) as caught:
            method(req, timeout=5, **kwargs)
        self.assertEqual(caught.exception.code(), status)

class ReadTransport(TransportFixture, unittest.TestCase):
    def test_editor_self_list_is_authorized_by_owner_and_excludes_other_authors(self):
        cmd = self.create()
        client = self.client()
        req = api.AuthorContentRequest(author_id=self.logins['editor'].principal.actor.subject_id,
                                       limit=20, editorial_only=True)
        req.context.CopyFrom(self.request(cmd).context)
        page = client.ListAuthorContent(req, metadata=self.metadata(), timeout=5)
        self.assertIn(cmd.metadata.command_id, [item['id'] for item in page['items']])
        req.author_id = self.logins['admin'].principal.actor.subject_id
        self.denied(client.ListAuthorContent, req, grpc.StatusCode.PERMISSION_DENIED, metadata=self.metadata())
        req.author_id = self.logins['editor'].principal.actor.subject_id
        req.context.actor.CopyFrom(self.logins['admin'].principal.actor)
        page = client.ListAuthorContent(req, metadata=self.metadata('admin'), timeout=5)
        self.assertIn(cmd.metadata.command_id, [item['id'] for item in page['items']])
        req.context.actor.CopyFrom(self.logins['patient'].principal.actor)
        self.denied(client.ListAuthorContent, req, grpc.StatusCode.PERMISSION_DENIED, metadata=self.metadata('patient'))

    def test_private_history_operation_and_fail_closed(self):
        cmd = self.create()
        client = self.client()
        req = self.request(cmd)
        result = client.GetCurrentArticle(req, metadata=self.metadata(), timeout=5)
        self.assertEqual(result.reference.version, 1)
        self.denied(client.GetPublishedArticle, api.GetPublishedArticleRequest(slug=cmd.create.content.slug), grpc.StatusCode.NOT_FOUND)
        history = api.GetArticleRequest(context=req.context, article=result.reference)
        self.assertEqual(client.GetArticle(history, metadata=self.metadata(), timeout=5), result)
        operation = meta.GetOperationRequest(context=req.context, operation_id=cmd.metadata.operation_id)
        self.assertEqual(client.GetOperation(operation, metadata=self.metadata(), timeout=5).state, meta.OPERATION_STATE_SUCCEEDED)
        operation.context.actor.CopyFrom(self.logins['admin'].principal.actor)
        self.denied(client.GetOperation, operation, grpc.StatusCode.NOT_FOUND, metadata=self.metadata('admin'))
        self.assertEqual(client.GetCurrentArticle(self.request(cmd, 'admin'), metadata=self.metadata('admin'), timeout=5), result)
        self.denied(client.GetCurrentArticle, self.request(cmd, 'patient'), grpc.StatusCode.PERMISSION_DENIED, metadata=self.metadata('patient'))
        self.denied(client.GetCurrentArticle, req, grpc.StatusCode.UNAUTHENTICATED)
        self.denied(client.GetCurrentArticle, self.request(cmd, 'admin'), grpc.StatusCode.UNAUTHENTICATED, metadata=self.metadata())
        self.denied(self.client('screening').GetCurrentArticle, req, grpc.StatusCode.PERMISSION_DENIED, metadata=self.metadata())
        with self.authority.transaction() as cur:
            cur.execute("SELECT count(*) FROM access_audit WHERE audience='content' AND action='getCurrentArticle'")
            self.assertGreaterEqual(cur.fetchone()[0], 3)
        self.authority.end(self.logins['editor'].access_token)
        self.denied(client.GetCurrentArticle, req, grpc.StatusCode.UNAUTHENTICATED, metadata=self.metadata())
        self.iam.stop(0).wait()
        self.denied(client.GetCurrentArticle, self.request(cmd, 'admin'), grpc.StatusCode.UNAVAILABLE, metadata=self.metadata('admin'))

    def test_community_revoked_session_at_consumption(self):
        import json
        from services.content.messaging import ContentConsumer, Record, HEADER, envelope_for
        from services.content.command_auth import sign_record, load_command_key
        cmd = command()
        cmd.community.action, cmd.community.target_id = 'moderateContent', str(uuid7())
        cmd.community.decision, cmd.community.reason, cmd.community.expected_version = 'approve', 'Test', 1
        cmd.metadata.actor.CopyFrom(self.logins['admin'].principal.actor)
        key = load_command_key(self.command_key_file)
        topic = os.environ['CONTENT_TEST_TOPIC_PREFIX'] + '.commands'
        envelope = envelope_for(cmd, 'community')
        record = sign_record(Record(topic, 'community:' + cmd.metadata.command_id, cmd.SerializeToString(),
                                    [(HEADER, json.dumps(envelope).encode())], 0, 0), key)
        handler = ContentConsumer(self.store, self.workflow, command_key=key, topic=topic)
        self.authority.end(self.logins['admin'].access_token)
        handler.handle(record)
        handler.handle(record)
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT outcome FROM community_operations WHERE id=%s', (cmd.metadata.operation_id,))
            outcome = tx.cursor.fetchone()[0]
            self.assertEqual(outcome['error']['code'], 'ACCESS_DENIED')
            self.assertEqual(outcome['resources'], [])
        with self.authority.transaction() as cur:
            cur.execute('SELECT allowed FROM access_audit WHERE command_id=%s', (cmd.metadata.command_id,))
            self.assertEqual(cur.fetchall(), ([False],))

    def test_publication_ban_at_consumption_preserves_session_and_original_outcome(self):
        import json
        from services.content.messaging import ContentConsumer, Record, HEADER, envelope_for, consume_one
        from services.content.command_auth import sign_record, load_command_key
        from confluent_kafka import Producer, Consumer, TopicPartition
        key = load_command_key(self.command_key_file)
        topic = os.environ['CONTENT_TEST_TOPIC_PREFIX'] + '.commands'
        handler = ContentConsumer(self.store, self.workflow, command_key=key, topic=topic)
        for role, entity in (('patient', 'community'), ('editor', 'knowledge_article')):
            login = self.logins[role]
            cmd = command()
            if entity == 'community':
                cmd.community.action, cmd.community.title, cmd.community.body = 'submitTopic', 'Queued', 'Spam'
            cmd.metadata.actor.CopyFrom(login.principal.actor)
            envelope = envelope_for(cmd, entity)
            record = sign_record(Record(topic, entity + ':' + cmd.metadata.command_id, cmd.SerializeToString(),
                                        [(HEADER, json.dumps(envelope).encode())], 0, 0), key)
            producer = Producer({'bootstrap.servers': os.environ['CONTENT_TEST_KAFKA_BROKERS']})
            delivered = []
            producer.produce(topic, key=record.key, value=record.value, headers=record.headers,
                             partition=0, on_delivery=lambda err, msg: delivered.append((err, msg)))
            self.assertEqual(producer.flush(10), 0)
            self.assertEqual(len(delivered), 1)
            self.assertIsNone(delivered[0][0])
            queued = delivered[0][1]  # Broker acknowledged; the consumer has not started yet.
            req = iam_pb2.SetPublicationRestrictionRequest(access_token=self.logins['admin'].access_token,
                request_id=str(uuid7()), subject_id=login.principal.actor.subject_id, active=True, reason='Spam')
            self.authority.set_publication_restriction(req)
            consumer = Consumer({'bootstrap.servers': os.environ['CONTENT_TEST_KAFKA_BROKERS'],
                'group.id': 'ban-test-' + str(uuid7()), 'enable.auto.commit': False})
            try:
                consumer.assign([TopicPartition(topic, queued.partition(), queued.offset())])
                self.assertTrue(consume_one(consumer, handler, timeout=10))
            finally:
                consumer.close()
            handler.handle(record)
            self.assertTrue(self.authority.authenticate(login.access_token).publication_restriction.active)
            with self.store.transaction() as tx:
                if entity == 'community':
                    tx.cursor.execute('SELECT outcome FROM community_operations WHERE id=%s', (cmd.metadata.operation_id,))
                    self.assertEqual(tx.cursor.fetchone()[0]['error']['code'], 'PUBLICATION_BANNED')
                    tx.cursor.execute('SELECT count(*) FROM community_messages WHERE id=%s', (cmd.metadata.command_id,))
                    self.assertEqual(tx.cursor.fetchone()[0], 0)
                else:
                    operation = meta.Operation.FromString(tx.get_operation(cmd.metadata.operation_id).response)
                    self.assertEqual(operation.error.code, 'PUBLICATION_BANNED')
                    self.assertIsNone(tx.get_current(cmd.metadata.command_id))
            req.request_id, req.active = str(uuid7()), False
            self.authority.set_publication_restriction(req)
            handler.handle(record)  # No resurrection after unban.
            with self.authority.transaction() as cur:
                cur.execute('SELECT reason_code FROM access_audit WHERE command_id=%s', (cmd.metadata.command_id,))
                self.assertEqual(cur.fetchall(), (['PUBLICATION_BANNED'],))

    def test_http_bff_commands_and_published_reads(self):
        root = Path(__file__).resolve().parents[3]
        binary = root / '.superpowers/mis34-go' / ('content-http.test.exe' if sys.platform == 'win32' else 'content-http.test')
        env = {**os.environ, **host_go_build_env()}
        local = os.environ.get('COMMUNITY_LOCAL_GO') == '1'
        if not local:
            subprocess.run(['docker', 'run', '--rm', *go_container_args(root),
                        '-e', 'GOOS', '-e', 'GOARCH', '-e', 'CGO_ENABLED',
                        os.environ['CONTENT_TEST_GO_IMAGE'], 'go', 'test', '-c', '-o', '/src/.superpowers/mis34-go/' + binary.name, './app'],
                       check=True, env=env)
        prefix = os.environ['CONTENT_TEST_TOPIC_PREFIX']
        settings = DeliverySettings(True, os.environ['CONTENT_TEST_KAFKA_BROKERS'], prefix + '.commands',
                                    prefix + '.events', prefix + '.dead', prefix + '.http', .1,
                                    command_key_file=self.command_key_file)
        transport = ContentTransport(self.store, self.authorizer, settings)
        stopped = Event()
        workers = [Thread(target=target, args=(stopped,), daemon=True) for target in (transport.consume, transport.publish)]
        for worker in workers: worker.start()
        try:
            args = (['go', 'test', './app', '-v', '-count=1', '-run=^TestCommunityHTTPFlow$'] if local else
                    [str(binary), '-test.v', '-test.run=^(TestCommunityHTTPFlow|TestContentHTTPFlow|TestContentHTTPSelfListRejectionAndResubmission|TestLegacyContentHTTPContract)$', '-test.timeout=120s'])
            subprocess.run(args,
                           cwd=root / 'services/bff', check=True, env={**os.environ,
                           'CONTENT_TEST_COMMAND_KEY_FILE': self.command_key_file,
                           'CONTENT_TEST_LEGACY_MATERIAL': os.environ['CONTENT_TEST_LEGACY_MATERIAL'],
                           'CONTENT_HTTP_ADDRESS': f'localhost:{self.port}', 'CONTENT_HTTP_IAM': f'localhost:{self.iam_port}',
                           'CONTENT_HTTP_TLS': str(self.tls / 'bff'), 'CONTENT_HTTP_EDITOR_EMAIL': self.emails['editor'],
                           'CONTENT_HTTP_PATIENT_EMAIL': self.emails['patient'], 'CONTENT_HTTP_ADMIN_EMAIL': self.emails['admin']})
        finally:
            stopped.set()
            for worker in workers: worker.join(15)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
