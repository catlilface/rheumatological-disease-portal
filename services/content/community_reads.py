"""Community read model. Private reads require a BFF certificate and live IAM check."""
from functools import partial

import grpc
from google.protobuf.struct_pb2 import Struct
from .community import visible
from .queries import QueryError, invalid, missing
from .workflow import uuid7_string


def message(row, *, viewer):
    mid, parent, title, body, alias, created, author = row
    result = dict(topic_id=str(parent or mid), body=body, author_alias='Участник ' + str(alias), created_at=created.isoformat())
    result['is_own'] = viewer == str(author)
    if parent:
        result['post_id'] = str(mid)
    else:
        result['title'] = title
    return result


def moderation(row):
    cid, mid, parent, title, body, reason, author = row
    return dict(case_id=str(cid), target=dict(id=str(mid), kind='post' if parent else 'topic'),
                version=1, body=body, author_id=str(author), kind='complaint' if reason else 'submission',
                **({'title': title} if title else {}), **({'reason': reason} if reason else {}))


def read(service, request, context):
    if context.auth_context().get('x509_common_name') != [b'bff']:
        raise QueryError(grpc.StatusCode.PERMISSION_DENIED, 'SERVICE_NOT_AUTHORIZED')
    action, ident = request.action, request.id
    if action not in ('listTopics', 'getTopic', 'listPosts', 'listModerationCases', 'getOperation'):
        invalid()
    if action in ('getTopic', 'listPosts', 'getOperation') and not uuid7_string(ident):
        missing()
    if action.startswith('list') and (not 1 <= request.limit <= 100 or request.offset < 0):
        invalid()
    actor = None
    if request.HasField('context') or action in ('getOperation', 'listModerationCases'):
        token = service.authenticate(request, context)
        actor = request.context.actor.subject_id
        if action == 'listModerationCases':
            service.authorize(request, context, token, action, 'community', actor)
    with service.queries.store.transaction() as tx:
        cur = tx.cursor
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        if action == 'getOperation':
            cur.execute('SELECT outcome FROM community_operations WHERE id=%s AND subject_id=%s', (ident, actor))
            row = cur.fetchone()
            service.authorize(request, context, token, action, 'community_operation', ident, actor if row else '')
            if not row:
                missing()
            result = row[0]
        else:
            params = ()
            columns = 'm.id,m.parent,m.title,m.body,a.alias,m.created_at,m.author'
            source = ''' FROM community_messages m JOIN community_authors a ON a.subject_id=m.author
                WHERE m.published_at IS NOT NULL AND NOT m.hidden'''
            convert = partial(message, viewer=actor)
            if action == 'listModerationCases':
                columns = 'c.id,m.id,m.parent,m.title,m.body,c.reason,m.author'
                source = ' FROM community_cases c JOIN community_messages m ON m.id=c.message_id WHERE c.decision IS NULL'
                order, convert = 'c.id', moderation
            elif action == 'listPosts':
                if not visible(cur, ident, 'topic'):
                    missing()
                source += ' AND m.parent=%s'
                params, order = (ident,), 'm.published_at,m.id'
            else:
                source += ' AND m.parent IS NULL'
                order = 'm.published_at DESC,m.id'
            if action == 'getTopic':
                cur.execute('SELECT ' + columns + source + ' AND m.id=%s', (ident,))
                row = cur.fetchone()
                if not row:
                    missing()
                result = convert(row)
            else:
                cur.execute('SELECT count(*)' + source, params)
                total = cur.fetchone()[0]
                cur.execute('SELECT ' + columns + source + ' ORDER BY ' + order + ' LIMIT %s OFFSET %s',
                            (*params, request.limit, request.offset))
                result = dict(items=[convert(row) for row in cur.fetchall()], total=total,
                              limit=request.limit, offset=request.offset)
    response = Struct()
    response.update(result)
    return response
