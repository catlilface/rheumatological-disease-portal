"""The IAM database, not a JWT claim or a BFF cache, is the session authority."""
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import secrets
import re
from uuid import UUID, uuid7

from google.protobuf.timestamp_pb2 import Timestamp
from grpc import StatusCode
from database import connect_service
from pg8000.dbapi import DatabaseError

from contracts.common.v1.metadata_pb2 import ActorContext
from contracts.grpc.v1 import iam_pb2 as api
from .content_policy import COMMANDS, COMMUNITY_COMMANDS, CONTENT_TYPES, MATERIAL_TYPES, can_access_content, publication_banned

ACCESS_TTL = timedelta(hours=168)
FAMILY_TTL = timedelta(days=30)
CONTENT_COMMAND_CLOCK_SKEW = timedelta(seconds=5)
POLICY = 'demo-medical-v1'
CABINET_ACTIONS = {
    'getOnboarding', 'finishOnboarding', 'updatePersonalInformation', 'listMedications', 'addMedication', 'updateMedication',
    'stopMedication', 'listDoses', 'markIntake', 'getReminderSettings', 'updateReminderSettings',
    'listNotifications', 'readNotification', 'listDiaryEntries', 'getDiaryEntry', 'createDiaryEntry',
    'replaceDiaryEntry', 'deleteDiaryEntry', 'listScreeningResults', 'requestPdf',
}
CABINET_COMMANDS = {'finishOnboarding', 'updatePersonalInformation', 'addMedication', 'updateMedication', 'stopMedication', 'markIntake',
                    'updateReminderSettings', 'readNotification', 'createDiaryEntry', 'replaceDiaryEntry', 'deleteDiaryEntry'}
CABINET_READS = {'getOnboarding', 'listMedications', 'listDoses', 'getReminderSettings', 'listNotifications',
                 'listDiaryEntries', 'getDiaryEntry', 'requestPdf'}
PATIENT_ACTIONS = {'cabinet': CABINET_ACTIONS, 'doctor_report': {'getReport', 'downloadOwnPdf'},
                   'cabinet_operation': {'getOperation'}}
ROLES = {'patient': api.USER_ROLE_PATIENT, 'admin': api.USER_ROLE_ADMIN, 'editor': api.USER_ROLE_EDITOR}
# The BFF owns the synthetic resource partitions. No service-wide read permission.
GUEST_ACTIONS = {
    'subject': {'startScreening'},
    'screening': {'getScreening', 'saveAnswer', 'continueAfterRedFlag', 'completeScreening', 'abandonScreening', 'getLatestResult'},
    'result': {'getExactResult', 'requestPdf', 'getExplanation', 'requestExplanation'},
    'report': {'getReport', 'downloadOwnPdf'},
    'operation': {'getOperation'},
}


def can_access(principal, action, resource_type, target, owner):
    if resource_type in CONTENT_TYPES:
        return can_access_content(principal, action, resource_type, owner)
    subject = principal.actor.subject_id
    if owner != subject or (resource_type in ('subject', 'cabinet') and target != subject):
        return False
    patient = list(principal.roles) == [api.USER_ROLE_PATIENT]
    if resource_type in PATIENT_ACTIONS:
        return patient and principal.has_medical_consent and action in PATIENT_ACTIONS[resource_type]
    return (principal.is_guest or patient) and action in GUEST_ACTIONS.get(resource_type, ())


def can_access_document(principal, request):
    resource = request.resource
    owner = request.resource_owner_subject_id == principal.actor.subject_id
    patient = list(principal.roles) == [api.USER_ROLE_PATIENT] and principal.has_medical_consent
    if resource.resource_type == 'doctor_report':
        return owner and patient and request.action in ('getFile', 'downloadFile', 'getDoctorLink', 'getOperation')
    if resource.resource_type == 'report_operation':
        return owner and (principal.is_guest or patient) and request.action == 'getOperation'
    if (resource.resource_type != 'result' or resource.version < 1
            or request.action not in ('getFile', 'downloadFile')
            or request.resource_owner_subject_id != principal.actor.subject_id):
        return False
    return principal.is_guest or (list(principal.roles) == [api.USER_ROLE_PATIENT]
                                  and principal.has_medical_consent)


