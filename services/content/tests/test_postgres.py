"""Run with run_postgres.py: every query uses the real Content app role."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import unittest
from uuid import uuid7

from pg8000.dbapi import DatabaseError
from contracts.common.v1 import metadata_pb2 as meta

from services.content.postgres_store import PostgresContentStore
from services.content.workflow import ContentWorkflow
from services.content.command_auth import sign_record
from .test_delivery import TEST_COMMAND_KEY
from .test_workflow import WorkflowRules, ADMIN, authorize, command

CONNECT = None  # Bound by the disposable runner, never by production configuration.


class PostgresWorkflow(WorkflowRules, unittest.TestCase):
    def make_store(self):
        return PostgresContentStore(CONNECT)

    def test_reopening_store_keeps_current_revision_and_original_snapshot(self):
        mid, _ = self.create()
        self.publish(mid)
        reopened = self.make_store()
        with reopened.transaction() as tx:
            self.assertTrue(tx.get_current(mid).is_public)
            self.assertEqual(tx.get_revision(mid, 1).status, 'draft')

    def test_application_cannot_modify_or_delete_saved_revisions(self):
        mid, _ = self.create()
        for query in ('UPDATE material_versions SET title=\'tampered\' WHERE material_id=%s',
                      'DELETE FROM material_versions WHERE material_id=%s'):
            with self.assertRaises(DatabaseError):
                with CONNECT() as db:
                    db.cursor().execute(query, (mid,))

    def test_outbox_failure_rolls_back_every_write_and_allows_retry(self):
        @contextmanager
        def failing():
            with self.store.transaction() as tx:
                append = tx.append_event
                def fail(event):
                    append(event)
                    raise OSError('simulated failure after outbox insert')
                tx.append_event = fail
                yield tx
        wrapper = type('FailingStore', (), {'transaction': staticmethod(failing)})()
        cmd = command()
        with self.assertRaises(OSError):
            ContentWorkflow(wrapper, authorize).execute(cmd)
        self.assertIsNone(self.current(cmd.metadata.command_id))
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(cmd.metadata.operation_id))
            self.assertIsNone(tx.get_receipt(cmd.metadata.command_id))
        with CONNECT() as db:
            cur = db.cursor()
            cur.execute('SELECT count(*) FROM outbox_events WHERE operation_id=%s', (cmd.metadata.operation_id,))
            self.assertEqual(cur.fetchone()[0], 0)
        self.execute(cmd)

    def test_operation_failure_also_rolls_back_revision_event_and_slug_reservation(self):
        @contextmanager
        def failing():
            with self.store.transaction() as tx:
                save = tx.save_operation
                def fail(operation):
                    save(operation)
                    raise OSError('simulated failure after operation insert')
                tx.save_operation = fail
                yield tx
        wrapper = type('FailingStore', (), {'transaction': staticmethod(failing)})()
        cmd = command()
        with self.assertRaises(OSError):
            ContentWorkflow(wrapper, authorize).execute(cmd)
        with CONNECT() as db:
            cur = db.cursor()
            for table in ('materials', 'material_slug_history'):
                cur.execute(f'SELECT count(*) FROM {table} WHERE slug=%s', (cmd.create.content.slug,))
                self.assertEqual(cur.fetchone()[0], 0)
        self.execute(cmd)

    def test_identity_conflict_leaves_no_partial_material_or_slug_claim(self):
        _, first = self.create()
        conflict = command()
        conflict.create.content.editorial_code = first.create.content.editorial_code
        self.execute(conflict, code='MATERIAL_IDENTITY_CONFLICT')
        self.assertIsNone(self.current(conflict.metadata.command_id))
        retry = command()
        retry.create.content.slug = conflict.create.content.slug
        self.execute(retry)

    def test_concurrent_publications_have_one_winner_and_one_current_version(self):
        mid, _ = self.create()
        self.execute(command('submit_for_review', mid, 1))
        self.execute(command('approve', mid, 2, actor=ADMIN))
        commands = [command('publish', mid, 3, actor=ADMIN) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.workflow.execute, commands))
        self.assertEqual(sorted(x.state for x in results), [meta.OPERATION_STATE_SUCCEEDED, meta.OPERATION_STATE_REJECTED])
        self.assertEqual(self.current(mid).version, 4)
        with CONNECT() as db:
            cur = db.cursor()
            cur.execute('SELECT count(*) FROM material_versions WHERE material_id=%s AND version=4', (mid,))
            self.assertEqual(cur.fetchone()[0], 1)

    def test_pre_migration_rows_survive_and_do_not_gain_fabricated_publication_dates(self):
        mid = os.environ['CONTENT_TEST_LEGACY_MATERIAL']
        self.assertEqual(self.revision(mid, 1).content.title, 'Legacy draft')
        self.assertEqual(self.revision(mid, 1).content.sources[0].title, 'Legacy source')
        self.assertEqual(self.revision(mid, 1).content.source_version, '')
        current = self.current(mid)
        self.assertEqual(current.version, 2)
        self.assertEqual(current.content.source_version, '')
        self.assertIsNone(current.published_at)
        self.assertFalse(current.is_public)

    def test_legacy_inbox_ids_remain_reserved(self):
        cmd = command()
        cmd.metadata.command_id = os.environ['CONTENT_TEST_LEGACY_COMMAND']
        self.execute(cmd, code='COMMAND_ID_CONFLICT')
        cmd.metadata.command_id = str(uuid7())
        cmd.metadata.operation_id = os.environ['CONTENT_TEST_LEGACY_OPERATION']
        self.execute(cmd, code='OPERATION_OUTCOME_UNAVAILABLE')

    def test_sources_are_restored_from_the_immutable_snapshot(self):
        mid, _ = self.create()
        snapshot = self.current(mid).to_article()
        snapshot.content.sources[0].title = 'caller mutation'
        self.assertEqual(self.current(mid).content.sources[0].title, 'Источник')

    def test_infrastructure_schema_fixture_uses_the_current_revision_pointer(self):
        path = Path(__file__).resolve().parents[3] / 'infra/db/tests/content.sql'
        with CONNECT() as db:
            db.cursor().execute(path.read_text(encoding='utf-8'))
            db.rollback()


class DeliveryPostgres(unittest.TestCase):
    def test_null_uuid_header_is_dead_lettered_and_does_not_block_the_next_command(self):
        from dataclasses import replace
        from services.content.messaging import HEADER
        import json
        record = self.record(command())
        header = json.loads(record.headers[0][1])
        header['id'] = None
        handler = self.Consumer(self.store, self.workflow)
        malformed = sign_record(replace(record, headers=[(HEADER, json.dumps(header).encode())]), TEST_COMMAND_KEY)
        self.assertIsNone(handler.handle(malformed))
        next_command = command()
        self.assertEqual(handler.handle(self.record(next_command)).state, meta.OPERATION_STATE_SUCCEEDED)
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT code FROM content_dead_letters WHERE source_offset=%s', (record.offset,))
            self.assertEqual(tx.cursor.fetchone(), ['INVALID_MESSAGE'])
    def setUp(self):
        from functools import partial
        from services.content.messaging import ContentConsumer
        from services.content.outbox import OutboxPublisher, PublishFailure
        self.Consumer = partial(ContentConsumer, command_key=TEST_COMMAND_KEY)
        self.Publisher, self.PublishFailure = OutboxPublisher, PublishFailure
        self.store = PostgresContentStore(CONNECT)
        self.workflow = ContentWorkflow(self.store, authorize)
        with CONNECT() as db:
            cur = db.cursor()
            cur.execute('UPDATE outbox_events SET published_at=now() WHERE published_at IS NULL AND quarantined_at IS NULL')
            cur.execute('UPDATE content_dead_letters SET published_at=now() WHERE published_at IS NULL AND quarantined_at IS NULL')
            db.commit()

    def record(self, cmd):
        from .test_delivery import record_for
        from uuid import UUID
        return record_for(cmd, offset=UUID(cmd.metadata.command_id).int % (1 << 31))

    def test_unsigned_command_cannot_impersonate_a_live_administrator(self):
        from dataclasses import replace
        from services.content.messaging import HEADER

        original = command()
        self.workflow.execute(original)
        mid = original.metadata.command_id
        forged = command('delete', mid, 1, actor=ADMIN)
        record = self.record(forged)
        record = replace(record, headers=[pair for pair in record.headers if pair[0] == HEADER])
        checks = []
        def checked(request):
            checks.append(request.action)
            return authorize(request)
        consumer = self.Consumer(self.store, ContentWorkflow(self.store, checked))
        self.assertIsNone(consumer.handle(record))
        self.assertEqual(checks, [])
        with self.store.transaction() as tx:
            self.assertFalse(tx.get_current(mid).deleted)
            self.assertEqual(tx.get_current(mid).version, 1)
            self.assertIsNone(tx.get_operation(forged.metadata.operation_id))
            self.assertIsNone(tx.get_receipt(forged.metadata.command_id))
            tx.cursor.execute('SELECT code,operation_id FROM content_dead_letters WHERE source_offset=%s',
                              (record.offset,))
            self.assertEqual(tx.cursor.fetchone(), ['UNAUTHENTICATED_COMMAND', None])

    def test_captured_signature_cannot_reserve_ids_for_a_forged_delete(self):
        from dataclasses import replace
        from services.content.command_auth import COMMAND_SIGNATURE_HEADER

        original = command()
        self.workflow.execute(original)
        mid = original.metadata.command_id
        captured = self.record(command('delete', mid, 1, actor=ADMIN))
        signature = dict(captured.headers)[COMMAND_SIGNATURE_HEADER]
        forged = command('delete', mid, 1, actor=ADMIN)
        authentic = self.record(forged)
        attack = replace(authentic, headers=[(key, signature if key == COMMAND_SIGNATURE_HEADER else value)
                                            for key, value in authentic.headers])
        checks = []
        def checked(request):
            checks.append(request.action)
            return authorize(request)
        consumer = self.Consumer(self.store, ContentWorkflow(self.store, checked))
        self.assertIsNone(consumer.handle(attack))
        self.assertEqual(checks, [])
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(forged.metadata.operation_id))
            self.assertIsNone(tx.get_receipt(forged.metadata.command_id))
            self.assertEqual(tx.get_current(mid).version, 1)
        result = consumer.handle(replace(authentic, offset=authentic.offset + 1))
        self.assertEqual(result.state, meta.OPERATION_STATE_SUCCEEDED)
        self.assertEqual(checks, ['deleteArticle'])

    def test_protocol_rejection_saves_outcome_and_dlq_once(self):
        from dataclasses import replace
        from services.content.messaging import HEADER
        import json
        cmd = command()
        record = self.record(cmd)
        header = json.loads(record.headers[0][1])
        header['version'] = 9
        record = sign_record(replace(record, headers=[(HEADER, json.dumps(header).encode())]), TEST_COMMAND_KEY)
        consumer = self.Consumer(self.store, self.workflow)
        result = consumer.handle(record)
        self.assertEqual(result.error.code, 'ENVELOPE_MISMATCH')
        self.assertEqual(consumer.handle(record), result)
        with self.store.transaction() as tx:
            self.assertIsNotNone(tx.get_operation(cmd.metadata.operation_id))
            self.assertIsNone(tx.get_current(cmd.metadata.command_id))
            tx.cursor.execute('SELECT count(*) FROM content_dead_letters WHERE source_offset=%s', (record.offset,))
            self.assertEqual(tx.cursor.fetchone()[0], 1)

    def test_kafka_update_cannot_erase_source_version(self):
        original = command()
        consumer = self.Consumer(self.store, self.workflow)
        self.assertEqual(consumer.handle(self.record(original)).state, meta.OPERATION_STATE_SUCCEEDED)
        mid = original.metadata.command_id
        cmd = command('update', mid, 1)
        cmd.update.content.CopyFrom(original.create.content)
        cmd.update.content.ClearField('source_version')
        record = self.record(cmd)
        result = consumer.handle(record)
        self.assertEqual(result.state, meta.OPERATION_STATE_REJECTED)
        self.assertEqual(result.error.code, 'INVALID_MATERIAL')
        self.assertEqual(consumer.handle(record), result)
        with self.store.transaction() as tx:
            current = tx.get_current(mid)
            self.assertEqual(current.version, 1)
            self.assertEqual(current.content.source_version, '1.0')
            self.assertIsNone(tx.get_revision(mid, 2))
            tx.cursor.execute('SELECT count(*) FROM outbox_events WHERE operation_id=%s',
                              (cmd.metadata.operation_id,))
            self.assertEqual(tx.cursor.fetchone()[0], 0)
            tx.cursor.execute('SELECT code,operation_id::text FROM content_dead_letters WHERE source_offset=%s',
                              (record.offset,))
            self.assertEqual(list(tx.cursor.fetchall()), [['INVALID_MATERIAL', cmd.metadata.operation_id]])

    def test_signed_kafka_command_with_invalid_source_port_is_rejected(self):
        cmd = command()
        cmd.create.content.sources[0].url = 'https://example.org:bad/reference'
        consumer = self.Consumer(self.store, self.workflow)
        record = self.record(cmd)
        result = consumer.handle(record)
        self.assertEqual(result.state, meta.OPERATION_STATE_REJECTED)
        self.assertEqual(result.error.code, 'INVALID_SOURCE')
        self.assertEqual(consumer.handle(record), result)
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_current(cmd.metadata.command_id))
            tx.cursor.execute('SELECT count(*) FROM outbox_events WHERE operation_id=%s',
                              (cmd.metadata.operation_id,))
            self.assertEqual(tx.cursor.fetchone()[0], 0)
            tx.cursor.execute('SELECT code,operation_id::text FROM content_dead_letters WHERE source_offset=%s',
                              (record.offset,))
            self.assertEqual(list(tx.cursor.fetchall()), [['INVALID_SOURCE', cmd.metadata.operation_id]])

    def test_untrustworthy_identity_gets_dlq_without_invented_operation(self):
        from dataclasses import replace
        record = sign_record(replace(self.record(command()), value=b'invalid protobuf'), TEST_COMMAND_KEY)
        consumer = self.Consumer(self.store, self.workflow)
        self.assertIsNone(consumer.handle(record))
        self.assertIsNone(consumer.handle(record))
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT code,operation_id FROM content_dead_letters WHERE source_offset=%s', (record.offset,))
            self.assertEqual(tx.cursor.fetchone(), ['INVALID_MESSAGE', None])

    def test_unavailable_iam_rolls_back_and_redelivery_succeeds(self):
        def unavailable(_):
            raise OSError('simulated unavailable IAM')
        cmd = command()
        with self.assertRaises(OSError):
            self.Consumer(self.store, ContentWorkflow(self.store, unavailable)).handle(self.record(cmd))
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(cmd.metadata.operation_id))
        result = self.Consumer(self.store, self.workflow).handle(self.record(cmd))
        self.assertEqual(result.state, meta.OPERATION_STATE_SUCCEEDED)

    def test_terminal_internal_failure_records_failed_operation(self):
        class BrokenWorkflow(ContentWorkflow):
            def _apply(self, *args, **kwargs):
                raise RuntimeError('simulated permanent command failure')
        cmd = command()
        result = self.Consumer(self.store, BrokenWorkflow(self.store, authorize)).handle(self.record(cmd))
        self.assertEqual(result.state, meta.OPERATION_STATE_FAILED)
        self.assertEqual(result.error.code, 'COMMAND_FAILED')
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_current(cmd.metadata.command_id))
            self.assertIsNotNone(tx.get_receipt(cmd.metadata.command_id))

    def test_database_commit_precedes_offset_commit_and_retry_does_not_duplicate_event(self):
        from services.content.messaging import consume_one
        cmd = command()
        record = self.record(cmd)
        outer = self
        class Message:
            def error(self): return None
            def topic(self): return record.topic
            def key(self): return record.key.encode()
            def value(self): return record.value
            def headers(self): return record.headers
            def partition(self): return record.partition
            def offset(self): return record.offset
        class Client:
            def poll(self, timeout): return Message()
            def commit(self, **kwargs):
                with outer.store.transaction() as tx:
                    outer.assertIsNotNone(tx.get_operation(cmd.metadata.operation_id))
                raise OSError('simulated offset commit failure')
        consumer = self.Consumer(self.store, self.workflow)
        with self.assertRaises(OSError):
            consume_one(Client(), consumer)
        consumer.handle(record)
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT count(*) FROM outbox_events WHERE operation_id=%s', (cmd.metadata.operation_id,))
            self.assertEqual(tx.cursor.fetchone()[0], 1)

    def test_failure_after_broker_ack_resends_same_event_id(self):
        cmd = command()
        self.workflow.execute(cmd)
        sent = []
        def ack_then_crash(*args):
            sent.append(args)
            raise OSError('simulated crash after ack')
        with self.assertRaises(OSError):
            self.Publisher(self.store, ack_then_crash).publish_one()
        self.assertTrue(self.Publisher(self.store, lambda *args: sent.append(args)).publish_one())
        self.assertEqual(sent[0], sent[1])
        self.assertFalse(self.Publisher(self.store, lambda *args: sent.append(args)).publish_one())

    def test_multiple_publishers_preserve_material_version_order(self):
        cmd = command()
        self.workflow.execute(cmd)
        self.workflow.execute(command('submit_for_review', cmd.metadata.command_id, 1))
        versions = []
        def send(topic, key, value, headers):
            from contracts.events.v1.content_pb2 import ContentEvent
            versions.append(ContentEvent.FromString(value).metadata.entity_version)
        publishers = [self.Publisher(self.store, send) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertTrue(all(pool.map(lambda p: p.publish_one(), publishers)))
        self.assertEqual(versions, [1, 2])

    def test_dead_letter_is_published_while_events_keep_arriving(self):
        from datetime import UTC, datetime, timedelta
        import json
        from contracts.events.v1.content_pb2 import ContentEvent

        start = datetime(2026, 1, 1, tzinfo=UTC)
        cmd = command()
        ContentWorkflow(self.store, authorize, clock=lambda: start).execute(cmd)
        offset = self.record(command()).offset
        with self.store.transaction() as tx:
            tx.cursor.execute('''INSERT INTO content_dead_letters
                (source_topic,source_partition,source_offset,code,operation_id,occurred_at)
                VALUES ('dev.content.commands.v1',0,%s,'INVALID_MESSAGE',%s,%s)''',
                              (offset, cmd.metadata.operation_id, start + timedelta(seconds=1)))
        ContentWorkflow(self.store, authorize, clock=lambda: start + timedelta(seconds=2)).execute(
            command('submit_for_review', cmd.metadata.command_id, 1))

        sent = []
        for i in range(3):
            # Keep events available on every attempt, including after a restart.
            ContentWorkflow(self.store, authorize, clock=lambda: start + timedelta(seconds=3+i)).execute(command())
            publisher = self.Publisher(self.store, lambda *args: sent.append(args))
            self.assertTrue(publisher.publish_one())
        self.assertEqual([row[0] for row in sent], [publisher.topic, publisher.dead_topic, publisher.topic])
        self.assertEqual(json.loads(sent[1][2]), dict(topic='dev.content.commands.v1', partition=0,
                         offset=offset, code='INVALID_MESSAGE', operation_id=cmd.metadata.operation_id))
        self.assertEqual([ContentEvent.FromString(row[2]).metadata.entity_version
                          for row in (sent[0], sent[2])], [1, 2])
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT published_at IS NOT NULL FROM content_dead_letters WHERE source_offset=%s',
                              (offset,))
            self.assertEqual(tx.cursor.fetchone(), [True])

    def test_event_is_published_while_dead_letters_keep_arriving(self):
        from datetime import UTC, datetime, timedelta

        start = datetime(2026, 1, 1, tzinfo=UTC)
        offset = self.record(command()).offset
        with self.store.transaction() as tx:
            tx.cursor.execute('''INSERT INTO content_dead_letters
                (source_topic,source_partition,source_offset,code,occurred_at)
                VALUES ('dev.content.commands.v1',0,%s,'INVALID_MESSAGE',%s)''', (offset, start))
        ContentWorkflow(self.store, authorize, clock=lambda: start + timedelta(seconds=1)).execute(command())

        topics = []
        for i in range(3):
            with self.store.transaction() as tx:
                tx.cursor.execute('''INSERT INTO content_dead_letters
                    (source_topic,source_partition,source_offset,code,occurred_at)
                    VALUES ('dev.content.commands.v1',0,%s,'INVALID_MESSAGE',%s)''',
                                  (offset+i+1, start + timedelta(seconds=2+i)))
            publisher = self.Publisher(self.store, lambda topic, *args: topics.append(topic))
            self.assertTrue(publisher.publish_one())
        self.assertEqual(topics, [publisher.dead_topic, publisher.topic, publisher.dead_topic])

    def assert_other_queue_progresses_on_retryable_failure(self, *, dead_fails):
        from datetime import UTC, datetime, timedelta

        start = datetime(2026, 1, 1, tzinfo=UTC)
        cmd = command()
        ContentWorkflow(self.store, authorize, clock=lambda: start + timedelta(seconds=int(dead_fails))).execute(cmd)
        offset = self.record(command()).offset
        with self.store.transaction() as tx:
            tx.cursor.execute('''INSERT INTO content_dead_letters
                (source_topic,source_partition,source_offset,code,occurred_at)
                VALUES ('dev.content.commands.v1',0,%s,'INVALID_MESSAGE',%s)''',
                              (offset, start + timedelta(seconds=int(not dead_fails))))

        sent = []
        def publish(topic, *args):
            if topic == ('dev.content.dead.v1' if dead_fails else 'dev.content.events.v1'):
                raise self.PublishFailure('29')
            sent.append(topic)
        with self.assertRaises(self.PublishFailure) as caught:
            self.Publisher(self.store, publish).publish_one()
        self.assertEqual(caught.exception.code, '29')
        self.assertEqual(sent, ['dev.content.events.v1' if dead_fails else 'dev.content.dead.v1'])
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT published_at IS NOT NULL,quarantined_at,publish_error '
                              'FROM outbox_events WHERE entity_id=%s', (cmd.metadata.command_id,))
            self.assertEqual(tx.cursor.fetchone(), [dead_fails, None, None])
            tx.cursor.execute('SELECT published_at IS NOT NULL,quarantined_at,publish_error '
                              'FROM content_dead_letters WHERE source_offset=%s', (offset,))
            self.assertEqual(tx.cursor.fetchone(), [not dead_fails, None, None])

    def test_dead_letter_topic_failure_does_not_block_events(self):
        self.assert_other_queue_progresses_on_retryable_failure(dead_fails=True)

    def test_event_topic_failure_does_not_block_dead_letters(self):
        self.assert_other_queue_progresses_on_retryable_failure(dead_fails=False)

    def test_permanent_publish_failure_quarantines_entity_without_skipping_its_version(self):
        cmd = command()
        self.workflow.execute(cmd)
        self.workflow.execute(command('submit_for_review', cmd.metadata.command_id, 1))
        def denied(*args):
            raise self.PublishFailure('MESSAGE_TOO_LARGE', permanent=True)
        self.assertTrue(self.Publisher(self.store, denied).publish_one())
        self.assertFalse(self.Publisher(self.store, lambda *args: self.fail('later version must be blocked')).publish_one())

    def test_kafka_topic_failures_retry_the_same_event_before_later_versions(self):
        from confluent_kafka import KafkaError
        from contracts.events.v1.content_pb2 import ContentEvent
        from services.content.outbox import KafkaPublisher

        cmd = command()
        mid = cmd.metadata.command_id
        self.workflow.execute(cmd)
        self.workflow.execute(command('submit_for_review', mid, 1))
        codes = (KafkaError.TOPIC_AUTHORIZATION_FAILED, KafkaError.TOPIC_EXCEPTION)
        outcomes = iter([KafkaError(code) for code in codes] + [None, None])
        attempted = []

        class Producer:
            def produce(self, topic, *, value, on_delivery, **kwargs):
                attempted.append(value)
                on_delivery(next(outcomes), None)

            def flush(self, timeout):
                return 0

        publisher = self.Publisher(self.store, KafkaPublisher(Producer()))
        for code in codes:
            with self.assertRaises(self.PublishFailure) as caught:
                publisher.publish_one()
            self.assertEqual(caught.exception.code, str(code))
            self.assertFalse(caught.exception.permanent)
            with self.store.transaction() as tx:
                tx.cursor.execute('SELECT published_at,quarantined_at,publish_error FROM outbox_events WHERE entity_id=%s',
                                  (mid,))
                self.assertEqual(list(tx.cursor.fetchall()), [[None, None, None], [None, None, None]])

        self.assertTrue(publisher.publish_one())
        self.assertTrue(publisher.publish_one())
        self.assertFalse(publisher.publish_one())
        self.assertEqual(attempted[:3], [attempted[0]] * 3)
        self.assertEqual([ContentEvent.FromString(value).metadata.entity_version for value in attempted], [1, 1, 1, 2])

    def test_publisher_recovers_records_quarantined_by_older_topic_error_handling(self):
        from dataclasses import replace

        cmd = command()
        self.workflow.execute(cmd)
        record = replace(self.record(cmd), value=b'invalid protobuf')
        self.Consumer(self.store, self.workflow).handle(record)
        with self.store.transaction() as tx:
            tx.cursor.execute("UPDATE outbox_events SET quarantined_at=now(),publish_error='29' WHERE entity_id=%s",
                              (cmd.metadata.command_id,))
            tx.cursor.execute("UPDATE content_dead_letters SET quarantined_at=now(),publish_error='17' WHERE source_offset=%s",
                              (record.offset,))

        topics = []
        publisher = self.Publisher(self.store, lambda topic, *args: topics.append(topic))
        self.assertTrue(publisher.publish_one())
        self.assertTrue(publisher.publish_one())
        self.assertFalse(publisher.publish_one())
        self.assertEqual(topics, [publisher.topic, publisher.dead_topic])
        with self.store.transaction() as tx:
            tx.cursor.execute('SELECT published_at IS NOT NULL,quarantined_at,publish_error FROM outbox_events WHERE entity_id=%s',
                              (cmd.metadata.command_id,))
            self.assertEqual(tx.cursor.fetchone(), [True, None, None])
            tx.cursor.execute('SELECT published_at IS NOT NULL,quarantined_at,publish_error FROM content_dead_letters WHERE source_offset=%s',
                              (record.offset,))
            self.assertEqual(tx.cursor.fetchone(), [True, None, None])
