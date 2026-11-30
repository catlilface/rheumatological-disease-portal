"""Content decisions against PostgreSQL, including revocation and audit."""
from datetime import UTC, datetime, timedelta
import secrets
import unittest
from uuid import uuid4, uuid7

from grpc import StatusCode
from pg8000.dbapi import DatabaseError
from contracts.grpc.v1 import iam_pb2 as api

from ..sessions import Authority, Denied, connect_db
from .fixtures import staff_fixture


class ContentAccess(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(UTC)
        self.iam = Authority(connect_db, secrets.token_bytes(32), lambda: self.now)

    def staff(self, role='editor'):
        email = f'{uuid4()}@example.test'
        staff_fixture(self.iam, email, 'content-test-password', role)
        return self.iam.sign_in(email, 'content-test-password')

    def command(self, login, action='createArticle', kind='knowledge_article'):
        req = api.CheckContentCommandAccessRequest(
            action=action, command_id=str(uuid7()), operation_id=str(uuid7()))
        req.context.actor.CopyFrom(login.principal.actor)
        req.context.request_id = str(uuid7())
        req.resource.resource_type = kind
        req.resource.resource_id = str(uuid7())
        req.issued_at.FromDatetime(self.now)
        return req

    def decision(self, req, allowed):
        result = self.iam.check_content_command(req)
        self.assertEqual(result.allowed, allowed)
        self.assertTrue(result.decision_id)
        return result

    def test_editor_command_is_tokenless_and_audited_with_command_identity(self):
        req = self.command(self.staff())
        result = self.decision(req, True)
        with self.iam.transaction() as cur:
            cur.execute('SELECT subject_id,session_id,resource_id,action,allowed,audience,command_id,operation_id '
                        'FROM access_audit WHERE id=%s', (result.decision_id,))
            row = cur.fetchone()
        self.assertEqual(tuple(str(x) for x in row[:3]),
                         (req.context.actor.subject_id, req.context.actor.session_id, req.resource.resource_id))
        self.assertEqual(row[3:6], ['createArticle', True, 'content'])
        self.assertEqual(tuple(str(x) for x in row[6:]), (req.command_id, req.operation_id))
        self.assertEqual(result.evaluated_at.ToDatetime(UTC), self.now)
        self.assertGreater(result.expires_at.ToDatetime(UTC), self.now)

    def test_admin_can_publish_route_but_not_author_it(self):
        req = self.command(self.staff('admin'), 'publishArticle', 'doctor_route')
        self.decision(req, True)
        req.action = 'updateArticle'
        self.decision(req, False)

    def test_command_check_cannot_be_used_for_reads_or_other_domains(self):
        login = self.staff()
        for action, kind in (('getArticle', 'knowledge_article'), ('getOperation', 'content_operation'),
                             ('getExactResult', 'result'), ('createArticle', 'unknown')):
            with self.subTest(action=action, kind=kind):
                self.decision(self.command(login, action, kind), False)

    def test_logout_before_execution_revokes_queued_command(self):
        login = self.staff()
        req = self.command(login)
        req.issued_at.FromDatetime(self.now + timedelta(seconds=1))
        self.decision(req, True)
        self.iam.end(login.access_token)
        result = self.decision(req, False)
        self.assertEqual(result.reason_code, 'ACCESS_REVOKED')

    def test_session_expiry_and_subject_substitution_deny_execution(self):
        login = self.staff()
        req = self.command(login)
        req.context.actor.subject_id = str(uuid7())
        self.assertEqual(self.decision(req, False).reason_code, 'ACCESS_REVOKED')
        req.context.actor.CopyFrom(login.principal.actor)
        self.now += timedelta(days=30)
        self.assertEqual(self.decision(req, False).reason_code, 'ACCESS_REVOKED')

    def test_role_expiry_is_checked_at_execution_and_denial_is_audited(self):
        login = self.staff()
        req = self.command(login)
        with self.iam.transaction() as cur:
            cur.execute('UPDATE principal_roles SET expires_at=%s WHERE principal_id=%s',
                        (self.now, login.principal.actor.subject_id))
        result = self.decision(req, False)
        with self.iam.transaction() as cur:
            cur.execute('SELECT allowed,audience FROM access_audit WHERE id=%s', (result.decision_id,))
            self.assertEqual(cur.fetchone(), [False, 'content'])

    def test_role_reassignment_cannot_authorize_an_old_command(self):
        login = self.staff()
        req = self.command(login)
        with self.iam.transaction() as cur:
            self.iam.assign(cur, login.principal.actor.subject_id, 'admin')
        self.decision(req, False)
        req.action = 'publishArticle'
        self.decision(req, True)

    def test_account_block_prevents_queued_execution(self):
        login = self.staff()
        req = self.command(login)
        with self.iam.transaction() as cur:
            cur.execute('UPDATE principals SET blocked_at=%s WHERE id=%s',
                        (self.now, login.principal.actor.subject_id))
        self.decision(req, False)

    def test_command_issue_time_allows_only_bounded_clock_skew(self):
        started = self.now
        login = self.staff()
        self.now += timedelta(minutes=1)
        skew = timedelta(seconds=5)
        outside = skew + timedelta(microseconds=1)
        for instant, allowed in ((started - skew, True), (self.now + skew, True),
                                 (started - outside, False), (self.now + outside, False)):
            with self.subTest(instant=instant):
                req = self.command(login)
                req.issued_at.FromDatetime(instant)
                decision = self.decision(req, allowed)
                self.assertEqual(decision.reason_code, 'ALLOW' if allowed else 'ACCESS_DENIED')

    def test_missing_or_malformed_command_metadata_is_invalid(self):
        valid = self.command(self.staff())
        for field in ('command_id', 'operation_id', 'issued_at'):
            req = api.CheckContentCommandAccessRequest()
            req.CopyFrom(valid)
            req.ClearField(field)
            with self.subTest(field=field), self.assertRaises(Denied) as caught:
                self.iam.check_content_command(req)
            self.assertEqual(caught.exception.status, StatusCode.INVALID_ARGUMENT)
        valid.issued_at.seconds = 253402300800
        with self.assertRaises(Denied) as caught:
            self.iam.check_content_command(valid)
        self.assertEqual(caught.exception.status, StatusCode.INVALID_ARGUMENT)

    def test_protected_read_requires_current_credential_and_audits_content_caller(self):
        login = self.staff()
        req = api.CheckAccessRequest(action='getArticle', access_token=login.access_token)
        req.context.actor.CopyFrom(login.principal.actor)
        req.resource.resource_type, req.resource.resource_id = 'knowledge_article', str(uuid7())
        decision = self.iam.check(req, audience='content')
        self.assertTrue(decision.allowed)
        req.access_token = ''
        self.assertFalse(self.iam.check(req, audience='content').allowed)
        with self.iam.transaction() as cur:
            cur.execute('SELECT audience,command_id,operation_id FROM access_audit WHERE id=%s',
                        (decision.decision_id,))
            self.assertEqual(cur.fetchone(), ['content', None, None])

    def test_audit_remains_append_only_for_application_role(self):
        result = self.decision(self.command(self.staff()), True)
        for statement in ('UPDATE access_audit SET allowed=false WHERE id=%s',
                          'DELETE FROM access_audit WHERE id=%s'):
            with self.assertRaises(DatabaseError):
                with self.iam.transaction() as cur:
                    cur.execute(statement, (result.decision_id,))
