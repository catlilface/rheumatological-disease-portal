"""Content's own PostgreSQL: immutable snapshots and atomic inbox/outbox writes."""
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC
import os
from pathlib import Path
from uuid import UUID

from pg8000.dbapi import Connection, DatabaseError, connect
from contracts.common.v1 import content_pb2 as content, metadata_pb2 as meta
from contracts.events.v1.content_pb2 import ContentEvent

from .domain import KINDS, STATES, OperationReservation, Receipt, Rejected, Revision, StoredOperation


def connect_content() -> Connection:
    return connect(host=os.environ['PGHOST'], port=5432, database='mis_content', user='mis_content_app',
                   password=Path('/run/secrets/db-password').read_text(encoding='utf-8').strip(), timeout=4)


class PostgresContentStore:
    def __init__(self, connect_database: Callable[[], Connection]):
        self._connect = connect_database

    @contextmanager
    def transaction(self):
        with closing(self._connect()) as connection, closing(connection.cursor()) as cursor:
            try:
                yield _PostgresTransaction(cursor)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def outbox_events(self) -> tuple[bytes, ...]:
        with self.transaction() as tx:
            tx.cursor.execute('SELECT payload FROM outbox_events ORDER BY occurred_at,event_id')
            return tuple(bytes(row[0]) for row in tx.cursor.fetchall())


