"""Exact PDF corpus through real HTTP BFF, IAM, Kafka, PostgreSQL and gRPC."""
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from urllib.error import HTTPError

from pg8000.dbapi import connect
from contracts.events.v1.content_pb2 import ContentEvent
from contracts.grpc.v1 import content_pb2 as api
from services.content.corpus import load_corpus
from services.content.import_materials import HttpAPI, Importer, ImportFailure
from services.content.transport import ContentTransport, DeliverySettings
from .test_read_transport import TransportFixture
from .go_container import go_container_args, host_go_build_env

ROOT = Path(__file__).resolve().parents[3]


class CorpusIntegration(TransportFixture, unittest.TestCase):
    def setUp(self):
        self.content_connection = lambda: connect(host='127.0.0.1', port=int(os.environ['CONTENT_TEST_PORT']),
            database='mis_content_corpus', user='mis_content_app', password=os.environ['CONTENT_TEST_PASSWORD'], timeout=5)
        super().setUp()

    def test_corpus_recovery_repetition_attribution_and_public_http_grpc(self):
        binary = ROOT / '.superpowers/mis34-go' / ('content-import.test.exe' if sys.platform == 'win32' else 'content-import.test')
        build_env = {**os.environ, **host_go_build_env()}
        subprocess.run(['docker', 'run', '--rm', *go_container_args(ROOT),
                        '-e', 'GOOS', '-e', 'GOARCH', '-e', 'CGO_ENABLED', os.environ['CONTENT_TEST_GO_IMAGE'],
                        'go', 'test', '-c', '-o', '/src/.superpowers/mis34-go/' + binary.name, './app'], check=True, env=build_env)
        prefix = os.environ['CONTENT_TEST_TOPIC_PREFIX']
        # Dedicated topics keep the corpus and the delivery-recovery fixture separate.
        from confluent_kafka.admin import AdminClient, NewTopic
        brokers = os.environ['CONTENT_TEST_KAFKA_BROKERS']
        admin = AdminClient({'bootstrap.servers': brokers, 'log_level': 0})
        topics = [prefix + '.corpus.' + tail for tail in ('commands', 'events', 'dead')]
        for future in admin.create_topics([NewTopic(topic, 2, 1) for topic in topics]).values(): future.result(timeout=15)
        settings = DeliverySettings(True, brokers, *topics, prefix + '.corpus', .1,
                                    command_key_file=self.command_key_file)
        transport, stopped = ContentTransport(self.store, self.authorizer, settings), Event()
        workers = [Thread(target=target, args=(stopped,), daemon=True) for target in (transport.consume, transport.publish)]
        for worker in workers: worker.start()
        ready = self.tls / 'bff.address'
        output = (self.tls / 'bff.log').open('w', encoding='utf-8')
        process = subprocess.Popen([str(binary), '-test.v', '-test.run=^TestServeContentImporter$', '-test.timeout=200s'],
            cwd=ROOT / 'services/bff', stdout=output, stderr=subprocess.STDOUT, env={**os.environ,
            'CONTENT_TEST_COMMAND_KEY_FILE': self.command_key_file,
            'CONTENT_HTTP_ADDRESS': f'localhost:{self.port}', 'CONTENT_HTTP_IAM': f'localhost:{self.iam_port}',
            'CONTENT_HTTP_TLS': str(self.tls / 'bff'), 'CONTENT_IMPORT_TEST_ENDPOINT': str(ready),
            'CONTENT_TEST_TOPIC_PREFIX': prefix + '.corpus'})
        try:
            until = monotonic() + 20
            while not ready.exists():
                if process.poll() is not None or monotonic() > until:
                    self.fail('BFF import fixture did not start: ' + (self.tls / 'bff.log').read_text(encoding='utf-8'))
                sleep(.1)
            client = HttpAPI(ready.read_text(encoding='utf-8'))
            for role in ('editor', 'admin'): client.login(role, self.emails[role], 'test-read-password')
            corpus, state = load_corpus(), self.tls / 'import.sqlite3'
            # The real BFF commits/acknowledges the create, but the client sees
            # a transient 503. Retrying must recover that same command, leaving
            # exactly twenty events and four revisions per material below.
            open_http = client.opener.open
            lost_ack = []
            def unavailable_after_acceptance(request, *args, **kwargs):
                response = open_http(request, *args, **kwargs)
                if request.method == 'POST' and request.full_url.endswith('/api/v1/content/materials'):
                    lost_ack.append(response.status)
                    response.close()
                    client.opener.open = open_http
                    raise HTTPError(request.full_url, 503, 'Simulated lost receipt', {}, None)
                return response
            client.opener.open = unavailable_after_acceptance
            send = client.send
            def lose_approval_receipt(*args):
                receipt = send(*args)
                if args[1] == 'approve':
                    client.send = send
                    raise ImportFailure('SIMULATED_LOST_HTTP_RECEIPT')
                return receipt
            client.send = lose_approval_receipt
            with self.assertRaises(ImportFailure) as caught: Importer(client, state, corpus).run()
            self.assertEqual(caught.exception.code, 'SIMULATED_LOST_HTTP_RECEIPT',
                             (self.tls / 'bff.log').read_text(encoding='utf-8'))
            self.assertEqual(lost_ack, [202])
            # A fresh client/new IAM sessions must recover the original durable intent.
            client = HttpAPI(client.base_url)
            for role in ('editor', 'admin'): client.login(role, self.emails[role], 'test-read-password')
            result = Importer(client, state, corpus).run()
            self.assertEqual(len(result), 5)
            self.assertEqual([r['version'] for r in result], [4] * 5)
            before = len(self.store.outbox_events())
            self.assertEqual(Importer(client, state, corpus).run(), result)
            self.assertEqual(len(self.store.outbox_events()), before)
            self.assertEqual(before, 20)
            grpc_client = self.client()
            for material, reference in zip(corpus, result):
                current = client.current(reference['material_id'])
                self.assertEqual(current['content'], material.content)
                self.assertEqual(current['author_id'], self.logins['editor'].principal.actor.subject_id)
                self.assertEqual(current['reviewer']['subject_id'], self.logins['admin'].principal.actor.subject_id)
                self.assertTrue(current['reviewed_at'] and current['published_at'])
                if material.content['kind'] == 'article':
                    article = grpc_client.GetPublishedArticle(api.GetPublishedArticleRequest(slug=material.content['slug']), timeout=5)
                    self.assertEqual(article.content.body_markdown, material.content['body_markdown'])
                    self.assertEqual(article.reference.version, 4)
                else:
                    route = grpc_client.GetDoctorRoute(api.GetDoctorRouteRequest(), timeout=5)
                    self.assertEqual(route.body_markdown, material.content['body_markdown'])
                    self.assertEqual(route.version, 4)
            listing = grpc_client.ListPublishedArticles(api.ListPublishedArticlesRequest(), timeout=5)
            self.assertEqual((listing.total, len(listing.articles)), (4, 4))
            self.assertEqual({a.slug for a in listing.articles}, {m.content['slug'] for m in corpus[:4]})
            events = [ContentEvent.FromString(raw) for raw in self.store.outbox_events()]
            self.assertEqual(len({e.metadata.event_id for e in events}), 20)
            self.assertEqual(sum(e.metadata.entity_type == 'doctor_route' for e in events), 4)
            self.assertNotIn(b'portal_session', state.read_bytes())
        finally:
            ready.with_name(ready.name + '.stop').write_text('stop', encoding='ascii')
            try: process.wait(15)
            except subprocess.TimeoutExpired: process.terminate(); process.wait(10)
            output.close()
            stopped.set()
            for worker in workers: worker.join(15)
        self.assertEqual(process.returncode, 0, (self.tls / 'bff.log').read_text(encoding='utf-8'))
        self.assertTrue(all(not worker.is_alive() for worker in workers))
