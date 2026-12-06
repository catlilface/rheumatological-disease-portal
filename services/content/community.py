"""Topics require approval; replies publish immediately. Mutations and receipts are atomic."""
from datetime import UTC, datetime, timedelta
import json
from uuid import uuid7

from contracts.grpc.v1.iam_pb2 import CheckContentCommandAccessRequest
from .domain import Rejected
from .workflow import uuid7_string


def text(value, limit):
    if not 0 < len(value) <= limit or '\x00' in value:
        raise Rejected('INVALID_COMMAND')
    return value


def ref(kind, ident, **extra):
    return dict(resource_type=kind, resource_id=str(ident), **extra)


def visible(cur, ident, kind):
    cur.execute('''SELECT m.parent FROM community_messages m LEFT JOIN community_messages p ON p.id=m.parent
        WHERE m.id=%s AND m.published_at IS NOT NULL AND NOT m.hidden
        AND (m.parent IS NULL OR (p.published_at IS NOT NULL AND NOT p.hidden))''', (ident,))
    row = cur.fetchone()
    return row is not None and ('topic' if row[0] is None else 'post') == kind


def apply(cur, info, x):
    actor, mid, parent = info.actor.subject_id, info.command_id, None
    if x.action in ('submitTopic', 'submitPost'):
        kind = 'topic' if x.action == 'submitTopic' else 'post'
        title = text(x.title, 160) if kind == 'topic' else None
        if kind == 'post':
            parent = x.target_id
            if not visible(cur, parent, 'topic'):
                raise Rejected('NOT_FOUND')
        cur.execute('INSERT INTO community_authors(subject_id) VALUES (%s) ON CONFLICT DO NOTHING', (actor,))
        cur.execute('INSERT INTO community_messages(id,parent,author,title,body,published_at) '
                    'VALUES (%s,%s,%s,%s,%s,CASE WHEN %s THEN clock_timestamp() ELSE NULL END)',
                    (mid, parent, actor, title, text(x.body, 4000), kind == 'post'))
        if kind == 'post':
            return [ref(kind, mid)]
        reason = None
    elif x.action in ('deleteTopic', 'deletePost'):
        reason = text(x.reason.strip(), 500)
        cur.execute('SELECT parent FROM community_messages WHERE id=%s', (x.target_id,))
        row = cur.fetchone()
        if row is None or (row[0] is None) != (x.action == 'deleteTopic'):
            raise Rejected('NOT_FOUND')
        parent = row[0]
        if parent is not None and (not uuid7_string(x.parent_topic_id) or str(parent) != x.parent_topic_id):
            raise Rejected('NOT_FOUND')
        cur.execute('UPDATE community_messages SET hidden=true WHERE id=%s', (x.target_id,))
        cur.execute('INSERT INTO community_moderation_actions '
                    '(operation_id,command_id,message_id,actor_id,action,reason) VALUES (%s,%s,%s,%s,%s,%s)',
                    (info.operation_id, info.command_id, x.target_id, actor, x.action, reason))
        return [ref('post' if parent else 'topic', x.target_id)]
    elif x.action == 'flagContent':
        mid, kind, reason = x.target_id, x.target_kind, text(x.reason, 500)
        if not visible(cur, mid, kind):
            raise Rejected('NOT_FOUND')
    elif x.action == 'moderateContent':
        cur.execute('''SELECT c.message_id,c.reason,m.parent FROM community_cases c
            JOIN community_messages m ON m.id=c.message_id WHERE c.id=%s AND c.decision IS NULL''', (x.target_id,))
        row = cur.fetchone()
        if row is None:
            raise Rejected('NOT_FOUND')
        mid, complaint, parent = row
        if x.expected_version != 1:
            raise Rejected('CASE_VERSION_CONFLICT')
        if x.decision not in (('hide', 'dismiss') if complaint else ('approve', 'reject')):
            raise Rejected('INVALID_MODERATION_ACTION')
        if x.decision == 'approve':
            cur.execute('SELECT hidden FROM community_messages WHERE id=%s', (mid,))
            if cur.fetchone()[0]:
                raise Rejected('NOT_FOUND')
            if parent and not visible(cur, parent, 'topic'):
                raise Rejected('NOT_FOUND')
            cur.execute('UPDATE community_messages SET published_at=clock_timestamp() WHERE id=%s', (mid,))
        elif x.decision == 'hide':
            cur.execute('UPDATE community_messages SET hidden=true WHERE id=%s', (mid,))
        cur.execute('''UPDATE community_cases SET decision=%s,decision_reason=%s,decided_by=%s,decided_at=clock_timestamp()
            WHERE id=%s''', (x.decision, text(x.reason, 500) if x.reason else None, actor, x.target_id))
        return [ref('post' if parent else 'topic', mid)]
    else:
        raise Rejected('INVALID_COMMAND')
    cid = str(uuid7())
    cur.execute('INSERT INTO community_cases(id,message_id,opened_by,reason) VALUES (%s,%s,%s,%s)', (cid, mid, actor, reason))
    return [ref(kind, mid), ref('case', cid, version=1)]


def execute(tx, command, authorize, rejection=None):
    info, x, cur = command.metadata, command.community, tx.cursor
    # Serialize moderation and visibility changes (including hiding a reply's parent).
    # Reads use MVCC and never take this lock. Kafka redelivery is a no-op.
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended('community:writes',0))")
    cur.execute('SELECT 1 FROM community_operations WHERE id=%s OR command_id=%s', (info.operation_id, info.command_id))
    if cur.fetchone():
        return
    outcome = dict(operation_id=info.operation_id, updated_at=datetime.now(UTC).isoformat(), resources=[])
    try:
        if rejection or info.schema_version != 1 or not info.HasField('issued_at'):
            raise Rejected(rejection or 'INVALID_COMMAND')
        if x.action != 'submitTopic' and not uuid7_string(x.target_id):
            raise Rejected('NOT_FOUND')
        check = CheckContentCommandAccessRequest(action=x.action, command_id=info.command_id, operation_id=info.operation_id, issued_at=info.issued_at)
        check.context.actor.CopyFrom(info.actor)
        check.context.request_id = info.command_id
        check.resource.resource_type, check.resource.resource_id = 'community', x.target_id or info.command_id
        decision = authorize(check)
        if not decision.allowed:
            raise Rejected('PUBLICATION_BANNED' if decision.reason_code == 'PUBLICATION_BANNED' else 'ACCESS_DENIED')
        expires = decision.expires_at.ToDatetime(UTC)
        if expires > decision.evaluated_at.ToDatetime(UTC) + timedelta(seconds=5) or datetime.now(UTC) >= expires:
            raise TimeoutError('Expired authorization')  # Roll back; retry for a fresh decision.
        with tx.mutation():
            outcome['resources'] = apply(cur, info, x)
        outcome['state'] = 'succeeded'
    except Rejected as err:
        outcome.update(state='rejected', error=dict(code=err.code, message=err.code.lower().replace('_', ' ')))
    cur.execute('INSERT INTO community_operations(id,command_id,subject_id,outcome) VALUES (%s,%s,%s,%s)',
                (info.operation_id, info.command_id, info.actor.subject_id, json.dumps(outcome)))
