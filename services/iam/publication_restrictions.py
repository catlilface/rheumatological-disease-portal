"""An authoring restriction, independent of login and session revocation."""
from hashlib import sha256
import json

from grpc import StatusCode
from contracts.grpc.v1 import iam_pb2 as api
from .sessions import Denied, identifier, ts


def current(cur, subject):
    cur.execute('SELECT reason,since FROM publication_restrictions WHERE subject_id=%s', (subject,))
    row = cur.fetchone()
    return api.PublicationRestriction(active=True, reason=row[0], since=ts(row[1])) if row else api.PublicationRestriction()


def set_restriction(authority, req):
    key, subject = identifier(req.request_id), identifier(req.subject_id, 7)
    reason = req.reason.strip()
    if not 1 <= len(reason) <= 500 or '\x00' in reason:
        raise Denied(StatusCode.INVALID_ARGUMENT)
    # Fingerprint original input: reusing a key with a changed body is a conflict.
    fingerprint = sha256(json.dumps([str(subject), req.active, req.reason], ensure_ascii=True).encode()).digest()
    with authority.transaction() as cur:
        # Same order as SetRole, including its session reads and user row lock.
        cur.execute('SELECT pg_advisory_xact_lock(17704488)')
        actor = authority.access(cur, req.access_token)
        if list(actor.roles) != [api.USER_ROLE_ADMIN]:
            raise Denied(StatusCode.PERMISSION_DENIED)
        cur.execute('SELECT fingerprint,result FROM publication_restriction_audit WHERE actor_id=%s AND request_id=%s',
                    (actor.actor.subject_id, key))
        old = cur.fetchone()
        if old:
            if old[0] != fingerprint:
                raise Denied(StatusCode.ABORTED, 'IDEMPOTENCY_KEY_REUSED')
            return api.PublicationRestriction.FromString(old[1])
        cur.execute("SELECT id,kind FROM principals WHERE id=%s FOR UPDATE", (subject,))
        target = cur.fetchone()
        if not target or target[1] == 'guest':
            raise Denied(StatusCode.NOT_FOUND)
        cur.execute("SELECT 1 FROM principal_roles pr JOIN roles r ON r.id=pr.role_id WHERE pr.principal_id=%s "
                    "AND pr.revoked_at IS NULL AND pr.expires_at>%s AND r.code='admin'", (subject, authority.clock()))
        if str(subject) == actor.actor.subject_id or cur.fetchone():
            raise Denied(StatusCode.FAILED_PRECONDITION, 'PROTECTED_ACCOUNT')
        at = authority.clock()
        if req.active:
            cur.execute('INSERT INTO publication_restrictions(subject_id,reason,since) VALUES (%s,%s,%s) '
                        'ON CONFLICT(subject_id) DO UPDATE SET reason=EXCLUDED.reason,since=EXCLUDED.since',
                        (subject, reason, at))
        else:
            cur.execute('DELETE FROM publication_restrictions WHERE subject_id=%s', (subject,))
        result = current(cur, subject)
        cur.execute('INSERT INTO publication_restriction_audit '
                    '(actor_id,request_id,subject_id,active,reason,occurred_at,fingerprint,result) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                    (actor.actor.subject_id, key, subject, req.active, reason, at, fingerprint,
                     result.SerializeToString(deterministic=True)))
        return result
