"""Login email changes and recovery receipts against real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import secrets
from threading import Event
import unittest
from uuid import uuid4, uuid7
from unittest.mock import Mock, patch

from grpc import StatusCode
from pg8000.dbapi import DatabaseError
from contracts.grpc.v1 import iam_pb2 as api

from ..sessions import Authority, Denied, POLICY, connect_db
from .fixtures import staff_fixture


class CabinetEmail(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(UTC)
        self.iam = Authority(connect_db, secrets.token_bytes(32), lambda: self.now)
        self.password = 'cabinet-email-test-password'
        self.email, self.login = self.patient()

    def patient(self):
        email = f'{uuid7()}@example.test'
        return email, self.iam.register(api.RegisterPatientRequest(request_id=str(uuid4()), email=email,
            password=self.password, consent_version=POLICY))

    def request(self, login=None, email=None):
        login = login or self.login
        req = api.UpdateCabinetEmailRequest(fingerprint=secrets.token_bytes(32), email=email or f'{uuid7()}@example.test')
        cmd = req.command
        cmd.context.actor.CopyFrom(login.principal.actor)
        cmd.context.request_id = str(uuid7())
        cmd.command_id, cmd.operation_id = str(uuid7()), str(uuid7())
        cmd.action = 'updatePersonalInformation'
        cmd.resource.resource_type, cmd.resource.resource_id = 'cabinet', login.principal.actor.subject_id
        cmd.issued_at.FromDatetime(self.now)
        return req

    def denied(self, call, *args, status=StatusCode.UNAUTHENTICATED):
        with self.assertRaises(Denied) as caught:
            call(*args)
        self.assertEqual(caught.exception.status, status)

    def email_hmac(self, login=None):
        with self.iam.transaction() as cur:
            cur.execute('SELECT email_hmac FROM principals WHERE id=%s', ((login or self.login).principal.actor.subject_id,))
            value = cur.fetchone()[0]
        return bytes(value) if value is not None else None

    def test_change_updates_login_and_preserves_existing_session_and_password(self):
        req = self.request()
        req.email = '  ' + req.email.upper() + '  '
        result = self.iam.update_cabinet_email(req)
        self.assertEqual(result.error_code, '')
        self.assertFalse(result.replayed)
        self.denied(self.iam.sign_in, self.email, self.password)
        self.assertEqual(self.iam.sign_in(req.email.strip().lower(), self.password).principal.actor.subject_id,
                         self.login.principal.actor.subject_id)
        self.assertEqual(self.iam.authenticate(self.login.access_token).actor, self.login.principal.actor)
        self.assertEqual(self.email_hmac(), self.iam.email_key(req.email))
        with self.iam.transaction() as cur:
            cur.execute('SELECT session_id,command_id,fingerprint,email_hmac,error_code FROM cabinet_email_receipts '
                        'WHERE subject_id=%s AND operation_id=%s',
                        (req.command.context.actor.subject_id, req.command.operation_id))
            row = cur.fetchone()
        self.assertEqual(tuple(str(value) for value in row[:2]),
                         (req.command.context.actor.session_id, req.command.command_id))
        self.assertEqual((bytes(row[2]), bytes(row[3]), row[4]), (req.fingerprint, self.iam.email_key(req.email), ''))

    def test_registration_replay_preserves_original_credentials_after_email_changes(self):
        registration = api.RegisterPatientRequest(request_id=str(uuid4()), email=f'{uuid7()}@example.test',
            password=self.password, consent_version=POLICY)
        login = self.iam.register(registration)
        for _ in range(2):
            edit = self.request(login)
            self.assertEqual(self.iam.update_cabinet_email(edit).error_code, '')
            self.assertEqual(self.iam.register(registration), login)
            self.assertEqual(self.email_hmac(login), self.iam.email_key(edit.email))
            changed = api.RegisterPatientRequest()
            changed.CopyFrom(registration)
            changed.email = edit.email
            self.denied(self.iam.register, changed, status=StatusCode.FAILED_PRECONDITION)
            changed.CopyFrom(registration)
            changed.password = 'different-registration-password'
            self.denied(self.iam.register, changed, status=StatusCode.FAILED_PRECONDITION)
        # Reusing the old email for another account must not redirect a replay.
        reused = api.RegisterPatientRequest()
        reused.CopyFrom(registration)
        reused.request_id = str(uuid4())
        other = self.iam.register(reused)
        self.assertNotEqual(other.principal.actor.subject_id, login.principal.actor.subject_id)
        self.assertEqual(self.iam.register(registration), login)
        normalized = api.RegisterPatientRequest()
        normalized.CopyFrom(registration)
        normalized.email = '  ' + registration.email.upper() + '  '
        self.assertEqual(self.iam.register(normalized), login)
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(list(workers.map(self.iam.register, (registration, registration))), [login, login])
        self.assertEqual(self.iam.sign_in(edit.email, self.password).principal.actor.subject_id,
                         login.principal.actor.subject_id)

    def test_registration_replay_after_email_edit_respects_rotation_revocation_and_expiry(self):
        registration = api.RegisterPatientRequest(request_id=str(uuid4()), email=f'{uuid7()}@example.test',
            password=self.password, consent_version=POLICY)
        login = self.iam.register(registration)
        self.assertEqual(self.iam.update_cabinet_email(self.request(login)).error_code, '')
        self.iam.withdraw_consent(login.access_token)
        self.assertFalse(self.iam.register(registration).principal.has_medical_consent)
        rotated = self.iam.rotate(login.refresh_token)
        self.assertEqual(self.iam.register(registration), rotated)
        self.iam.end(rotated.access_token)
        self.denied(self.iam.register, registration)
        registration.request_id, registration.email = str(uuid4()), f'{uuid7()}@example.test'
        login = self.iam.register(registration)
        self.assertEqual(self.iam.update_cabinet_email(self.request(login)).error_code, '')
        self.now += timedelta(days=31)
        self.denied(self.iam.register, registration)

    def test_registration_receipt_cannot_be_rewritten_or_deleted(self):
        session = self.login.principal.actor.session_id
        for statement in ('UPDATE registration_receipts SET email_hmac=email_hmac WHERE session_id=%s',
                          'DELETE FROM registration_receipts WHERE session_id=%s'):
            with self.subTest(statement=statement):
                with self.assertRaises(DatabaseError) as caught, self.iam.transaction() as cur:
                    cur.execute(statement, (session,))
                self.assertEqual(caught.exception.args[0]['C'], '42501')

    def test_registration_receipt_failure_rolls_back_the_account_and_session(self):
        registration = api.RegisterPatientRequest(request_id=str(uuid4()), email=f'{uuid7()}@example.test',
            password=self.password, consent_version=POLICY)
        transaction = self.iam.transaction
        @contextmanager
        def fail_receipt():
            with transaction() as cursor:
                proxy = Mock(wraps=cursor)
                def execute(statement, *args):
                    if 'INSERT INTO registration_receipts' in statement:
                        raise OSError('synthetic registration receipt failure')
                    return cursor.execute(statement, *args)
                proxy.execute.side_effect = execute
                yield proxy
        with patch.object(self.iam, 'transaction', fail_receipt), self.assertRaises(OSError):
            self.iam.register(registration)
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM principals WHERE email_hmac=%s', (self.iam.email_key(registration.email),))
            self.assertEqual(cur.fetchone()[0], 0)
            cur.execute('SELECT count(*) FROM auth_sessions WHERE registration_request_id=%s', (registration.request_id,))
            self.assertEqual(cur.fetchone()[0], 0)
        login = self.iam.register(registration)
        self.assertEqual(self.iam.register(registration), login)

    def test_registration_from_old_writer_captures_receipt_at_commit(self):
        for from_guest in (False, True):
            with self.subTest(from_guest=from_guest):
                registration = api.RegisterPatientRequest(request_id=str(uuid4()), email=f'{uuid7()}@example.test',
                    password=self.password, consent_version=POLICY)
                guest = self.iam.guest(str(uuid4()), '') if from_guest else None
                if guest:
                    registration.guest_access_token = guest.access_token
                transaction = self.iam.transaction
                skipped = 0
                @contextmanager
                def old_writer():
                    nonlocal skipped
                    with transaction() as cursor:
                        proxy = Mock(wraps=cursor)
                        def execute(statement, *args):
                            nonlocal skipped
                            # The pre-008 binary writes the registration session
                            # but has no explicit registration_receipts INSERT.
                            if 'INSERT INTO registration_receipts' in statement:
                                skipped += 1
                                return None
                            return cursor.execute(statement, *args)
                        proxy.execute.side_effect = execute
                        yield proxy
                with patch.object(self.iam, 'transaction', old_writer):
                    login = self.iam.register(registration)
                self.assertEqual(skipped, 1, 'old-writer emulation did not omit the receipt insert')
                with self.iam.transaction() as cur:
                    cur.execute('SELECT email_hmac FROM registration_receipts WHERE session_id=%s',
                                (login.principal.actor.session_id,))
                    receipt = cur.fetchone()
                self.assertIsNotNone(receipt, 'old writer committed a registration without a receipt')
                self.assertEqual(bytes(receipt[0]), self.iam.email_key(registration.email))
                self.assertEqual(self.iam.register(registration), login)
                if guest:
                    self.assertEqual(login.principal.actor.subject_id, guest.principal.actor.subject_id)
                    self.denied(self.iam.authenticate, guest.access_token)
                self.assertEqual(self.iam.update_cabinet_email(self.request(login)).error_code, '')
                # Retagging the session must not overwrite the original proof
                # with the now-current login address.
                with self.iam.transaction() as cur:
                    cur.execute('UPDATE auth_sessions SET registration_request_id=registration_request_id WHERE id=%s',
                                (login.principal.actor.session_id,))
                self.assertEqual(self.iam.register(registration), login)

    def test_success_replays_after_revocation_without_reapplying_an_older_address(self):
        first, second = self.request(), self.request()
        self.assertEqual(self.iam.update_cabinet_email(first).error_code, '')
        self.assertEqual(self.iam.update_cabinet_email(second).error_code, '')
        self.iam.end(self.login.access_token)
        self.now += timedelta(days=40)
        result = self.iam.update_cabinet_email(first)
        self.assertEqual(result.error_code, '')
        self.assertTrue(result.replayed)
        self.assertEqual(self.email_hmac(), self.iam.email_key(second.email))
        self.assertEqual(self.iam.update_cabinet_email(self.request()).error_code, 'ACCESS_DENIED')

    def test_conflict_replays_after_address_becomes_available(self):
        occupied, other = self.patient()
        req = self.request(email=occupied)
        result = self.iam.update_cabinet_email(req)
        self.assertEqual(result.error_code, 'EMAIL_ALREADY_EXISTS')
        self.assertFalse(result.replayed)
        self.assertEqual(self.email_hmac(), self.iam.email_key(self.email))
        self.assertEqual(self.iam.update_cabinet_email(self.request(other)).error_code, '')
        replay = self.iam.update_cabinet_email(req)
        self.assertTrue(replay.replayed)
        self.assertEqual(replay.error_code, 'EMAIL_ALREADY_EXISTS')
        self.assertEqual(self.iam.update_cabinet_email(self.request(email=occupied)).error_code, '')

    def test_receipt_rejects_rebinding_session_command_operation_fingerprint_email_or_time(self):
        req = self.request()
        self.assertEqual(self.iam.update_cabinet_email(req).error_code, '')
        session = self.iam.sign_in(req.email, self.password).principal.actor.session_id
        for field in ('session', 'command', 'operation', 'fingerprint', 'email', 'time'):
            with self.subTest(field=field):
                changed = api.UpdateCabinetEmailRequest()
                changed.CopyFrom(req)
                if field == 'session': changed.command.context.actor.session_id = session
                elif field == 'command': changed.command.command_id = str(uuid7())
                elif field == 'operation': changed.command.operation_id = str(uuid7())
                elif field == 'fingerprint': changed.fingerprint = secrets.token_bytes(32)
                elif field == 'email': changed.email = f'{uuid7()}@example.test'
                else: changed.command.issued_at.FromDatetime(self.now + timedelta(seconds=1))
                self.assertEqual(self.iam.update_cabinet_email(changed).error_code, 'IDEMPOTENCY_KEY_REUSED')
        self.assertEqual(self.email_hmac(), self.iam.email_key(req.email))

    def test_new_mutations_require_patient_consent_live_session_and_own_cabinet(self):
        for fault in ('owner', 'action', 'resource', 'version', 'future', 'before_session', 'consent', 'revoked', 'expired', 'blocked'):
            with self.subTest(fault=fault):
                email, login = self.patient()
                req = self.request(login)
                if fault == 'owner': req.command.resource.resource_id = str(uuid7())
                elif fault == 'action': req.command.action = 'updateSnils'
                elif fault == 'resource': req.command.resource.resource_type = 'doctor_report'
                elif fault == 'version': req.command.resource.version = 1
                elif fault == 'future': req.command.issued_at.FromDatetime(self.now + timedelta(minutes=1))
                elif fault == 'before_session': req.command.issued_at.FromDatetime(self.now - timedelta(minutes=1))
                elif fault == 'consent': self.iam.withdraw_consent(login.access_token)
                elif fault == 'revoked': self.iam.end(login.access_token)
                elif fault == 'expired':
                    with self.iam.transaction() as cur:
                        cur.execute('UPDATE auth_sessions SET expires_at=%s WHERE id=%s',
                                    (self.now + timedelta(seconds=1), login.principal.actor.session_id))
                    self.now += timedelta(seconds=2)
                else:
                    with self.iam.transaction() as cur:
                        cur.execute('UPDATE principals SET blocked_at=%s WHERE id=%s', (self.now, login.principal.actor.subject_id))
                self.assertEqual(self.iam.update_cabinet_email(req).error_code, 'ACCESS_DENIED')
                self.assertEqual(self.email_hmac(login), self.iam.email_key(email))
        for role in ('editor', 'admin', 'guest'):
            with self.subTest(role=role):
                if role == 'guest': login = self.iam.guest(str(uuid4()), '')
                else:
                    email = f'{uuid7()}@example.test'
                    staff_fixture(self.iam, email, self.password, role)
                    login = self.iam.sign_in(email, self.password)
                before = self.email_hmac(login)
                self.assertEqual(self.iam.update_cabinet_email(self.request(login)).error_code, 'ACCESS_DENIED')
                self.assertEqual(self.email_hmac(login), before)

    def test_denial_is_durable_when_consent_is_later_restored(self):
        req = self.request()
        self.iam.withdraw_consent(self.login.access_token)
        self.assertEqual(self.iam.update_cabinet_email(req).error_code, 'ACCESS_DENIED')
        with self.iam.transaction() as cur:
            cur.execute('UPDATE principals SET consent_version=%s WHERE id=%s', (POLICY, self.login.principal.actor.subject_id))
        result = self.iam.update_cabinet_email(req)
        self.assertEqual(result.error_code, 'ACCESS_DENIED')
        self.assertTrue(result.replayed)
        self.assertEqual(self.email_hmac(), self.iam.email_key(self.email))

    def test_concurrent_exact_retries_mutate_once(self):
        req = self.request()
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(self.iam.update_cabinet_email, (req, req)))
        self.assertEqual([r.error_code for r in results], ['', ''])
        self.assertEqual(sorted(r.replayed for r in results), [False, True])
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM cabinet_email_receipts WHERE subject_id=%s AND operation_id=%s',
                        (req.command.context.actor.subject_id, req.command.operation_id))
            self.assertEqual(cur.fetchone()[0], 1)

    def test_concurrent_accounts_cannot_claim_the_same_login_address(self):
        _, other = self.patient()
        shared = f'{uuid7()}@example.test'
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(self.iam.update_cabinet_email, (self.request(email=shared), self.request(other, shared))))
        self.assertEqual(sorted(r.error_code for r in results), ['', 'EMAIL_ALREADY_EXISTS'])
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM principals WHERE email_hmac=%s', (self.iam.email_key(shared),))
            self.assertEqual(cur.fetchone()[0], 1)

    def test_email_and_consent_withdrawal_complete_in_either_lock_order(self):
        # Force the competing transaction to reach its lock while the first
        # still holds the principal; the old session-first path deadlocks here.
        for first in ('email', 'withdraw'):
            with self.subTest(first=first):
                original_email, login = self.patient()
                request = self.request(login)
                first_locked, second_attempted = Event(), Event()
                authorities = {role: Authority(connect_db, self.iam.key, lambda: self.now)
                               for role in ('email', 'withdraw')}

                def observe(authority, role):
                    transaction = authority.transaction
                    @contextmanager
                    def observed():
                        with transaction() as cursor:
                            proxy = Mock(wraps=cursor)
                            def execute(statement, *args):
                                sql = ' '.join(statement.split())
                                principal_lock = (('FROM principals' in sql and 'FOR UPDATE' in sql)
                                                  or sql.startswith('UPDATE principals SET consent_version='))
                                if principal_lock and role != first:
                                    second_attempted.set()
                                result = cursor.execute(statement, *args)
                                if principal_lock and role == first and not first_locked.is_set():
                                    first_locked.set()
                                    self.assertTrue(second_attempted.wait(5), 'second transaction did not reach its lock')
                                return result
                            proxy.execute.side_effect = execute
                            yield proxy
                    return observed

                calls = {'email': lambda: authorities['email'].update_cabinet_email(request),
                         'withdraw': lambda: authorities['withdraw'].withdraw_consent(login.access_token)}
                second = 'withdraw' if first == 'email' else 'email'
                with patch.object(authorities['email'], 'transaction', observe(authorities['email'], 'email')), \
                        patch.object(authorities['withdraw'], 'transaction', observe(authorities['withdraw'], 'withdraw')), \
                        ThreadPoolExecutor(max_workers=2) as pool:
                    winner = pool.submit(calls[first])
                    self.assertTrue(first_locked.wait(5), 'first transaction did not acquire its lock')
                    follower = pool.submit(calls[second])
                    results = {first: winner.result(timeout=10), second: follower.result(timeout=10)}
                self.assertIsNone(results['withdraw'])
                self.assertEqual(results['email'].error_code, '' if first == 'email' else 'ACCESS_DENIED')
                self.assertEqual(self.email_hmac(login), self.iam.email_key(request.email if first == 'email' else original_email))
                self.assertFalse(self.iam.authenticate(login.access_token).has_medical_consent)

    def test_withdrawal_revalidates_token_after_locking_its_owner(self):
        for change in ('revoke', 'rotate', 'expire'):
            with self.subTest(change=change):
                _, login = self.patient()
                authority = Authority(connect_db, self.iam.key, lambda: self.now)
                transaction = authority.transaction
                changed = False
                @contextmanager
                def interleaved():
                    nonlocal changed
                    with transaction() as cursor:
                        proxy = Mock(wraps=cursor)
                        def execute(statement, *args):
                            nonlocal changed
                            result = cursor.execute(statement, *args)
                            sql = ' '.join(statement.split())
                            if 'FROM principals' in sql and 'FOR UPDATE' in sql and not changed:
                                changed = True
                                if change == 'revoke': self.iam.end(login.access_token)
                                elif change == 'rotate': self.iam.rotate(login.refresh_token)
                                else: self.now += timedelta(days=31)
                            return result
                        proxy.execute.side_effect = execute
                        yield proxy
                with patch.object(authority, 'transaction', interleaved):
                    self.denied(authority.withdraw_consent, login.access_token)
                self.assertTrue(changed, 'token change was not exercised')
                with self.iam.transaction() as cur:
                    cur.execute('SELECT consent_version FROM principals WHERE id=%s', (login.principal.actor.subject_id,))
                    self.assertEqual(cur.fetchone()[0], POLICY)

    def test_staff_withdrawal_does_not_deadlock_with_rejected_self_role_change(self):
        # A self-role change holds the staff session before rejecting its target.
        # Withdrawal must reject staff without taking the opposite principal lock.
        email = f'{uuid7()}@example.test'
        staff_fixture(self.iam, email, self.password, 'admin')
        login = self.iam.sign_in(email, self.password)
        request = api.SetRoleRequest(access_token=login.access_token, email=email, role=api.USER_ROLE_ADMIN)
        session_locked, withdrawal_attempted = Event(), Event()
        authorities = {role: Authority(connect_db, self.iam.key, lambda: self.now)
                       for role in ('role', 'withdraw')}
        def observe(authority, role):
            transaction = authority.transaction
            @contextmanager
            def observed():
                with transaction() as cursor:
                    proxy = Mock(wraps=cursor)
                    def execute(statement, *args):
                        sql = ' '.join(statement.split())
                        principal_lock = 'FROM principals' in sql and 'FOR UPDATE' in sql
                        session_lock = 'FROM auth_sessions' in sql and 'FOR UPDATE' in sql
                        if role == 'role' and principal_lock:
                            self.assertTrue(withdrawal_attempted.wait(5), 'withdrawal did not attempt authentication')
                        if role == 'withdraw' and session_lock:
                            withdrawal_attempted.set()
                        result = cursor.execute(statement, *args)
                        if role == 'role' and session_lock:
                            session_locked.set()
                        if role == 'withdraw' and principal_lock:
                            withdrawal_attempted.set()
                        return result
                    proxy.execute.side_effect = execute
                    yield proxy
            return observed
        def denied(call, *args):
            with self.assertRaises(Denied) as caught:
                call(*args)
            return caught.exception.status
        with patch.object(authorities['role'], 'transaction', observe(authorities['role'], 'role')), \
                patch.object(authorities['withdraw'], 'transaction', observe(authorities['withdraw'], 'withdraw')), \
                ThreadPoolExecutor(max_workers=2) as pool:
            role = pool.submit(denied, authorities['role'].set_role, request)
            self.assertTrue(session_locked.wait(5), 'role change did not lock its session')
            withdrawal = pool.submit(denied, authorities['withdraw'].withdraw_consent, login.access_token)
            self.assertEqual(role.result(timeout=10), StatusCode.INVALID_ARGUMENT)
            self.assertEqual(withdrawal.result(timeout=10), StatusCode.PERMISSION_DENIED)

    def test_invalid_fingerprint_email_and_command_identity_do_not_mutate(self):
        mutations = [lambda req: setattr(req, 'fingerprint', b''),
                     lambda req: setattr(req, 'fingerprint', b'x' * 31),
                     lambda req: setattr(req, 'fingerprint', b'x' * 33),
                     lambda req: setattr(req, 'email', ''),
                     lambda req: setattr(req, 'email', 'no-address'),
                     lambda req: setattr(req, 'email', 'patient@localhost'),
                     lambda req: setattr(req, 'email', 'bad\n@example.test'),
                     lambda req: setattr(req, 'email', 'bad\x00@example.test'),
                     lambda req: setattr(req.command, 'command_id', str(uuid4())),
                     lambda req: req.command.ClearField('issued_at')]
        for mutate in mutations:
            req = self.request()
            mutate(req)
            self.denied(self.iam.update_cabinet_email, req, status=StatusCode.INVALID_ARGUMENT)
        self.assertEqual(self.email_hmac(), self.iam.email_key(self.email))

    def test_receipt_write_failure_rolls_back_the_login_change(self):
        req = self.request()
        original = self.iam.transaction
        @contextmanager
        def fail_receipt():
            with original() as cursor:
                proxy = Mock(wraps=cursor)
                def execute(statement, *args):
                    if 'INSERT INTO cabinet_email_receipts' in statement:
                        raise OSError('synthetic receipt-write failure')
                    return cursor.execute(statement, *args)
                proxy.execute.side_effect = execute
                yield proxy
        with patch.object(self.iam, 'transaction', fail_receipt), self.assertRaises(OSError):
            self.iam.update_cabinet_email(req)
        self.assertEqual(self.email_hmac(), self.iam.email_key(self.email))
        with self.iam.transaction() as cur:
            cur.execute('SELECT count(*) FROM cabinet_email_receipts WHERE subject_id=%s AND operation_id=%s',
                        (req.command.context.actor.subject_id, req.command.operation_id))
            self.assertEqual(cur.fetchone()[0], 0)
        self.assertEqual(self.iam.update_cabinet_email(req).error_code, '')

    def test_application_cannot_rewrite_or_delete_a_receipt(self):
        req = self.request()
        self.assertEqual(self.iam.update_cabinet_email(req).error_code, '')
        for statement in ("UPDATE cabinet_email_receipts SET error_code='ACCESS_DENIED' WHERE subject_id=%s",
                          'DELETE FROM cabinet_email_receipts WHERE subject_id=%s'):
            with self.subTest(statement=statement):
                with self.assertRaises(DatabaseError) as caught, self.iam.transaction() as cur:
                    cur.execute(statement, (req.command.context.actor.subject_id,))
                self.assertEqual(caught.exception.args[0]['C'], '42501')
        self.assertTrue(self.iam.update_cabinet_email(req).replayed)