def connect_db():
    return connect_service('iam')


def ts(at):
    value = Timestamp()
    value.FromDatetime(at)
    return value


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def password_digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 << 20, dklen=32)


def verify_password_hash(password, encoded):
    if not 0 < len(password) <= 256:
        raise Denied()
    salt, expected = bytes(16), bytes(32)
    if encoded and encoded.startswith('scrypt-v1:'):
        try:
            salt, expected = map(bytes.fromhex, encoded.split(':')[1:])
        except ValueError:
            raise Denied() from None
    if not hmac.compare_digest(password_digest(password, salt), expected) or not encoded or not encoded.startswith('scrypt-v1:'):
        raise Denied()


class Denied(Exception):
    def __init__(self, status=StatusCode.UNAUTHENTICATED, reason=None):
        self.status = status
        self.reason = reason or status.name


def identifier(value, version=None):
    try:
        parsed = UUID(value)
        if version and parsed.version != version:
            raise ValueError
        return parsed
    except ValueError:
        raise Denied(StatusCode.INVALID_ARGUMENT) from None


class Authority:
    def __init__(self, connect_db, key, clock=lambda: datetime.now(UTC)):
        if len(key) < 32:
            raise ValueError('IAM key must be at least 256 bits')
        self.connect_db, self.key, self.clock = connect_db, key, clock

    @contextmanager
    def transaction(self):
        with closing(self.connect_db()) as db:
            yield db.cursor()
            db.commit()  # Closing an uncommitted connection rolls back, including on errors.

    def mac(self, purpose, value):
        return hmac.digest(self.key, f'{purpose}:{value}'.encode(), 'sha256')

    def email_key(self, email):
        return self.mac('staff-email', email.strip().casefold())

    def insert_account(self, cur, email, password, role, consent=None, guest_id=None):
        if role not in ROLES or not email.strip() or len(email) > 254 or not 12 <= len(password) <= 256:
            raise Denied(StatusCode.INVALID_ARGUMENT)
        salt = secrets.token_bytes(16)
        encoded = 'scrypt-v1:' + salt.hex() + ':' + password_digest(password, salt).hex()
        # 'staff' is the legacy storage discriminator for password accounts; authorization uses principal_roles.
        params = (self.email_key(email), encoded, consent)
        if guest_id:
            try:
                cur.execute("UPDATE principals SET kind='staff',email_hmac=%s,password_hash=%s,consent_version=%s WHERE id=%s AND kind='guest' RETURNING id", (*params, guest_id))
            except DatabaseError as exc:
                detail = exc.args[0] if exc.args else None
                if isinstance(detail, dict) and detail.get('C') == '23505':
                    raise Denied(StatusCode.ALREADY_EXISTS) from None
                raise
        else:
            cur.execute("INSERT INTO principals (kind,email_hmac,password_hash,consent_version) VALUES ('staff',%s,%s,%s) ON CONFLICT (email_hmac) DO NOTHING RETURNING id", params)
        row = cur.fetchone()
        if not row:
            raise Denied(StatusCode.ALREADY_EXISTS)
        self.assign(cur, row[0], role)
        return row[0]

    def assign(self, cur, subject, role):
        cur.execute('INSERT INTO roles(code) VALUES (%s) ON CONFLICT DO NOTHING', (role,))
        cur.execute('UPDATE principal_roles SET revoked_at=now() WHERE principal_id=%s AND revoked_at IS NULL', (subject,))
        cur.execute("INSERT INTO principal_roles(principal_id,role_id,expires_at) SELECT %s,id,'infinity' FROM roles WHERE code=%s ON CONFLICT (principal_id,role_id) DO UPDATE SET revoked_at=NULL,expires_at='infinity'", (subject, role))

    def bootstrap(self, email, password):
        if not email and not password:
            return
        with self.transaction() as cur:
            cur.execute('INSERT INTO admin_bootstrap VALUES (true) ON CONFLICT DO NOTHING RETURNING singleton')
            if not cur.fetchone():
                return
            # Upgrade from an installation with an existing administrator: do not
            # use bootstrap as an alternative path to creating a second admin.
            cur.execute("SELECT 1 FROM principal_roles p JOIN roles r ON r.id=p.role_id WHERE r.code='admin' LIMIT 1")
            if not cur.fetchone():
                self.insert_account(cur, email, password, 'admin')

    def register(self, req):
        key = identifier(req.request_id)
        if req.consent_version != POLICY:
            raise Denied(StatusCode.INVALID_ARGUMENT)
        with self.transaction() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(%s)', (int.from_bytes(key.bytes[:8], signed=True),))
            cur.execute('''SELECT s.id,s.principal_id,s.generation,s.access_expires_at,s.expires_at,s.revoked_at,
                r.email_hmac,r.password_hash FROM auth_sessions s
                LEFT JOIN registration_receipts r ON r.session_id=s.id
                WHERE s.registration_request_id=%s FOR UPDATE OF s''', (key,))
            old = cur.fetchone()
            if old:
                session, subject, generation, access_end, end, revoked, original_email, original_password = old
                try:
                    if not 0 < len(req.email) <= 254 or original_email is None:
                        raise Denied()
                    verify_password_hash(req.password, original_password)
                    if not hmac.compare_digest(bytes(original_email), self.email_key(req.email)):
                        raise Denied()
                except Denied:
                    raise Denied(StatusCode.FAILED_PRECONDITION) from None
                if revoked or self.clock() >= min(access_end, end):
                    raise Denied()
                return self.pair(self.principal(cur, subject, session, end, self.clock()), generation, access_end)
            guest_id = None
            if req.guest_access_token:
                actor = self.access(cur, req.guest_access_token)
                if actor.is_guest:
                    guest_id = actor.actor.subject_id
            subject = self.insert_account(cur, req.email, req.password, 'patient', POLICY, guest_id)
            if guest_id:
                cur.execute('UPDATE auth_sessions SET revoked_at=now() WHERE principal_id=%s AND revoked_at IS NULL', (subject,))
            tokens = self.create(cur, subject)
            cur.execute('UPDATE auth_sessions SET registration_request_id=%s WHERE id=%s', (key, tokens.principal.actor.session_id))
            cur.execute('''INSERT INTO registration_receipts(session_id,email_hmac,password_hash)
                SELECT %s,email_hmac,password_hash FROM principals WHERE id=%s''',
                        (tokens.principal.actor.session_id, subject))
            return tokens

    def list_accounts(self, req):
        from .publication_restrictions import current
        if (not 1 <= req.limit <= 100 or req.offset > 2**63-1 or len(req.email) > 254
                or (req.role and req.role not in ROLES)):
            raise Denied(StatusCode.INVALID_ARGUMENT)
        with self.transaction() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            actor = self.access(cur, req.access_token)
            if list(actor.roles) != [api.USER_ROLE_ADMIN]:
                raise Denied(StatusCode.PERMISSION_DENIED)
            source = '''FROM principals p LEFT JOIN principal_roles pr ON pr.principal_id=p.id
                AND pr.revoked_at IS NULL AND pr.expires_at>now() LEFT JOIN roles r ON r.id=pr.role_id
                WHERE p.kind='staff' '''
            params = []
            if req.email:
                source += ' AND p.email_hmac=%s'
                params.append(self.email_key(req.email))
            if req.role:
                source += ' AND r.code=%s'
                params.append(req.role)
            cur.execute('SELECT count(*) ' + source, tuple(params))
            page = api.AccountDirectoryPage(total=cur.fetchone()[0])
            cur.execute("SELECT p.id, coalesce(r.code,'') " + source + ' ORDER BY p.id LIMIT %s OFFSET %s', (*params, req.limit, req.offset))
            for uid, role in cur.fetchall():
                page.items.add(id=str(uid), role=role, publication_restriction=current(cur, uid))
            return page

    def set_publication_restriction(self, req):
        from .publication_restrictions import set_restriction
        return set_restriction(self, req)

    def set_role(self, req):
        role = next((name for name, value in ROLES.items() if value == req.role), None)
        with self.transaction() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(17704488)')
            actor = self.access(cur, req.access_token)
            if api.USER_ROLE_ADMIN not in actor.roles:
                raise Denied(StatusCode.PERMISSION_DENIED)
            cur.execute('SELECT id,consent_version FROM principals WHERE email_hmac=%s FOR UPDATE', (self.email_key(req.email),))
            row = cur.fetchone()
            if not row:
                raise Denied(StatusCode.NOT_FOUND)
            if not role or str(row[0]) == actor.actor.subject_id or (role == 'patient' and row[1] != POLICY):
                raise Denied(StatusCode.INVALID_ARGUMENT)
            if role == 'admin':
                cur.execute('SELECT 1 FROM publication_restrictions WHERE subject_id=%s', (row[0],))
                if cur.fetchone():
                    raise Denied(StatusCode.FAILED_PRECONDITION, 'PROTECTED_ACCOUNT')
            self.assign(cur, row[0], role)
            cur.execute('UPDATE auth_sessions SET revoked_at=now() WHERE principal_id=%s AND revoked_at IS NULL', (row[0],))

    def accept_consent(self, token, version):
        if version != POLICY:
            raise Denied(StatusCode.INVALID_ARGUMENT)
        self.set_consent(token, version)

    def withdraw_consent(self, token):
        self.set_consent(token, None)

    def set_consent(self, token, version):
        # Reject staff before taking a principal lock. authenticate() releases
        # its session lock before the mutation transaction begins.
        if list(self.authenticate(token).roles) != [api.USER_ROLE_PATIENT]:
            raise Denied(StatusCode.PERMISSION_DENIED)
        with self.transaction() as cur:
            # Match email changes/account blocking: principal before session.
            # access() revalidates the token after waiting for this lock.
            cur.execute('''SELECT p.id FROM principals p JOIN auth_sessions s ON s.principal_id=p.id
                WHERE s.access_token_hash=%s FOR UPDATE OF p''', (digest(token),))
            if cur.fetchone() is None:
                raise Denied()
            actor = self.access(cur, token)
            if list(actor.roles) != [api.USER_ROLE_PATIENT]:
                raise Denied(StatusCode.PERMISSION_DENIED)
            cur.execute('UPDATE principals SET consent_version=%s WHERE id=%s',
                        (version, actor.actor.subject_id))

    def principal(self, cur, subject, session, expires, at):
        from .publication_restrictions import current
        cur.execute('''SELECT p.kind,r.code,p.consent_version,p.consent_generation FROM principals p
            LEFT JOIN principal_roles pr ON pr.principal_id=p.id AND pr.revoked_at IS NULL AND pr.expires_at>%s
            LEFT JOIN roles r ON r.id=pr.role_id WHERE p.id=%s AND p.blocked_at IS NULL''', (at, subject))
        row = cur.fetchone()
        if not row or (row[0] == 'staff' and row[1] not in ROLES):
            raise Denied()
        return api.Principal(actor=ActorContext(subject_id=str(subject), session_id=str(session)), is_guest=row[0] == 'guest',
                             roles=[] if row[0] == 'guest' else [ROLES[row[1]]], session_expires_at=ts(expires),
                             has_medical_consent=row[1] == 'patient' and row[2] == POLICY,
                             consent_generation=row[3], publication_restriction=current(cur, subject))

    def pair(self, principal, generation, access_end):
        # Recover the current pair for a proven guest retry, without storing bearer secrets.
        context = f'{principal.actor.session_id}:{generation}'
        return api.TokenPair(access_token=self.mac('access', context).hex(), refresh_token=self.mac('refresh', context).hex(),
                             access_expires_at=ts(access_end), refresh_expires_at=principal.session_expires_at, principal=principal)

    def create(self, cur, subject, request_id=None):
        # Order session creation against concurrent account blocking. A block
        # committed after this lock must also revoke the newly inserted row.
        cur.execute('SELECT id FROM principals WHERE id=%s FOR SHARE', (subject,))
        session, at = uuid7(), self.clock()
        principal = self.principal(cur, subject, session, at + FAMILY_TTL, at)
        tokens = self.pair(principal, 0, at + ACCESS_TTL)
        refresh = digest(tokens.refresh_token)
        cur.execute('''INSERT INTO auth_sessions(id,principal_id,issued_at,expires_at,access_expires_at,
                       access_token_hash,refresh_token_hash,guest_request_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (session, subject, at, at + FAMILY_TTL, at + ACCESS_TTL, digest(tokens.access_token), refresh, request_id))
        cur.execute('INSERT INTO session_refresh_tokens VALUES (%s,%s)', (refresh, session))
        return tokens

    def guest(self, request_id, access):
        key = identifier(request_id)
        with self.transaction() as cur:
            # Serialize creators of the same public idempotency key across replicas.
            cur.execute('SELECT pg_advisory_xact_lock(%s)', (int.from_bytes(key.bytes[:8], signed=True),))
            cur.execute('SELECT id,principal_id,generation,access_expires_at,expires_at,access_token_hash,revoked_at FROM auth_sessions WHERE guest_request_id=%s FOR UPDATE', (key,))
            old = cur.fetchone()
            if old:
                session, subject, generation, access_end, end, proof, revoked = old
                if not hmac.compare_digest(digest(access), proof):
                    raise Denied(StatusCode.ALREADY_EXISTS)
                at = self.clock()
                if revoked or at >= min(access_end, end):
                    raise Denied()
                return self.pair(self.principal(cur, subject, session, end, at), generation, access_end)
            cur.execute("INSERT INTO principals(kind) VALUES ('guest') RETURNING id")
            return self.create(cur, cur.fetchone()[0], key)

    def verify_password(self, cur, email, password):
        if not 0 < len(email) <= 254 or not 0 < len(password) <= 256:
            raise Denied()
        cur.execute("SELECT id,password_hash FROM principals WHERE email_hmac=%s AND kind='staff'", (self.email_key(email),))
        row = cur.fetchone()
        verify_password_hash(password, row[1] if row else None)
        return row[0]

    def sign_in(self, email, password):
        with self.transaction() as cur:
            return self.create(cur, self.verify_password(cur, email, password))

    def access(self, cur, token):
        cur.execute('''SELECT id,principal_id,expires_at,access_expires_at,revoked_at FROM auth_sessions
                       WHERE access_token_hash=%s FOR UPDATE''', (digest(token),))
        row = cur.fetchone()
        at = self.clock()
        if not row or row[4] or at >= min(row[2], row[3]):
            raise Denied()
        return self.principal(cur, row[1], row[0], row[2], at)

    def authenticate(self, token):
        with self.transaction() as cur:
            return self.access(cur, token)

    def end(self, token):
        with self.transaction() as cur:
            principal = self.access(cur, token)
            cur.execute('UPDATE auth_sessions SET revoked_at=%s WHERE id=%s', (self.clock(), principal.actor.session_id))

    def rotate(self, token):
        presented = digest(token)
        with self.transaction() as cur:
            cur.execute('''SELECT s.id,s.principal_id,s.expires_at,s.revoked_at,s.refresh_token_hash,s.generation
                FROM session_refresh_tokens t JOIN auth_sessions s ON s.id=t.session_id WHERE t.token_hash=%s FOR UPDATE OF s''', (presented,))
            row = cur.fetchone()
            at = self.clock()
            if not row or row[3] or at >= row[2]:
                raise Denied()
            session, subject, end, _, current, generation = row
            if hmac.compare_digest(current, presented):
                access_end = min(end, at + ACCESS_TTL)
                tokens = self.pair(self.principal(cur, subject, session, end, at), generation + 1, access_end)
                refresh = digest(tokens.refresh_token)
                cur.execute('UPDATE auth_sessions SET access_token_hash=%s,refresh_token_hash=%s,access_expires_at=%s,generation=generation+1 WHERE id=%s',
                            (digest(tokens.access_token), refresh, access_end, session))
                cur.execute('INSERT INTO session_refresh_tokens VALUES (%s,%s)', (refresh, session))
                return tokens
            cur.execute('UPDATE auth_sessions SET revoked_at=%s WHERE id=%s', (at, session))
        # A replay must COMMIT the revocation before returning UNAUTHENTICATED.
        raise Denied()

    def check(self, request, *, audience='bff'):
        if audience not in ('bff', 'content', 'documents', 'screening', 'cabinet', 'ai'):
            raise Denied(StatusCode.PERMISSION_DENIED)
        actor, resource = request.context.actor, request.resource
        subject, session = identifier(actor.subject_id, 7), identifier(actor.session_id, 7)
        target = identifier(resource.resource_id, 7)
        with self.transaction() as cur:
            cur.execute('SELECT principal_id,expires_at,revoked_at,access_expires_at FROM auth_sessions WHERE id=%s AND access_token_hash=%s FOR SHARE', (session, digest(request.access_token)))
            row = cur.fetchone()
            at = self.clock()
            live = row and str(row[0]) == str(subject) and not row[2] and at < min(row[1], row[3])
            allowed, banned = False, False
            if live:
                try:
                    p = self.principal(cur, subject, session, row[1], at)
                    if audience == 'screening' and resource.resource_type == 'survey_publication':
                        allowed = (list(p.roles) == [api.USER_ROLE_ADMIN] and request.action == 'getOperation'
                                   and str(subject) == request.resource_owner_subject_id)
                    elif audience == 'documents':
                        allowed = can_access_document(p, request)
                    elif audience == 'ai':
                        allowed = (request.resource.resource_type == 'result' and request.resource.version > 0
                                   and request.action in ('getExplanation', 'requestExplanation')
                                   and not p.is_guest and p.has_medical_consent
                                   and can_access(p, request.action, resource.resource_type, str(target),
                                                  request.resource_owner_subject_id))
                    else:
                        allowed = can_access(p, request.action, resource.resource_type, str(target), request.resource_owner_subject_id)
                        banned = publication_banned(p, request.action, resource.resource_type)
                        if audience == 'screening' and not p.is_guest:
                            allowed = allowed and p.has_medical_consent
                except Denied:
                    pass
            reason = 'ALLOW' if allowed else ('PUBLICATION_BANNED' if banned else ('ACCESS_DENIED' if live else 'ACCESS_REVOKED'))
            cur.execute('''INSERT INTO access_audit(subject_id,session_id,resource_type,resource_id,action,allowed,reason_code,evaluated_at,audience)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
                        (subject, session, resource.resource_type, target, request.action, allowed, reason, at, audience))
            expires = min(at + timedelta(seconds=5), row[1], row[3]) if allowed else at
            return api.AccessDecision(decision_id=str(cur.fetchone()[0]), allowed=allowed, reason_code=reason,
                                      evaluated_at=ts(at), expires_at=ts(expires))

    def check_share_owner(self, request):
        subject, _, share = [identifier(value, 7) for value in (request.owner_id, request.report_id, request.share_id)]
        with self.transaction() as cur:
            at = self.clock()
            try:
                principal = self.principal(cur, subject, '', at, at)
                allowed = (list(principal.roles) == [api.USER_ROLE_PATIENT] and principal.has_medical_consent
                           and request.consent_generation == principal.consent_generation)
            except Denied:
                allowed = False
            reason = 'ALLOW' if allowed else 'ACCESS_DENIED'
            cur.execute('''INSERT INTO access_audit(subject_id,resource_type,resource_id,action,allowed,reason_code,evaluated_at,audience)
                VALUES (%s,'doctor_share',%s,'redeemDoctorLink',%s,%s,%s,'documents') RETURNING id''',
                        (subject, share, allowed, reason, at))
            return api.AccessDecision(decision_id=str(cur.fetchone()[0]), allowed=allowed, reason_code=reason,
                                      evaluated_at=ts(at), expires_at=ts(at + timedelta(seconds=5) if allowed else at))

    def check_content_command(self, request):
        return self.check_command(request, audience='content')

    def update_cabinet_email(self, request):
        """Commit the login lookup and an immutable cross-owner recovery receipt."""
        command = request.command
        actor, resource = command.context.actor, command.resource
        subject, session, command_id, operation_id, target = [identifier(value, 7) for value in (
            actor.subject_id, actor.session_id, command.command_id, command.operation_id, resource.resource_id)]
        email = request.email.strip().casefold()
        if (len(request.fingerprint) != 32 or not 0 < len(request.email) <= 254
                or re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) is None
                or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in email)
                or not command.HasField('issued_at')
                or not all(0 < len(value) <= 100 and '\x00' not in value
                           for value in (command.action, resource.resource_type))):
            raise Denied(StatusCode.INVALID_ARGUMENT)
        try:
            issued = command.issued_at.ToDatetime(UTC)
        except (ValueError, OverflowError):
            raise Denied(StatusCode.INVALID_ARGUMENT) from None
        email_hmac = self.email_key(email)
        with self.transaction() as cur:
            # Serialize all commands for this subject, including concurrent
            # retries with a different operation ID but the same command ID.
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('iam-cabinet-email:' || %s,0))", (str(subject),))
            cur.execute('''SELECT operation_id,command_id,session_id,issued_at,fingerprint,email_hmac,
                resource_type,resource_id,action,error_code FROM cabinet_email_receipts
                WHERE subject_id=%s AND (operation_id=%s OR command_id=%s)''', (subject, operation_id, command_id))
            old = cur.fetchone()
            if old:
                matches = (old[0] == operation_id and old[1] == command_id and old[2] == session
                           and old[3] == issued and hmac.compare_digest(bytes(old[4]), request.fingerprint)
                           and hmac.compare_digest(bytes(old[5]), email_hmac)
                           and old[6:9] == [resource.resource_type, target, command.action])
                return api.CabinetEmailResult(error_code=old[9] if matches else 'IDEMPOTENCY_KEY_REUSED', replayed=matches)
            # Use the same principal -> session lock order as account blocking.
            # Role/consent changes also lock this principal before changing it.
            cur.execute('SELECT id FROM principals WHERE id=%s FOR UPDATE', (subject,))
            principal_exists = cur.fetchone() is not None
            cur.execute('SELECT principal_id,issued_at,expires_at,revoked_at,access_expires_at '
                        'FROM auth_sessions WHERE id=%s FOR SHARE', (session,))
            row = cur.fetchone()
            at = self.clock()
            live = bool(principal_exists and row and row[0] == subject and not row[3]
                        and at < min(row[2], row[4]))
            allowed = False
            if live:
                try:
                    principal = self.principal(cur, subject, session, row[2], at)
                    allowed = (row[1] - issued <= CONTENT_COMMAND_CLOCK_SKEW and issued - at <= CONTENT_COMMAND_CLOCK_SKEW
                               and command.action == 'updatePersonalInformation' and resource.resource_type == 'cabinet'
                               and not resource.HasField('version')
                               and can_access(principal, command.action, 'cabinet', str(target), str(subject)))
                except Denied:
                    pass
            code = '' if allowed else 'ACCESS_DENIED'
            if allowed:
                cur.execute('SAVEPOINT cabinet_email_update')
                try:
                    cur.execute('UPDATE principals SET email_hmac=%s WHERE id=%s', (email_hmac, subject))
                except DatabaseError as error:
                    cur.execute('ROLLBACK TO SAVEPOINT cabinet_email_update')
                    detail = error.args[0] if error.args else None
                    if not (isinstance(detail, dict) and detail.get('C') == '23505'
                            and detail.get('n') == 'principals_email_hmac_key'):
                        raise
                    code = 'EMAIL_ALREADY_EXISTS'
                finally:
                    cur.execute('RELEASE SAVEPOINT cabinet_email_update')
            cur.execute('''INSERT INTO cabinet_email_receipts
                (subject_id,operation_id,command_id,session_id,issued_at,fingerprint,email_hmac,
                 resource_type,resource_id,action,error_code,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (subject, operation_id, command_id, session, issued, request.fingerprint, email_hmac,
                 resource.resource_type, target, command.action, code, at))
            cur.execute('''INSERT INTO access_audit
                (subject_id,session_id,resource_type,resource_id,action,allowed,reason_code,
                 evaluated_at,audience,command_id,operation_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'cabinet',%s,%s)''',
                (subject, session, resource.resource_type, target, command.action, not code,
                 code or 'ALLOW', at, command_id, operation_id))
            return api.CabinetEmailResult(error_code=code)

    def check_cabinet_command(self, request):
        return self.check_command(request, audience='cabinet')

    def check_command(self, request, *, audience):
        actor, resource = request.context.actor, request.resource
        subject, session = identifier(actor.subject_id, 7), identifier(actor.session_id, 7)
        target = identifier(resource.resource_id, 7)
        command_id, operation_id = identifier(request.command_id, 7), identifier(request.operation_id, 7)
        if (not request.HasField('issued_at')
                or not all(0 < len(value) <= 100 and '\x00' not in value
                           for value in (request.action, resource.resource_type))
                or (resource.HasField('version') and resource.version == 0)):
            raise Denied(StatusCode.INVALID_ARGUMENT)
        try:
            issued_at = request.issued_at.ToDatetime(UTC)
        except (ValueError, OverflowError):
            raise Denied(StatusCode.INVALID_ARGUMENT) from None
        with self.transaction() as cur:
            cur.execute('SELECT principal_id,issued_at,expires_at,revoked_at,access_expires_at FROM auth_sessions '
                        'WHERE id=%s FOR SHARE', (session,))
            row = cur.fetchone()
            at = self.clock()
            live = bool(row and str(row[0]) == str(subject) and not row[3] and at < row[2])
            if live and audience == 'screening':
                live = at < row[4]
            allowed, banned = False, False
            generation = 0
            if live:
                try:
                    principal = self.principal(cur, subject, session, row[2], at)
                    within_issue_window = (row[1] - issued_at <= CONTENT_COMMAND_CLOCK_SKEW
                                           and issued_at - at <= CONTENT_COMMAND_CLOCK_SKEW)
                    if audience == 'screening' and request.action == 'publishSurvey':
                        allowed = (within_issue_window and list(principal.roles) == [api.USER_ROLE_ADMIN]
                                   and resource.resource_type == 'survey_publication' and target == operation_id
                                   and not resource.HasField('version') and request.resource_owner_subject_id == str(subject))
                    elif audience == 'screening':
                        allowed = (within_issue_window and request.action in {
                            'startScreening', 'saveAnswer', 'continueAfterRedFlag', 'completeScreening', 'abandonScreening'
                        } and (principal.is_guest or principal.has_medical_consent)
                            and can_access(principal, request.action, resource.resource_type, str(target),
                                           request.resource_owner_subject_id))
                    elif audience in ('reporting', 'documents'):
                        patient = list(principal.roles) == [api.USER_ROLE_PATIENT] and principal.has_medical_consent
                        allowed = within_issue_window and (audience == 'documents' or request.action == 'requestPdf') and (
                            (resource.resource_type == 'doctor_report' and patient and request.action in
                             ('requestPdf', 'issueDoctorLink', 'revokeDoctorLink')) or
                            (resource.resource_type == 'result' and resource.version > 0 and request.action == 'requestPdf'
                             and (principal.is_guest or patient)))
                        if allowed and request.action == 'issueDoctorLink':
                            generation = principal.consent_generation
                    elif audience == 'cabinet':
                        allowed = (within_issue_window and resource.resource_type == 'cabinet'
                                   and request.action in CABINET_COMMANDS and not resource.HasField('version')
                                   and can_access(principal, request.action, 'cabinet', str(target), str(subject)))
                    elif audience == 'content':
                        scope = ((request.action in COMMANDS and resource.resource_type in MATERIAL_TYPES)
                                 or (request.action in COMMUNITY_COMMANDS and resource.resource_type == 'community')
                                 or (request.action == 'publishSiteSetting' and resource.resource_type == 'site_settings' and target == command_id))
                        allowed = within_issue_window and scope and can_access_content(principal, request.action, resource.resource_type, '')
                        banned = within_issue_window and scope and publication_banned(principal, request.action, resource.resource_type)
                except Denied:
                    live = False
            reason = 'ALLOW' if allowed else ('PUBLICATION_BANNED' if banned else ('ACCESS_DENIED' if live else 'ACCESS_REVOKED'))
            cur.execute('''INSERT INTO access_audit
                (subject_id,session_id,resource_type,resource_id,action,allowed,reason_code,
                 evaluated_at,audience,command_id,operation_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
                        (subject, session, resource.resource_type, target, request.action, allowed,
                         reason, at, audience, command_id, operation_id))
            return api.AccessDecision(decision_id=str(cur.fetchone()[0]), allowed=allowed, reason_code=reason,
                                      evaluated_at=ts(at), consent_generation=generation,
                                      expires_at=ts(min(at + timedelta(seconds=5), row[2], row[4] if audience == 'screening' else row[2]) if allowed else at))
