"""Publication bans preserve authentication and are controlled by a live admin."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4, uuid7
import unittest

from grpc import StatusCode
from contracts.grpc.v1 import iam_pb2 as api
from ..sessions import Authority, POLICY, Denied
from . import test_content_access as fixtures


class PublicationRestrictions(unittest.TestCase):
    staff = fixtures.ContentAccess.staff
    command = fixtures.ContentAccess.command

    def setUp(self):
        fixtures.ContentAccess.setUp(self)
        self.admin = self.staff('admin')
        self.editor = self.staff('editor')

    def request(self, target=None, active=True, reason='Repeated spam', key=None, login=None):
        return api.SetPublicationRestrictionRequest(
            access_token=(login or self.admin).access_token, request_id=key or str(uuid4()),
            subject_id=(target or self.editor).principal.actor.subject_id, active=active, reason=reason)

    def denied(self, req, status):
        with self.assertRaises(Denied) as caught:
            self.iam.set_publication_restriction(req)
        self.assertEqual(caught.exception.status, status)

    def test_ban_preserves_sessions_rotation_and_directory_status(self):
        req = self.request()
        result = self.iam.set_publication_restriction(req)
        self.assertTrue(result.active)
        self.assertEqual(result.reason, req.reason)
        self.assertEqual(result.since.ToDatetime(self.now.tzinfo), self.now)
        principal = self.iam.authenticate(self.editor.access_token)
        self.assertEqual(principal.publication_restriction, result)
        rotated = self.iam.rotate(self.editor.refresh_token)
        self.assertEqual(rotated.principal.publication_restriction, result)
        restarted = Authority(self.iam.connect_db, self.iam.key, lambda: self.now)
        self.assertEqual(restarted.authenticate(rotated.access_token).publication_restriction, result)
        page = self.iam.list_accounts(api.AccountDirectoryRequest(access_token=self.admin.access_token, limit=100))
        self.assertEqual(next(i for i in page.items if i.id == req.subject_id).publication_restriction, result)
        self.iam.set_publication_restriction(self.request(active=False, reason='Appeal accepted'))
        self.assertFalse(self.iam.authenticate(rotated.access_token).publication_restriction.active)
        self.assertTrue(self.iam.check_content_command(self.command(rotated)).allowed)

    def test_idempotent_replay_cannot_reapply_old_ban(self):
        req = self.request()
        first = self.iam.set_publication_restriction(req)
        self.iam.set_publication_restriction(self.request(active=False))
        self.assertEqual(self.iam.set_publication_restriction(req), first)
        self.assertFalse(self.iam.authenticate(self.editor.access_token).publication_restriction.active)
        req.reason = 'Different body'
        self.denied(req, StatusCode.ABORTED)
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM publication_restriction_audit WHERE subject_id=%s', (req.subject_id,))
            self.assertEqual(cur.fetchone()[0], 2)

    def test_unauthorized_invalid_and_protected_targets(self):
        self.denied(self.request(login=self.editor), StatusCode.PERMISSION_DENIED)
        self.denied(self.request(login=self.iam.guest(str(uuid4()), '')), StatusCode.PERMISSION_DENIED)
        self.denied(self.request(target=self.admin), StatusCode.FAILED_PRECONDITION)
        self.denied(self.request(target=self.staff('admin')), StatusCode.FAILED_PRECONDITION)
        missing = self.request()
        missing.subject_id = str(uuid7())
        self.denied(missing, StatusCode.NOT_FOUND)
        for reason in ('', '  ', 'a' * 501, 'a\x00b'):
            self.denied(self.request(reason=reason), StatusCode.INVALID_ARGUMENT)
        invalid = self.request()
        invalid.active = True
        invalid.request_id = 'not-a-uuid'
        self.denied(invalid, StatusCode.INVALID_ARGUMENT)

    def test_ban_blocks_authoring_at_execution_but_not_reads_or_complaints(self):
        queued = self.command(self.editor)
        self.iam.set_publication_restriction(self.request())
        for kind, actions in (('knowledge_article', ('createArticle', 'updateArticle', 'submitArticleForReview')),
                              ('doctor_route', ('createArticle', 'updateArticle', 'submitArticleForReview')),
                              ('community', ('submitTopic', 'submitPost'))):
            for action in actions:
                result = self.iam.check_content_command(self.command(self.editor, action, kind))
                self.assertFalse(result.allowed)
                self.assertEqual(result.reason_code, 'PUBLICATION_BANNED')
        self.assertEqual(self.iam.check_content_command(queued).reason_code, 'PUBLICATION_BANNED')
        self.assertTrue(self.iam.check_content_command(self.command(self.editor, 'flagContent', 'community')).allowed)
        req = api.CheckAccessRequest(action='getArticle', access_token=self.editor.access_token)
        req.context.actor.CopyFrom(self.editor.principal.actor)
        req.resource.resource_type, req.resource.resource_id = 'knowledge_article', str(uuid7())
        self.assertTrue(self.iam.check(req, audience='content').allowed)
        req.action = 'updateArticle'
        decision = self.iam.check(req, audience='bff')
        self.assertEqual(decision.reason_code, 'PUBLICATION_BANNED')
        with self.iam.transaction() as cur:
            cur.execute('SELECT reason_code FROM access_audit WHERE id=%s', (decision.decision_id,))
            self.assertEqual(cur.fetchone()[0], 'PUBLICATION_BANNED')

    def test_patient_retains_cabinet_and_screening_and_cannot_moderate(self):
        email = f'{uuid7()}@example.test'
        patient = self.iam.register(api.RegisterPatientRequest(request_id=str(uuid4()), email=email,
            password='restriction-test-password', consent_version=POLICY))
        self.iam.set_publication_restriction(self.request(target=patient))
        p = self.iam.authenticate(patient.access_token)
        from ..sessions import can_access
        subject = p.actor.subject_id
        self.assertTrue(can_access(p, 'listDiaryEntries', 'cabinet', subject, subject))
        self.assertTrue(can_access(p, 'startScreening', 'subject', subject, subject))
        self.assertTrue(can_access(p, 'requestPdf', 'result', str(uuid7()), subject))
        req = api.CheckAccessRequest(action='listDiaryEntries', access_token=patient.access_token,
                                    resource_owner_subject_id=subject)
        req.context.actor.CopyFrom(p.actor)
        req.resource.resource_type, req.resource.resource_id = 'cabinet', subject
        self.assertTrue(self.iam.check(req).allowed)
        req.action, req.resource.resource_type, req.resource.resource_id = 'createArticle', 'knowledge_article', str(uuid7())
        self.assertEqual(self.iam.check(req).reason_code, 'ACCESS_DENIED')
        self.assertFalse(can_access(p, 'moderateContent', 'community', str(uuid7()), ''))
        self.denied(self.request(login=patient), StatusCode.PERMISSION_DENIED)

    def test_concurrent_replays_record_once_and_role_change_cannot_bypass_ban(self):
        req = self.request()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.iam.set_publication_restriction, [req, req]))
        self.assertEqual(results[0], results[1])
        # Find this editor's synthetic email using the fixture's independent account.
        email = f'{uuid7()}@example.test'
        from .fixtures import staff_fixture
        staff_fixture(self.iam, email, 'restriction-test-password', 'editor')
        target = self.iam.sign_in(email, 'restriction-test-password')
        self.iam.set_publication_restriction(self.request(target=target))
        second_session = self.iam.sign_in(email, 'restriction-test-password')
        self.assertNotEqual(second_session.principal.actor.session_id, target.principal.actor.session_id)
        self.assertTrue(second_session.principal.publication_restriction.active)
        self.assertEqual(self.iam.check_content_command(self.command(second_session)).reason_code, 'PUBLICATION_BANNED')
        with self.assertRaises(Denied) as caught:
            self.iam.set_role(api.SetRoleRequest(access_token=self.admin.access_token, email=email, role=api.USER_ROLE_ADMIN))
        self.assertEqual(caught.exception.status, StatusCode.FAILED_PRECONDITION)
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM publication_restriction_audit WHERE actor_id=%s AND request_id=%s',
                        (self.admin.principal.actor.subject_id, req.request_id))
            self.assertEqual(cur.fetchone()[0], 1)

    def test_concurrent_role_promotion_and_ban_cannot_create_a_banned_admin(self):
        from .fixtures import staff_fixture
        email = f'{uuid7()}@example.test'
        staff_fixture(self.iam, email, 'restriction-test-password', 'editor')
        target = self.iam.sign_in(email, 'restriction-test-password')
        def promote():
            self.iam.set_role(api.SetRoleRequest(access_token=self.admin.access_token, email=email, role=api.USER_ROLE_ADMIN))
        def ban():
            self.iam.set_publication_restriction(self.request(target=target))
        def attempt(fn):
            try:
                fn()
                return True
            except Denied as err:
                self.assertEqual(err.status, StatusCode.FAILED_PRECONDITION)
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(attempt, (promote, ban))), 1)
        p = self.iam.sign_in(email, 'restriction-test-password').principal
        self.assertNotEqual(list(p.roles) == [api.USER_ROLE_ADMIN], p.publication_restriction.active)
