"""Content-owned, append-only public settings. No patient schemas are involved."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid7

from contracts.grpc.v1.iam_pb2 import AccessDecision
from services.content import site_settings as site
from services.content.postgres_store import PostgresContentStore
from services.content.queries import QueryError
from services.content.workflow import ContentWorkflow
from . import test_postgres
from .test_workflow import ADMIN, EDITOR, command


def authorize(req):
    now = datetime.now(UTC)
    decision = AccessDecision(allowed=req.context.actor.subject_id == ADMIN and
                              req.action == 'publishSiteSetting' and req.resource.resource_id == req.command_id)
    decision.evaluated_at.FromDatetime(now)
    decision.expires_at.FromDatetime(now + timedelta(seconds=4))
    return decision


class SiteSettings(unittest.TestCase):
    def setUp(self):
        self.store = PostgresContentStore(test_postgres.CONNECT)
        self.workflow = ContentWorkflow(self.store, authorize)
        temp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(site, 'ROOT', Path(temp)))

    def change(self, field, value, version=0, actor=ADMIN):
        cmd = command(actor=actor)
        cmd.site_change.field = field
        cmd.site_change.value = value
        cmd.site_change.expected_version = version
        return cmd

    def test_conflict_replay_and_refusal_leave_current_value_intact(self):
        execute = self.workflow.execute
        self.assertEqual(execute(self.change('title', 'Чужое', actor=EDITOR)).error.code, 'ACCESS_DENIED')
        cmd = self.change('title', 'Тестовый портал')
        self.assertEqual(execute(cmd), execute(cmd))
        self.assertEqual(execute(self.change('title', 'Устаревшее')).error.code, 'SITE_VERSION_CONFLICT')
        self.assertEqual(site.current(self.store).settings['title'].value, 'Тестовый портал')
        self.assertEqual(execute(self.change('title', 'Редакция', 1)).resources[0].version, 2)

    def test_documents_are_immutable_and_staging_does_not_publish(self):
        old = b'%PDF-1.6\noriginal\n%%EOF'
        new = b'%PDF-1.6\nupdated\n%%EOF'
        with self.assertRaises(QueryError):
            site.stage('cookies', b'<html>not a PDF</html>')
        with self.assertRaises(QueryError):
            site.stage('personal-info-agreement', old)
        digest = site.stage('cookies', old).sha256
        with self.assertRaises(QueryError):
            site.file_revision(self.store, str(uuid7()))
        first = self.workflow.execute(self.change('cookies', digest)).resources[0].resource_id
        second = self.workflow.execute(self.change('cookies', site.stage('cookies', new).sha256, 1)).resources[0].resource_id
        self.assertEqual(site.current(self.store).settings['cookies'].id, second)
        self.assertEqual(site.file_revision(self.store, first).data, old)
        self.assertEqual(site.file_revision(self.store, second).data, new)
        self.assertEqual(self.workflow.execute(self.change('personal-info-agreement', digest)).error.code, 'INVALID_SITE_SETTING')
