"""Exercise the local setup's IAM script against a disposable migrated database."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import secrets
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch
from uuid import uuid4

from contracts.grpc.v1 import iam_pb2 as api
from infra.content_setup import main, operators, provision_accounts, SetupError
from services.content.corpus import fingerprint
from services.content.import_materials import ImportFailure
from services.content.tests.test_importer import OwnerAPI
from services.iam import sessions


class ContentSetup(unittest.TestCase):
    def setUp(self):
        db = sessions.connect_db()
        self.addCleanup(db.close)  # Roll back fixture data and the bootstrap marker.
        self.iam = sessions.Authority(sessions.connect_db, secrets.token_bytes(32))

        @contextmanager
        def transaction():
            yield db.cursor()

        self.iam.transaction = transaction
        with self.iam.transaction() as cursor:
            cursor.execute('DELETE FROM admin_bootstrap')
            cursor.execute("DELETE FROM principal_roles WHERE role_id IN (SELECT id FROM roles WHERE code='admin')")
        temporary = TemporaryDirectory(prefix='mis34-existing-admin-')
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'operators.json'
        self.data = operators(self.path)
        main = ModuleType('service.main')
        main.authority = lambda: self.iam
        self.modules = {'service': ModuleType('service'), 'service.main': main, 'service.sessions': sessions}

    def run_iam_script(self, command, *, input, **kwargs):
        # Replace only docker/kubectl transport. Execute the real inline script
        # and real Authority, including password checks and one-time bootstrap.
        output, error = StringIO(), StringIO()
        code = 0
        with patch.dict(sys.modules, self.modules), patch('sys.stdin', StringIO(input)), \
                redirect_stdout(output), redirect_stderr(error):
            try:
                exec(command[-1], {})
            except SystemExit as stopped:
                if isinstance(stopped.code, str):
                    error.write(stopped.code)
                    code = 1
                else:
                    code = stopped.code or 0
        return subprocess.CompletedProcess(command, code, output.getvalue(), error.getvalue())

    def provision(self, data=None):
        with patch('infra.content_setup.subprocess.run', side_effect=self.run_iam_script):
            provision_accounts(data or self.data)

    def account_count(self, email):
        with self.iam.transaction() as cursor:
            cursor.execute('SELECT count(*) FROM principals WHERE email_hmac=%s', (self.iam.email_key(email),))
            return cursor.fetchone()[0]

    def test_fresh_setup_and_retry_preserve_accounts(self):
        self.provision()
        first = self.iam.sign_in(**self.data['admin']).principal
        self.provision()
        second = self.iam.sign_in(**self.data['admin']).principal
        self.assertEqual(first.actor.subject_id, second.actor.subject_id)
        self.assertEqual(list(second.roles), [api.USER_ROLE_ADMIN])
        self.assertEqual(self.account_count(self.data['editor']['email']), 1)

    def test_existing_bootstrap_admin_is_reused_with_iam_length_password(self):
        admin = {'email': f'{uuid4()}@example.test', 'password': 'existing-password'}
        self.iam.bootstrap(**admin)
        original = self.iam.sign_in(**admin).principal.actor.subject_id
        data = operators(self.path, admin=admin)
        self.provision(data)
        self.provision(operators(self.path))
        self.assertEqual(self.iam.sign_in(**admin).principal.actor.subject_id, original)
        self.assertEqual(self.account_count('admin@mis.local'), 0)
        self.assertEqual(list(self.iam.sign_in(**data['editor']).principal.roles), [api.USER_ROLE_PATIENT])

    def test_existing_legacy_admin_does_not_attempt_another_bootstrap(self):
        admin = {'email': f'{uuid4()}@example.test', 'password': 'existing-password'}
        with self.iam.transaction() as cursor:
            self.iam.insert_account(cursor, **admin, role='admin')
        self.provision(operators(self.path, admin=admin))
        with self.iam.transaction() as cursor:
            cursor.execute('SELECT count(*) FROM admin_bootstrap')
            self.assertEqual(cursor.fetchone()[0], 0)
        self.assertEqual(self.account_count('admin@mis.local'), 0)

    def test_cli_reuses_admin_publishes_corpus_and_repeats_without_password_prompt(self):
        admin = {'email': f'{uuid4()}@example.test', 'password': 'existing-password'}
        self.iam.bootstrap(**admin)
        iam = self.iam

        class LocalAPI(OwnerAPI):
            def __init__(self):
                super().__init__()
                self.tokens, self.identities = {}, {}

            def login(self, role, email, password):
                tokens = iam.sign_in(email, password)
                if list(tokens.principal.roles) != [sessions.ROLES[role]]:
                    raise ImportFailure('EDITORIAL_ROLE_REQUIRED')
                self.tokens[role] = tokens.access_token
                self.identities[role] = fingerprint(email.strip().lower())

            def request(self, method, path, *, role, body):
                if (method, path, role) != ('PUT', '/api/v1/admin/account-role', 'admin'):
                    raise AssertionError('Unexpected role management request')
                iam.set_role(api.SetRoleRequest(access_token=self.tokens[role],
                                               email=body['email'], role=sessions.ROLES[body['role']]))
                return {}

        client = LocalAPI()
        args = ['--credentials', str(self.path), '--state', str(self.path.parent / 'import.sqlite3')]
        output, error = StringIO(), StringIO()
        editor = self.data['editor'].copy()
        with patch.dict(os.environ, {'CONTENT_IMPORT_ADMIN_EMAIL': '', 'CONTENT_IMPORT_ADMIN_PASSWORD': ''}), \
                patch('infra.content_setup.getpass', return_value=admin['password']), \
                patch('infra.content_setup.subprocess.run', side_effect=self.run_iam_script), \
                patch('infra.content_setup.HttpAPI', return_value=client), \
                redirect_stdout(output), redirect_stderr(error):
            self.assertEqual(main([*args, '--create-accounts', '--admin-email', admin['email']]), 0, error.getvalue())
        published = json.loads(output.getvalue())['published']
        self.assertEqual(len(published), 5)
        self.assertEqual([entry['version'] for entry in published], [4] * 5)
        self.assertEqual(operators(self.path)['editor'], editor)
        self.assertEqual(operators(self.path)['admin'], admin)
        events = len(client.store.outbox_events())
        with patch.dict(os.environ, {'CONTENT_IMPORT_ADMIN_EMAIL': '', 'CONTENT_IMPORT_ADMIN_PASSWORD': ''}), \
                patch('infra.content_setup.getpass', side_effect=AssertionError('Unexpected password prompt')), \
                patch('infra.content_setup.HttpAPI', return_value=client), redirect_stdout(StringIO()):
            self.assertEqual(main(args), 0)
        self.assertEqual(len(client.store.outbox_events()), events)

    def test_missing_existing_admin_credentials_fail_before_editor_creation(self):
        admin = {'email': f'{uuid4()}@example.test', 'password': 'existing-password'}
        self.iam.bootstrap(**admin)
        with self.assertRaisesRegex(SetupError, 'IAM_EXISTING_ADMIN_CREDENTIALS_REQUIRED') as caught:
            self.provision()
        self.assertEqual(self.account_count(self.data['editor']['email']), 0)
        self.assertNotIn(admin['password'], str(caught.exception))
        self.assertNotIn(self.data['admin']['password'], str(caught.exception))

    def test_non_admin_credentials_fail_before_editor_creation(self):
        self.iam.bootstrap(f'{uuid4()}@example.test', 'existing-password')
        with self.iam.transaction() as cursor:
            self.iam.insert_account(cursor, **self.data['admin'], role='patient')
        with self.assertRaisesRegex(SetupError, 'IAM_ADMIN_ROLE_REQUIRED'):
            self.provision()
        self.assertEqual(self.account_count(self.data['editor']['email']), 0)
