"""Exercise the IAM RPC allowlist through actual mutually authenticated TLS."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4, uuid7

import grpc
from contracts.grpc.v1 import iam_pb2 as api, iam_pb2_grpc as rpc

from ..main import IAM
from ..sessions import Authority, connect_db
from .fixtures import staff_fixture


def certificates(root):
    # Do not depend on an OS OpenSSL installation's hard-coded config path.
    (root / 'req.cnf').write_text('[req]\ndistinguished_name=dn\n[dn]\n', encoding='ascii')
    def openssl(*args):
        subprocess.run(['openssl', *args], cwd=root, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-sha256', '-days', '1',
            '-config', 'req.cnf', '-subj', '/CN=MIS-34 temporary test CA', '-keyout', 'ca.key', '-out', 'ca.crt',
            '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign')
    for name in ('iam', 'content', 'bff', 'screening', 'documents', 'reporting', 'cabinet', 'ai', 'untrusted'):
        openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-config', 'req.cnf', '-subj', '/CN=' + name,
                '-keyout', name + '.key', '-out', name + '.csr')
        usage = 'serverAuth' if name == 'iam' else ('serverAuth,clientAuth' if name == 'content' else 'clientAuth')
        (root / 'leaf.cnf').write_text('basicConstraints=critical,CA:FALSE\n'
                                     'keyUsage=critical,digitalSignature,keyEncipherment\n'
                                     f'extendedKeyUsage={usage}\nsubjectAltName=DNS:localhost\n', encoding='ascii')
        openssl('x509', '-req', '-in', name + '.csr', '-CA', 'ca.crt', '-CAkey', 'ca.key',
                '-set_serial', '0x' + secrets.token_hex(16), '-days', '1', '-sha256',
                '-extfile', 'leaf.cnf', '-out', name + '.crt')


class ServiceAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory(prefix='mis34-iam-tls-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        certificates(cls.root)
        cls.iam = Authority(connect_db, secrets.token_bytes(32))
        email = f'{uuid4()}@example.test'
        staff_fixture(cls.iam, email, 'service-access-test-password', 'editor')
        cls.login = cls.iam.sign_in(email, 'service-access-test-password')
        cls.server = grpc.server(ThreadPoolExecutor(max_workers=4))
        cls.service = IAM(cls.iam)
        rpc.add_IamServiceServicer_to_server(cls.service, cls.server)
        creds = grpc.ssl_server_credentials(
            [((cls.root / 'iam.key').read_bytes(), (cls.root / 'iam.crt').read_bytes())],
            root_certificates=(cls.root / 'ca.crt').read_bytes(), require_client_auth=True)
        port = cls.server.add_secure_port('127.0.0.1:0', creds)
        cls.target = f'localhost:{port}'
        cls.server.start()
        cls.addClassCleanup(lambda: cls.server.stop(0).wait())

    def client(self, identity):
        creds = grpc.ssl_channel_credentials(
            root_certificates=(self.root / 'ca.crt').read_bytes(),
            private_key=(self.root / (identity + '.key')).read_bytes(),
            certificate_chain=(self.root / (identity + '.crt')).read_bytes())
        channel = grpc.secure_channel(self.target, creds)
        self.addCleanup(channel.close)
        return rpc.IamServiceStub(channel)

    def command(self):
        req = api.CheckContentCommandAccessRequest(
            action='createArticle', command_id=str(uuid7()), operation_id=str(uuid7()))
        req.context.actor.CopyFrom(self.login.principal.actor)
        req.resource.resource_type = 'knowledge_article'
        req.resource.resource_id = str(uuid7())
        req.issued_at.FromDatetime(datetime.now(UTC))
        return req

    def denied(self, method, request, code=grpc.StatusCode.PERMISSION_DENIED):
        with self.assertRaises(grpc.RpcError) as caught:
            method(request, timeout=5)
        self.assertEqual(caught.exception.code(), code)

    def test_screening_certificate_scopes_command_to_live_owner_session(self):
        login = self.iam.guest(str(uuid4()), '')
        req = api.CheckScreeningCommandAccessRequest(action='saveAnswer', command_id=str(uuid7()),
            operation_id=str(uuid7()), resource_owner_subject_id=login.principal.actor.subject_id)
        req.context.actor.CopyFrom(login.principal.actor)
        req.resource.resource_type, req.resource.resource_id = 'screening', str(uuid7())
        req.issued_at.FromDatetime(datetime.now(UTC))
        check = self.client('screening').CheckScreeningCommandAccess
        self.assertTrue(check(req, timeout=5).allowed)
        for caller in ('bff', 'content', 'documents', 'reporting', 'cabinet', 'untrusted'):
            self.denied(self.client(caller).CheckScreeningCommandAccess, req)
        req.resource_owner_subject_id = str(uuid7())
        self.assertFalse(check(req, timeout=5).allowed)
        req.resource_owner_subject_id = req.context.actor.subject_id
        self.iam.end(login.access_token)
        self.assertFalse(check(req, timeout=5).allowed)

    def test_account_directory_is_admin_only_and_exposes_only_id_and_role(self):
        email = f'{uuid4()}@example.test'
        staff_fixture(self.iam, email, 'directory-test-password', 'admin')
        admin = self.iam.sign_in(email, 'directory-test-password')
        call = self.client('bff').ListAccounts
        req = api.AccountDirectoryRequest(access_token=admin.access_token, email=email, limit=1, role='admin')
        page = call(req, timeout=5)
        self.assertEqual(page.total, 1)
        self.assertEqual([(i.id, i.role) for i in page.items], [(admin.principal.actor.subject_id, 'admin')])
        self.assertEqual({f.name for f in page.items[0].DESCRIPTOR.fields}, {'id','role','publication_restriction'})
        self.denied(self.client('content').ListAccounts, req)
        req.access_token = self.login.access_token
        self.denied(call, req)

    def test_settings_publication_requires_live_admin_and_scoped_command(self):
        email = f'{uuid4()}@example.test'
        staff_fixture(self.iam, email, 'settings-test-password', 'admin')
        admin = self.iam.sign_in(email, 'settings-test-password')
        check = self.client('content').CheckContentCommandAccess
        req = self.command()
        req.action = 'publishSiteSetting'
        req.resource.resource_type, req.resource.resource_id = 'site_settings', req.command_id
        self.assertFalse(check(req, timeout=5).allowed)  # editor
        req.context.actor.CopyFrom(admin.principal.actor)
        self.assertTrue(check(req, timeout=5).allowed)
        req.resource.resource_id = str(uuid7())
        self.assertFalse(check(req, timeout=5).allowed)
        req.resource.resource_id = req.command_id
        self.iam.end(admin.access_token)
        self.assertFalse(check(req, timeout=5).allowed)

    def test_publication_restriction_requires_bff_certificate_and_live_admin(self):
        admin_email, editor_email = f'{uuid4()}@example.test', f'{uuid4()}@example.test'
        for email, role in ((admin_email, 'admin'), (editor_email, 'editor')):
            staff_fixture(self.iam, email, 'restriction-test-password', role)
        admin = self.iam.sign_in(admin_email, 'restriction-test-password')
        editor = self.iam.sign_in(editor_email, 'restriction-test-password')
        req = api.SetPublicationRestrictionRequest(access_token=admin.access_token, request_id=str(uuid7()),
            subject_id=editor.principal.actor.subject_id, active=True, reason='Spam')
        for caller in ('content', 'screening', 'cabinet', 'documents', 'reporting', 'ai', 'untrusted'):
            self.denied(self.client(caller).SetPublicationRestriction, req)
        req.access_token = editor.access_token
        self.denied(self.client('bff').SetPublicationRestriction, req)
        req.access_token = admin.access_token
        self.assertTrue(self.client('bff').SetPublicationRestriction(req, timeout=5).active)
        self.assertTrue(self.iam.authenticate(editor.access_token).publication_restriction.active)
        self.iam.end(admin.access_token)
        req.request_id, req.active = str(uuid7()), False
        self.denied(self.client('bff').SetPublicationRestriction, req, grpc.StatusCode.UNAUTHENTICATED)

    def test_only_live_admin_can_publish_a_questionnaire(self):
        email = f'{uuid4()}@example.test'
        staff_fixture(self.iam, email, 'survey-operator-password', 'admin')
        admin = self.iam.sign_in(email, 'survey-operator-password')
        req = api.CheckScreeningCommandAccessRequest(action='publishSurvey', command_id=str(uuid7()), operation_id=str(uuid7()))
        req.resource.resource_type, req.resource.resource_id = 'survey_publication', req.operation_id
        req.issued_at.FromDatetime(datetime.now(UTC))
        check = self.client('screening').CheckScreeningCommandAccess
        for login, allowed in ((self.login, False), (self.iam.guest(str(uuid4()), ''), False), (admin, True)):
            req.context.actor.CopyFrom(login.principal.actor)
            req.resource_owner_subject_id = login.principal.actor.subject_id
            self.assertEqual(check(req, timeout=5).allowed, allowed)
        self.denied(self.client('bff').CheckScreeningCommandAccess, req)
        self.iam.end(admin.access_token)
        self.assertFalse(check(req, timeout=5).allowed)

    def test_only_content_certificate_can_check_tokenless_commands(self):
        self.assertTrue(self.client('content').CheckContentCommandAccess(self.command(), timeout=5).allowed)
        for caller in ('bff', 'screening', 'documents', 'reporting', 'cabinet', 'untrusted'):
            with self.subTest(caller=caller):
                self.denied(self.client(caller).CheckContentCommandAccess, self.command())

    def test_content_can_authenticate_and_check_editorial_reads_only(self):
        content = self.client('content')
        principal = content.Authenticate(api.AuthenticateRequest(access_token=self.login.access_token), timeout=5)
        self.assertEqual(principal.actor, self.login.principal.actor)
        req = api.CheckAccessRequest(action='getCurrentArticle', access_token=self.login.access_token)
        req.context.actor.CopyFrom(principal.actor)
        req.resource.resource_type, req.resource.resource_id = 'knowledge_article', str(uuid7())
        result = content.CheckAccess(req, timeout=5)
        self.assertTrue(result.allowed)
        with self.iam.transaction() as cur:
            cur.execute('SELECT audience FROM access_audit WHERE id=%s', (result.decision_id,))
            self.assertEqual(cur.fetchone(), ['content'])
        req.resource.resource_type = 'result'
        self.denied(content.CheckAccess, req)
        self.denied(content.SetRole, api.SetRoleRequest())
        self.denied(content.CreateGuestSession, api.CreateGuestSessionRequest())

    def test_screening_read_is_bound_to_exact_owner_and_current_cookie(self):
        login = self.iam.guest(str(uuid4()), '')
        req = api.CheckAccessRequest(action='getExactResult', resource_owner_subject_id=login.principal.actor.subject_id,
                                     access_token=login.access_token)
        req.context.actor.CopyFrom(login.principal.actor)
        req.resource.resource_type, req.resource.resource_id = 'result', str(uuid7())
        check = self.client('screening').CheckAccess
        self.denied(check, req)  # No version is not an exact result lookup.
        req.resource.version = 2
        self.assertTrue(check(req, timeout=5).allowed)
        req.action = 'requestPdf'
        self.denied(check, req)
        req.action, req.resource_owner_subject_id = 'getExactResult', str(uuid7())
        self.assertFalse(check(req, timeout=5).allowed)
        req.resource_owner_subject_id = req.context.actor.subject_id
        self.iam.end(login.access_token)
        self.assertFalse(check(req, timeout=5).allowed)
    def test_report_command_and_capability_have_separate_live_policy(self):
        patient = self.iam.register(api.RegisterPatientRequest(request_id=str(uuid4()),
            email=f'{uuid4()}@example.test', password=secrets.token_urlsafe(24), consent_version='demo-medical-v1'))
        docs = self.client('documents')
        req = self.command()
        req.context.actor.CopyFrom(patient.principal.actor)
        req.action, req.resource.resource_type = 'issueDoctorLink', 'doctor_report'
        grant = api.ShareOwnerRequest(owner_id=patient.principal.actor.subject_id,
            report_id=req.resource.resource_id, share_id=str(uuid7()))
        issued = docs.CheckReportCommandAccess(req, timeout=5)
        self.assertTrue(issued.allowed)
        self.assertGreater(issued.consent_generation, 0)
        self.assertFalse(docs.CheckShareOwner(grant, timeout=5).allowed)
        grant.consent_generation = issued.consent_generation
        self.assertTrue(docs.CheckShareOwner(grant, timeout=5).allowed)
        renderer = self.client('reporting')
        self.assertFalse(renderer.CheckReportCommandAccess(req, timeout=5).allowed)
        req.action = 'requestPdf'
        self.assertTrue(renderer.CheckReportCommandAccess(req, timeout=5).allowed)
        self.denied(renderer.CheckShareOwner, grant)
        req.action = 'issueDoctorLink'
        for caller in ('bff', 'screening', 'content', 'cabinet', 'untrusted'):
            self.denied(self.client(caller).CheckReportCommandAccess, req)
            self.denied(self.client(caller).CheckShareOwner, grant)
        self.denied(docs.CheckContentCommandAccess, self.command())
        self.iam.withdraw_consent(patient.access_token)
        self.assertFalse(docs.CheckReportCommandAccess(req, timeout=5).allowed)
        self.assertFalse(docs.CheckShareOwner(grant, timeout=5).allowed)
        self.iam.accept_consent(patient.access_token, 'demo-medical-v1')
        self.assertFalse(docs.CheckShareOwner(grant, timeout=5).allowed)
        new_link = docs.CheckReportCommandAccess(req, timeout=5)
        self.assertTrue(new_link.allowed)
        self.assertGreater(new_link.consent_generation, grant.consent_generation)
        grant.share_id = str(uuid7())
        grant.consent_generation = new_link.consent_generation
        self.assertTrue(docs.CheckShareOwner(grant, timeout=5).allowed)
        self.iam.end(patient.access_token)
        self.assertFalse(docs.CheckReportCommandAccess(req, timeout=5).allowed)

    def test_only_cabinet_certificate_can_update_login_email_and_replay_its_receipt(self):
        patient = self.iam.register(api.RegisterPatientRequest(request_id=str(uuid4()),
            email=f'{uuid7()}@example.test', password='cabinet-service-test-password', consent_version='demo-medical-v1'))
        req = api.UpdateCabinetEmailRequest(email=f'{uuid7()}@example.test', fingerprint=secrets.token_bytes(32))
        req.command.CopyFrom(self.command())
        req.command.context.actor.CopyFrom(patient.principal.actor)
        req.command.action = 'updatePersonalInformation'
        req.command.resource.resource_type = 'cabinet'
        req.command.resource.resource_id = patient.principal.actor.subject_id
        cabinet = self.client('cabinet')
        self.assertTrue(cabinet.CheckCabinetCommandAccess(req.command, timeout=5).allowed)
        for caller in ('bff', 'screening', 'content', 'documents', 'reporting', 'ai', 'untrusted'):
            with self.subTest(caller=caller):
                self.denied(self.client(caller).UpdateCabinetEmail, req)
        result = cabinet.UpdateCabinetEmail(req, timeout=5)
        self.assertEqual(result.error_code, '')
        self.assertFalse(result.replayed)
        self.assertEqual(self.iam.sign_in(req.email, 'cabinet-service-test-password').principal.actor.subject_id,
                         patient.principal.actor.subject_id)
        self.iam.end(patient.access_token)
        self.assertFalse(cabinet.CheckCabinetCommandAccess(req.command, timeout=5).allowed)
        result = cabinet.UpdateCabinetEmail(req, timeout=5)
        self.assertEqual(result.error_code, '')
        self.assertTrue(result.replayed)
        self.denied(self.client('bff').UpdateCabinetEmail, req)

    def test_existing_service_callers_keep_their_limits(self):
        request = api.AuthenticateRequest(access_token=self.login.access_token)
        for caller in ('bff', 'screening'):
            self.assertEqual(self.client(caller).Authenticate(request, timeout=5).actor,
                             self.login.principal.actor)
        self.denied(self.client('screening').CheckAccess, api.CheckAccessRequest())
        self.denied(self.client('untrusted').Authenticate, request)

    def test_ai_can_only_authenticate_and_authorize_result_explanations(self):
        guest = self.iam.guest(str(uuid7()), '')
        client = self.client('ai')
        principal = client.Authenticate(api.AuthenticateRequest(access_token=guest.access_token), timeout=5)
        req = api.CheckAccessRequest(access_token=guest.access_token,
                                    resource_owner_subject_id=principal.actor.subject_id)
        req.context.actor.CopyFrom(principal.actor)
        req.resource.resource_type = 'result'
        req.resource.resource_id = str(uuid7())
        req.resource.version = 1
        for action in ('getExplanation', 'requestExplanation'):
            req.action = action
            decision = client.CheckAccess(req, timeout=5)
            self.assertFalse(decision.allowed)
            with self.iam.transaction() as cur:
                cur.execute('SELECT audience FROM access_audit WHERE id=%s', (decision.decision_id,))
                self.assertEqual(cur.fetchone(), ['ai'])
        patient = self.iam.register(api.RegisterPatientRequest(request_id=str(uuid4()),
            email=f'{uuid7()}@example.test', password='ai-service-test-password', consent_version='demo-medical-v1'))
        req.access_token = patient.access_token
        req.context.actor.CopyFrom(patient.principal.actor)
        req.resource_owner_subject_id = patient.principal.actor.subject_id
        self.assertTrue(client.CheckAccess(req, timeout=5).allowed)
        req.action = 'requestPdf'
        self.denied(client.CheckAccess, req)
        req.action = 'getExplanation'
        req.resource.version = 0
        self.denied(client.CheckAccess, req)
        req.resource.version = 1
        req.resource.resource_type = 'knowledge_article'
        self.denied(client.CheckAccess, req)
        req.resource.resource_type = 'result'
        req.resource_owner_subject_id = str(uuid7())
        self.assertFalse(client.CheckAccess(req, timeout=5).allowed)
        self.denied(client.CreateGuestSession, api.CreateGuestSessionRequest())
        self.denied(client.CheckContentCommandAccess, self.command())

    def test_database_outage_returns_unavailable_without_allowing_command(self):
        def disconnected():
            raise OSError('unreachable database')

        authority = self.service.sessions
        self.service.sessions = Authority(disconnected, secrets.token_bytes(32))
        try:
            self.denied(self.client('content').CheckContentCommandAccess, self.command(),
                        grpc.StatusCode.UNAVAILABLE)
        finally:
            self.service.sessions = authority
