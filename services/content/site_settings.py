"""Public portal settings only. No path supplied by a user is opened."""
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import grpc
from contracts.grpc.v1 import content_pb2 as api, iam_pb2 as iam
from .domain import Rejected
from .queries import invalid, missing, QueryError
from .workflow import uuid7_string

TEXT = {'title', 'fullName', 'shortName', 'taxId', 'registrationId', 'address',
        'postalAddress', 'domain', 'email', 'privacyEmail', 'phone'}
# The medical consent accepted during registration is versioned by IAM, not this catalog.
PDF = {'personal-info', 'user-agreement', 'medical-advices', 'ai', 'account-deletion', 'cookies'}
FILES = PDF | {'logo'}
MAX_FILE = 700 * 1024
ROOT = Path('/var/lib/portal-site')


def valid_file(field, data):
    if not 0 < len(data) <= MAX_FILE:
        return False
    if field == 'logo':
        return data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR' and data[-8:-4] == b'IEND'
    return field in PDF and data.startswith(b'%PDF-') and data.rstrip().endswith(b'%%EOF')


def stage(field, data):
    if not valid_file(field, data):
        invalid()
    digest = sha256(data).hexdigest()
    # Publish a complete, immutable blob or reuse an identical upload. Staging
    # alone creates no public URL; reads require a published DB revision.
    with NamedTemporaryFile(dir=ROOT) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, ROOT / digest)
        except FileExistsError:
            pass
        fd = os.open(ROOT, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return api.SiteDigest(sha256=digest)


def blob(field, digest):
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise Rejected('INVALID_SITE_ASSET')
    with (ROOT / digest).open('rb') as src:
        data = src.read(MAX_FILE + 1)
    if not valid_file(field, data) or sha256(data).hexdigest() != digest:
        raise Rejected('INVALID_SITE_ASSET')
    return data


def publish(tx, command, authorize):
    info, change = command.metadata, command.site_change
    tx.cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('site:' + change.field,))
    req = iam.CheckContentCommandAccessRequest(action='publishSiteSetting', command_id=info.command_id,
        operation_id=info.operation_id, issued_at=info.issued_at)
    req.context.actor.CopyFrom(info.actor)
    req.context.request_id = info.command_id
    req.resource.resource_type, req.resource.resource_id = 'site_settings', info.command_id
    decision = authorize(req)
    if not decision.allowed:
        raise Rejected('ACCESS_DENIED')
    expires = decision.expires_at.ToDatetime(UTC)
    if not datetime.now(UTC) < expires <= decision.evaluated_at.ToDatetime(UTC) + timedelta(seconds=5):
        raise TimeoutError('Expired authorization')
    field, value = change.field, change.value.strip()
    if field in FILES:
        try:
            blob(field, value)
        except FileNotFoundError:
            raise Rejected('INVALID_SITE_ASSET') from None
    elif field not in TEXT or not 1 <= len(value) <= (100 if field == 'title' else 500) or any(ord(c) < 32 for c in value):
        raise Rejected('INVALID_SITE_SETTING')
    tx.cursor.execute('SELECT coalesce(max(version),0) FROM site_setting_versions WHERE field=%s', (field,))
    version = tx.cursor.fetchone()[0]
    if version != change.expected_version:
        raise Rejected('SITE_VERSION_CONFLICT')
    tx.cursor.execute('INSERT INTO site_setting_versions(id,field,version,value,author) VALUES (%s,%s,%s,%s,%s)',
                      (info.command_id, field, version + 1, value, info.actor.subject_id))
    return dict(resource_type='site_setting', resource_id=info.command_id, version=version + 1)


def current(store):
    with store.transaction() as tx:
        tx.cursor.execute('SELECT DISTINCT ON(field) field,id,version,value FROM site_setting_versions ORDER BY field,version DESC')
        entries = {field: dict(id=str(mid), version=version, value='' if field in FILES else value)
                   for field, mid, version, value in tx.cursor.fetchall()}
    return api.SiteCatalog(settings=entries)


def file_revision(store, mid):
    if not uuid7_string(mid):
        invalid()
    with store.transaction() as tx:
        tx.cursor.execute('SELECT field,value FROM site_setting_versions WHERE id=%s', (mid,))
        row = tx.cursor.fetchone()
    if not row or row[0] not in FILES:
        missing()
    try:
        return api.SiteFile(field=row[0], data=blob(*row))
    except Rejected:
        raise QueryError(grpc.StatusCode.UNAVAILABLE, 'SITE_ASSET_UNAVAILABLE') from None
