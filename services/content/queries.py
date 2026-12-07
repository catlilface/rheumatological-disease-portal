"""Owner-side reads: exact filtered totals and no historical public fallback."""
import base64
import binascii
import json
from hashlib import sha256

import grpc
from contracts.common.v1 import content_pb2 as content
from contracts.grpc.v1 import content_pb2 as api
from .domain import STATES, StoredOperation
from .workflow import MAX_VERSION, uuid7_string


PUBLIC_REVISIONS = '''FROM materials m
    JOIN material_versions v ON v.material_id=m.id AND v.version=m.current_version
    WHERE m.kind=%s AND m.deleted_at IS NULL AND v.status='published'
      AND v.published_at IS NOT NULL AND v.reviewer_id IS NOT NULL
      AND v.reviewed_at IS NOT NULL AND v.snapshot IS NOT NULL'''


class QueryError(ValueError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def invalid():
    raise QueryError(grpc.StatusCode.INVALID_ARGUMENT, 'INVALID_ARGUMENT')


def missing():
    raise QueryError(grpc.StatusCode.NOT_FOUND, 'NOT_FOUND')


class ContentQueries:
    def __init__(self, store, cache=None):
        self.store, self.cache = store, cache

    @staticmethod
    def _load_snapshot(cursor, revision_id):
        cursor.execute('SELECT snapshot FROM material_versions WHERE id=%s', (revision_id,))
        return bytes(cursor.fetchone()[0])

    def _published(self, kind, *, selector=None, by_id=False):
        if selector is None:
            # Keep the canonical route when it is published. Otherwise select
            # the most recently published current route, with a stable tie break.
            selection = ''' AND EXISTS (SELECT 1 FROM material_sources s WHERE s.version_id=v.id)
                ORDER BY (m.slug=%s) DESC,v.published_at DESC,m.id ASC LIMIT 1'''
            params = (kind, 'doctor-route')
        else:
            selection = ' AND m.id=%s' if by_id else ' AND m.slug=%s'
            params = (kind, selector)
        with self.store.transaction() as tx:
            tx.cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            tx.cursor.execute('SELECT m.id,m.current_version,v.id,v.public_snapshot_sha256 ' + PUBLIC_REVISIONS + selection, params)
            row = tx.cursor.fetchone()
            if row is None:
                missing()
            mid, version, revision_id, digest = row
            key = f'content:public:v1:{mid}:{version}'
            snapshot = self.cache.get(key) if self.cache else None
            miss = snapshot is None or sha256(snapshot).digest() != digest
            if miss:
                snapshot = self._load_snapshot(tx.cursor, revision_id)
                if sha256(snapshot).digest() != digest:
                    raise QueryError(grpc.StatusCode.UNAVAILABLE, 'CONTENT_SNAPSHOT_UNAVAILABLE')
        article = content.Article.FromString(snapshot)
        expected = content.MATERIAL_KIND_ARTICLE if kind == 'article' else content.MATERIAL_KIND_DOCTOR_ROUTE
        if (article.reference.article_id != str(mid) or article.reference.version != version
                or article.status != content.REVIEW_STATUS_PUBLISHED or article.content.kind != expected):
            raise QueryError(grpc.StatusCode.UNAVAILABLE, 'CONTENT_SNAPSHOT_UNAVAILABLE')
        if not (article.content.sources and article.reviewer.subject_id and article.reviewer.display_name
                and article.HasField('reviewed_at') and article.HasField('published_at')):
            missing()
        if miss and self.cache:
            self.cache.put(key, snapshot)
        return article

    def author_content(self, author, limit, offset, *, editorial_only=False, status=None):
        from google.protobuf.struct_pb2 import Struct
        if not 1 <= limit <= 100 or not 0 <= offset <= MAX_VERSION:
            invalid()
        if status is not None and (not editorial_only or status not in STATES):
            invalid()
        # Only editorial revisions and community text; no patient or session projections.
        rows = '''SELECT m.id,m.kind,v.title,v.summary AS body,v.status,NULL::uuid AS topic_id,
          v.version,v.updated_at,v.rejection_reason FROM materials m
          JOIN material_versions v ON v.material_id=m.id AND v.version=m.current_version
          JOIN material_versions first ON first.material_id=m.id AND first.version=1
          WHERE first.author_id=%s AND m.deleted_at IS NULL'''
        params = [author]
        if status is not None:
            rows += ' AND v.status=%s'
            params.append(status)
        if not editorial_only:
            rows += ''' UNION ALL SELECT msg.id,CASE WHEN msg.parent IS NULL THEN 'topic' ELSE 'comment' END,
          coalesce(msg.title,parent.title),msg.body,CASE WHEN msg.hidden OR parent.hidden THEN 'hidden'
          WHEN msg.published_at IS NOT NULL THEN 'published' WHEN c.decision='reject' THEN 'rejected' ELSE 'pending' END,
          coalesce(msg.parent,msg.id),NULL::bigint,NULL::timestamptz,NULL::text
          FROM community_messages msg LEFT JOIN community_messages parent ON parent.id=msg.parent
          LEFT JOIN community_cases c ON c.message_id=msg.id AND c.reason IS NULL WHERE msg.author=%s'''
            params.append(author)
        with self.store.transaction() as tx:
            tx.cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            tx.cursor.execute('SELECT count(*) FROM (' + rows + ') entries', tuple(params))
            total = tx.cursor.fetchone()[0]
            order = 'updated_at DESC,id DESC' if editorial_only else 'id DESC'
            tx.cursor.execute(rows + ' ORDER BY ' + order + ' LIMIT %s OFFSET %s', (*params,limit,offset))
            items = [dict(id=str(mid),kind=kind,title=title,body=body,status=status,
                          **({'topic_id': str(topic)} if topic else {}),
                          **(dict(version=version, updated_at=updated.isoformat(), rejection_reason=reason)
                             if editorial_only else {}))
                     for mid,kind,title,body,status,topic,version,updated,reason in tx.cursor.fetchall()]
        result = Struct()
        result.update(dict(items=items,total=total,limit=limit,offset=offset))
        return result

    def review_queue(self, limit, offset):
        if not 1 <= limit <= 100 or not 0 <= offset <= MAX_VERSION:
            invalid()
        current = '''FROM materials m JOIN material_versions v ON v.material_id=m.id AND v.version=m.current_version
                     WHERE m.deleted_at IS NULL AND v.status IN ('under_review', 'approved')'''
        with self.store.transaction() as tx:
            tx.cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            tx.cursor.execute('SELECT count(*) ' + current)
            result = api.ReviewQueuePage(total=tx.cursor.fetchone()[0])
            tx.cursor.execute('SELECT m.id,v.title,v.status ' + current + ' ORDER BY v.id,m.id LIMIT %s OFFSET %s', (limit, offset))
            for mid, title, status in tx.cursor.fetchall():
                result.items.add(material_id=str(mid), title=title, status=status)
            return result

    def list(self, request):
        size = request.page.page_size or 20
        tag = request.disease_tag if request.HasField('disease_tag') else None
        section = request.section if request.HasField('section') else None
        if (size < 1 or size > 100 or request.page.offset > MAX_VERSION
                or (tag is not None and ('\x00' in tag or len(tag) > 128))
                or (section is not None and section not in ('diseases', 'medications', 'special_situations'))):
            invalid()
        offset = request.page.offset
        if request.page.page_token:
            if request.page.HasField('offset') or len(request.page.page_token) > 2048:
                invalid()
            try:
                token = request.page.page_token
                state = json.loads(base64.b64decode(token + '=' * (-len(token) % 4), altchars=b'-_', validate=True))
                if (not isinstance(state, dict) or set(state) != {'v', 'offset', 'size', 'tag', 'section'}
                        or type(state['offset']) is not int or not 0 <= state['offset'] <= MAX_VERSION
                        or type(state['v']) is not int or state['v'] != 1
                        or type(state['size']) is not int or state['size'] != size
                        or state['tag'] != tag or state['section'] != section):
                    invalid()
                offset = state['offset']
            except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
                invalid()
        where = PUBLIC_REVISIONS + '''
            AND v.reviewer_display_name <> ''
            AND EXISTS (SELECT 1 FROM material_sources s WHERE s.version_id=v.id)'''
        params = ['article']
        if tag is not None:
            where += " AND coalesce(v.disease_tag, '')=%s"
            params.append(tag)
        if section is not None:
            where += ' AND v.section=%s'
            params.append(section)

        with self.store.transaction() as tx:
            tx.cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            tx.cursor.execute('SELECT count(*) ' + where, tuple(params))
            (total,) = tx.cursor.fetchone()
            result = api.ListPublishedArticlesResponse(total=total)
            if offset >= total:
                return result
            tx.cursor.execute('''SELECT v.material_id,v.version,v.slug,v.disease_tag,v.title,v.summary,
                v.reviewer_id,v.reviewer_display_name,v.published_at,v.section ''' + where +
                              ' ORDER BY v.published_at DESC,v.material_id ASC LIMIT %s OFFSET %s',
                              (*params, size, offset))
            rows = tx.cursor.fetchall()

        for mid, version, slug, disease_tag, title, summary, reviewer_id, reviewer_name, published_at, section_name in rows:
            card = result.articles.add(slug=slug, disease_tag=disease_tag or '', title=title, summary=summary,
                                       section=section_name)
            card.reference.article_id, card.reference.version = str(mid), version
            card.reviewer.subject_id, card.reviewer.display_name = str(reviewer_id), reviewer_name
            card.published_at.FromDatetime(published_at)
        if offset + size < total:
            state = dict(v=1, offset=offset + size, size=size, tag=tag, section=section)
            result.next_page_token = base64.urlsafe_b64encode(json.dumps(state, separators=(',', ':')).encode()).decode().rstrip('=')
        return result

    def article(self, slug):
        if not slug or len(slug) > 120 or '\x00' in slug:
            missing()
        return self._published('article', selector=slug)

    def doctor_route(self, route_id):
        if route_id and (len(route_id) > 120 or '\x00' in route_id):
            missing()
        article = self._published('doctor_route', selector=route_id or None, by_id=uuid7_string(route_id))
        return content.DoctorRoute(route_id=article.reference.article_id, version=article.reference.version,
                                   title=article.content.title, body_markdown=article.content.body_markdown,
                                   sources=article.content.sources, reviewer=article.reviewer,
                                   published_at=article.published_at)

    def current(self, material_id, version=None):
        if not uuid7_string(material_id) or (version is not None and not 1 <= version <= MAX_VERSION):
            invalid()
        with self.store.transaction() as tx:
            revision = tx.get_current(material_id) if version is None else tx.get_revision(material_id, version)
        if revision is None or revision.deleted: missing()
        return revision

    def operation(self, operation_id):
        if not uuid7_string(operation_id): invalid()
        with self.store.transaction() as tx:
            operation = tx.get_operation(operation_id)
        if not isinstance(operation, StoredOperation): missing()
        return operation
