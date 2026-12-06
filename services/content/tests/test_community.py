"""Persisted reply publication, deletion, redelivery and pending-topic compatibility."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import Mock
from uuid import uuid7

from contracts.grpc.v1 import content_pb2, iam_pb2 as iam
from services.content import community, community_reads
from services.content.postgres_store import PostgresContentStore
from . import test_postgres
from .test_workflow import command


class Community(unittest.TestCase):
    def setUp(self):
        self.store = PostgresContentStore(test_postgres.CONNECT)
        self.actor = str(uuid7())

    def authorize(self, req):
        now = datetime.now(UTC)
        result = iam.AccessDecision(allowed=True)
        result.evaluated_at.FromDatetime(now)
        result.expires_at.FromDatetime(now + timedelta(seconds=5))
        return result

    def cmd(self, action, target='', **values):
        cmd = command()
        cmd.metadata.actor.subject_id = self.actor
        cmd.community.action, cmd.community.target_id = action, target
        for field, value in values.items():
            setattr(cmd.community, field, value)
        return cmd

    def run_command(self, cmd, authorize=None):
        with self.store.transaction() as tx:
            community.execute(tx, cmd, authorize or self.authorize)
        return self.query('SELECT outcome FROM community_operations WHERE id=%s', cmd.metadata.operation_id)[0][0]

    def query(self, sql, *params):
        with self.store.transaction() as tx:
            tx.cursor.execute(sql, params)
            return tx.cursor.fetchall()

    def topic(self, published=True):
        cmd = self.cmd('submitTopic', title='A topic', body='First message')
        outcome = self.run_command(cmd)
        self.assertEqual(outcome['state'], 'succeeded')
        if published:
            self.run_command(self.cmd('moderateContent', outcome['resources'][1]['resource_id'],
                                     decision='approve', expected_version=1, reason='Approved'))
        return cmd.metadata.command_id, outcome

    def test_reads_mark_only_the_viewers_messages(self):
        topic, _ = self.topic()
        author = self.actor
        self.actor = str(uuid7())
        self.run_command(self.cmd('submitPost', topic, body='Another author'))
        service, context = Mock(), Mock()
        service.queries.store = self.store
        context.auth_context.return_value = {'x509_common_name': [b'bff']}
        for viewer in (None, author, self.actor):
            for action in ('listTopics', 'getTopic', 'listPosts'):
                with self.subTest(viewer=viewer, action=action):
                    req = content_pb2.CommunityQuery(action=action, id=topic, limit=100)
                    service.authenticate.reset_mock()
                    if viewer:
                        req.context.actor.subject_id = viewer
                    result = community_reads.read(service, req, context)
                    if viewer:
                        service.authenticate.assert_called_once_with(req, context)
                    else:
                        service.authenticate.assert_not_called()
                    msg = result if action == 'getTopic' else next(
                        item for item in result['items'] if item['topic_id'] == topic)
                    self.assertIs(msg['is_own'], viewer == (self.actor if action == 'listPosts' else author))
                    self.assertNotIn('author_id', msg)

    def test_only_topics_need_approval_and_reply_redelivery_is_a_noop(self):
        topic, _ = self.topic(False)
        self.assertIsNone(self.query('SELECT published_at FROM community_messages WHERE id=%s', topic)[0][0])
        rejected = self.run_command(self.cmd('submitPost', topic, body='Not yet'))
        self.assertEqual(rejected['error']['code'], 'NOT_FOUND')
        topic, _ = self.topic()
        cmd = self.cmd('submitPost', topic, body='Immediately visible')
        outcome = self.run_command(cmd)
        self.assertEqual(outcome['state'], 'succeeded')
        self.assertEqual(len(outcome['resources']), 1)
        self.assertEqual(outcome['resources'][0]['resource_type'], 'post')
        self.assertIsNotNone(self.query('SELECT published_at FROM community_messages WHERE id=%s', cmd.metadata.command_id)[0][0])
        self.assertEqual(self.query('SELECT count(*) FROM community_cases WHERE message_id=%s', cmd.metadata.command_id)[0][0], 0)
        self.assertEqual(self.run_command(cmd), outcome)
        self.assertEqual(self.query('SELECT count(*) FROM community_messages WHERE id=%s', cmd.metadata.command_id)[0][0], 1)

    def test_direct_deletion_checks_parent_and_audits_without_a_complaint(self):
        topic, _ = self.topic()
        post = self.cmd('submitPost', topic, body='Remove me')
        self.run_command(post)
        wrong = self.run_command(self.cmd('deletePost', post.metadata.command_id,
                                         parent_topic_id=str(uuid7()), reason='Spam'))
        self.assertEqual(wrong['error']['code'], 'NOT_FOUND')
        remove = self.cmd('deletePost', post.metadata.command_id, parent_topic_id=topic, reason='Spam')
        result = self.run_command(remove)
        self.assertEqual(result['state'], 'succeeded')
        self.assertTrue(self.query('SELECT hidden FROM community_messages WHERE id=%s', post.metadata.command_id)[0][0])
        self.assertEqual(self.run_command(remove), result)
        audit = self.query('SELECT reason,actor_id FROM community_moderation_actions WHERE operation_id=%s', remove.metadata.operation_id)
        self.assertEqual(len(audit), 1)
        self.assertEqual([audit[0][0], str(audit[0][1])], ['Spam', self.actor])
        again = self.run_command(self.cmd('deletePost', post.metadata.command_id, parent_topic_id=topic, reason='Still spam'))
        self.assertEqual(again['state'], 'succeeded')
        with self.store.transaction() as tx:
            self.assertFalse(community.visible(tx.cursor, post.metadata.command_id, 'post'))

    def test_delete_pending_topic_prevents_later_approval_and_hides_descendants(self):
        pending, outcome = self.topic(False)
        self.assertEqual(self.run_command(self.cmd('deleteTopic', pending, reason='Spam'))['state'], 'succeeded')
        approval = self.run_command(self.cmd('moderateContent', outcome['resources'][1]['resource_id'],
                                            decision='approve', expected_version=1, reason='Too late'))
        self.assertEqual(approval['error']['code'], 'NOT_FOUND')
        topic, _ = self.topic()
        post = self.cmd('submitPost', topic, body='Reply')
        self.run_command(post)
        self.run_command(self.cmd('deleteTopic', topic, reason='Spam'))
        with self.store.transaction() as tx:
            self.assertFalse(community.visible(tx.cursor, post.metadata.command_id, 'post'))
        self.assertEqual(self.run_command(self.cmd('submitPost', topic, body='Late reply'))['error']['code'], 'NOT_FOUND')

    def test_ban_reason_is_preserved_and_failed_authorization_writes_no_message(self):
        cmd = self.cmd('submitTopic', title='Banned', body='Body')
        denied = lambda req: iam.AccessDecision(allowed=False, reason_code='PUBLICATION_BANNED')
        result = self.run_command(cmd, denied)
        self.assertEqual(result['error']['code'], 'PUBLICATION_BANNED')
        self.assertEqual(self.query('SELECT count(*) FROM community_messages WHERE id=%s', cmd.metadata.command_id)[0][0], 0)

    def test_deletion_requires_reason_and_valid_target_kind(self):
        topic, _ = self.topic()
        for action, reason in (('deleteTopic', ''), ('deleteTopic', 'x' * 501), ('deletePost', 'Spam')):
            result = self.run_command(self.cmd(action, topic, reason=reason))
            self.assertEqual(result['state'], 'rejected')
        self.assertFalse(self.query('SELECT hidden FROM community_messages WHERE id=%s', topic)[0][0])

    def test_deletion_and_reply_are_serialized(self):
        topic, _ = self.topic()
        commands = [self.cmd('deleteTopic', topic, reason='Closed'), self.cmd('submitPost', topic, body='Racing reply')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(self.run_command, commands))
        self.assertEqual(outcomes[0]['state'], 'succeeded')
        with self.store.transaction() as tx:
            self.assertFalse(community.visible(tx.cursor, topic, 'topic'))
            self.assertFalse(community.visible(tx.cursor, commands[1].metadata.command_id, 'post'))

    def test_old_pending_reply_remains_reviewable(self):
        topic, _ = self.topic()
        mid, cid = str(uuid7()), str(uuid7())
        with self.store.transaction() as tx:
            tx.cursor.execute('INSERT INTO community_messages(id,parent,author,body) VALUES (%s,%s,%s,%s)',
                              (mid, topic, self.actor, 'Old pending reply'))
            tx.cursor.execute('INSERT INTO community_cases(id,message_id,opened_by) VALUES (%s,%s,%s)', (cid, mid, self.actor))
        self.assertIsNone(self.query('SELECT published_at FROM community_messages WHERE id=%s', mid)[0][0])
        result = self.run_command(self.cmd('moderateContent', cid, decision='approve', expected_version=1, reason='Approved'))
        self.assertEqual(result['state'], 'succeeded')
        with self.store.transaction() as tx:
            self.assertTrue(community.visible(tx.cursor, mid, 'post'))