class _PostgresTransaction:
    def __init__(self, cursor):
        self.cursor = cursor

    def _one(self, query, params):
        self.cursor.execute(query, params)
        return self.cursor.fetchone()

    def _lock(self, key):
        self.cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (key,))

    def lock_command(self, command_id: str, operation_id: str) -> None:
        self._lock('content:command:' + command_id)
        self._lock('content:operation:' + operation_id)

    def lock_material(self, material_id: str) -> None:
        self._lock('content:material:' + material_id)

    @contextmanager
    def mutation(self):
        self.cursor.execute('SAVEPOINT content_mutation')
        try:
            yield
        except BaseException:
            self.cursor.execute('ROLLBACK TO SAVEPOINT content_mutation')
            self.cursor.execute('RELEASE SAVEPOINT content_mutation')
            raise
        else:
            self.cursor.execute('RELEASE SAVEPOINT content_mutation')

    def get_receipt(self, command_id: str) -> Receipt | None:
        row = self._one('SELECT operation_id,fingerprint FROM inbox_messages WHERE message_id=%s', (UUID(command_id),))
        return Receipt(command_id, str(row[0]) if row[0] else None,
                       bytes(row[1]) if row[1] is not None else None) if row else None

    def get_operation(self, operation_id: str) -> StoredOperation | OperationReservation | None:
        row = self._one('SELECT command_id,subject_id,fingerprint,response FROM content_operations WHERE operation_id=%s',
                        (UUID(operation_id),))
        if row:
            return StoredOperation(operation_id, str(row[0]), str(row[1]), bytes(row[2]), bytes(row[3]))
        row = self._one('SELECT message_id FROM inbox_messages WHERE operation_id=%s LIMIT 1', (UUID(operation_id),))
        return OperationReservation(str(row[0])) if row else None

    def save_receipt(self, receipt: Receipt) -> None:
        self.cursor.execute('INSERT INTO inbox_messages(message_id,operation_id,fingerprint) VALUES (%s,%s,%s) '
                            'ON CONFLICT(message_id) DO NOTHING',
                            (UUID(receipt.command_id), UUID(receipt.operation_id), receipt.fingerprint))

    def save_operation(self, operation: StoredOperation) -> None:
        message = meta.Operation.FromString(operation.response)
        self.cursor.execute('''INSERT INTO content_operations
            (operation_id,command_id,subject_id,fingerprint,response,created_at,updated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
                            (UUID(operation.operation_id), UUID(operation.command_id), UUID(operation.subject_id),
                             operation.fingerprint, operation.response, message.created_at.ToDatetime(UTC),
                             message.updated_at.ToDatetime(UTC)))

    def get_current(self, material_id: str) -> Revision | None:
        return self._read(material_id, None)

    def get_revision(self, material_id: str, version: int) -> Revision | None:
        return self._read(material_id, version)

    def _read(self, mid, version):
        row = self._one('''SELECT v.version,v.snapshot,v.status,v.updated_at,v.published_at,v.id,
                v.slug,v.title,v.summary,v.body_markdown,v.disease_tag,v.author_id,v.reviewer_id,v.reviewed_at,
                m.kind,m.editorial_code
            FROM materials m JOIN material_versions v ON v.material_id=m.id
            WHERE m.id=%s AND v.version=''' + ('m.current_version' if version is None else '%s'),
                        (UUID(mid),) if version is None else (UUID(mid), version))
        if not row:
            return None
        if row[1] is not None:
            article = content.Article.FromString(bytes(row[1]))
            if (article.reference.article_id != mid or article.reference.version != row[0]
                    or KINDS.get(article.content.kind) != row[14]
                    or (row[2] != 'archived' and article.status != STATES[row[2]])):
                raise RuntimeError('Stored Content snapshot does not match its identity')
            return Revision(mid, row[0], article.content.SerializeToString(deterministic=True), article.author_id,
                            row[2], article.updated_at.ToDatetime(UTC),
                            article.reviewer.subject_id if article.HasField('reviewer') else None,
                            article.reviewed_at.ToDatetime(UTC) if article.HasField('reviewed_at') else None,
                            article.published_at.ToDatetime(UTC) if article.HasField('published_at') else None,
                            article.reviewer.display_name)
        # Preserve pre-003 rows without inventing publication dates or original
        # source/template versions. Complete new snapshots replace no old rows.
        # An absent source_version stays unknown on the wire; the HTTP read
        # contract represents it as null rather than a fabricated version.
        body = content.ArticleBody(slug=row[6], title=row[7], summary=row[8], body_markdown=row[9],
                                   disease_tag=row[10] or '', kind=content.MATERIAL_KIND_DOCTOR_ROUTE
                                   if row[14] == 'doctor_route' else content.MATERIAL_KIND_ARTICLE,
                                   editorial_code=row[15], section='' if row[14] == 'doctor_route' else 'diseases',
                                   template_version='legacy')
        self.cursor.execute('SELECT title,url FROM material_sources WHERE version_id=%s ORDER BY ordinal', (row[5],))
        for title, url in self.cursor.fetchall():
            body.sources.add(title=title, url=url)
        return Revision(mid, row[0], body.SerializeToString(deterministic=True), str(row[11]), row[2], row[3],
                        str(row[12]) if row[12] else None, row[13], row[4])

    def save_revision(self, revision: Revision) -> None:
        body, mid = revision.content, UUID(revision.material_id)
        try:
            previous = self._one('SELECT current_version FROM materials WHERE id=%s', (mid,))
            if previous:
                if previous[0] is None:
                    raise Rejected('MATERIAL_IDENTITY_CONFLICT')
                if revision.version != previous[0] + 1:
                    raise RuntimeError('Revision must advance by one')
                self.cursor.execute('UPDATE materials SET slug=%s,current_version=%s,deleted_at=%s WHERE id=%s',
                                    (body.slug, revision.version, revision.updated_at if revision.deleted else None, mid))
            else:
                if revision.version != 1:
                    raise RuntimeError('First revision must have version one')
                self.cursor.execute('INSERT INTO materials(id,kind,slug,editorial_code,current_version,deleted_at) '
                                    'VALUES (%s,%s,%s,%s,%s,%s)',
                                    (mid, revision.kind, body.slug, body.editorial_code, revision.version,
                                     revision.updated_at if revision.deleted else None))
            row = self._one('SELECT material_id FROM material_slug_history WHERE slug=%s', (body.slug,))
            if row and str(row[0]) != revision.material_id:
                raise Rejected('MATERIAL_IDENTITY_CONFLICT')
            if not row:
                self.cursor.execute('INSERT INTO material_slug_history(slug,material_id) VALUES (%s,%s)', (body.slug, mid))
            snapshot = revision.to_article().SerializeToString(deterministic=True)
            row = self._one('''INSERT INTO material_versions
                (material_id,version,title,summary,body_markdown,disease_tag,author_id,reviewer_id,
                 reviewed_at,status,slug,snapshot,updated_at,published_at,section,reviewer_display_name)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
                            (mid, revision.version, body.title, body.summary, body.body_markdown, body.disease_tag or None,
                             UUID(revision.author_id), UUID(revision.reviewer_id) if revision.reviewer_id else None,
                             revision.reviewed_at, revision.status, body.slug, snapshot, revision.updated_at,
                             revision.published_at, body.section, revision.reviewer_name if revision.reviewer_id else None))
            for ordinal, source in enumerate(body.sources):
                self.cursor.execute('INSERT INTO material_sources(version_id,ordinal,title,url) VALUES (%s,%s,%s,%s)',
                                    (row[0], ordinal, source.title, source.url))
        except DatabaseError as error:
            detail = error.args[0] if error.args else None
            if isinstance(detail, dict) and detail.get('C') == '23505' and detail.get('n') in {
                'materials_pkey', 'materials_slug_key', 'materials_editorial_code_key', 'material_slug_history_pkey',
            }:
                raise Rejected('MATERIAL_IDENTITY_CONFLICT') from None
            raise

    def append_event(self, payload: bytes) -> None:
        event = ContentEvent.FromString(payload)
        m = event.metadata
        self.cursor.execute('''INSERT INTO outbox_events
            (event_id,source,entity_type,entity_id,entity_version,schema_version,operation_id,causation_id,
             correlation_id,occurred_at,payload) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                            (UUID(m.event_id), m.source, m.entity_type, UUID(m.entity_id), m.entity_version, m.schema_version,
                             UUID(m.operation_id), UUID(m.causation_id), UUID(m.correlation_id), m.occurred_at.ToDatetime(UTC), payload))
