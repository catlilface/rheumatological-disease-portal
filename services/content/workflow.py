"""Apply a Content command and persist its revision, outcome and event together."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid7

from contracts.commands.v1.content_pb2 import ContentCommand
from contracts.common.v1 import content_pb2 as content, metadata_pb2 as meta
from contracts.events.v1.content_pb2 import ContentEvent
from contracts.grpc.v1.iam_pb2 import CheckContentCommandAccessRequest

from .domain import KINDS, REVIEWER_LABEL, OperationReservation, Receipt, Rejected, Revision, StoredOperation
from .storage import ContentStore

ACTIONS = {'create': 'createArticle', 'update': 'updateArticle', 'submit_for_review': 'submitArticleForReview',
           'approve': 'approveArticle', 'publish': 'publishArticle', 'unpublish': 'unpublishArticle',
           'delete': 'deleteArticle', 'reject': 'rejectArticle'}
TRANSITIONS = {'submit_for_review': ('draft', 'under_review'), 'approve': ('under_review', 'approved'),
               'publish': ('approved', 'published'), 'unpublish': ('published', 'draft')}
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
MAX_VERSION = (1 << 63) - 1
# Match the BFF limit: reserve 4 KiB of the Kafka batch for event metadata,
# the complete published Article wrapper, delivery header and record framing.
MAX_ARTICLE_BODY_BYTES = 1_000_012 - 4 * 1024


class InvalidCommand(ValueError):
    """No reliable identity is available for a persisted command outcome."""


def uuid7_string(value: str) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
        return parsed.version == 7 and str(parsed) == value
    except (ValueError, AttributeError):
        return False


def normalize_body(value, previous: Revision | None = None):
    body = content.ArticleBody()
    body.CopyFrom(value)
    old = previous.content if previous else None
    body.kind = body.kind or (old.kind if old else content.MATERIAL_KIND_ARTICLE)
    body.editorial_code = body.editorial_code or (old.editorial_code if old else body.slug)
    body.section = body.section or (old.section if old else ('diseases' if body.kind == content.MATERIAL_KIND_ARTICLE else ''))
    body.template_version = body.template_version or (old.template_version if old else 'content-v1')
    if old and (body.kind != old.kind or body.editorial_code != old.editorial_code):
        raise Rejected('MATERIAL_IDENTITY_IMMUTABLE')
    texts = (body.slug, body.editorial_code, body.source_version, body.title, body.summary,
             body.body_markdown, body.template_version)
    if (body.kind not in KINDS or not all(x.strip() and '\x00' not in x for x in texts)
            or not SLUG.fullmatch(body.slug) or len(body.slug) > 120 or len(body.editorial_code) > 128
            or '\x00' in body.disease_tag
            or (body.kind == content.MATERIAL_KIND_ARTICLE and body.section not in {'diseases', 'medications', 'special_situations'})
            or (body.kind == content.MATERIAL_KIND_DOCTOR_ROUTE and (body.section or body.disease_tag))):
        raise Rejected('INVALID_MATERIAL')
    for source in body.sources:
        try:
            url = urlsplit(source.url)
            # hostname alone does not validate numeric syntax or port range.
            _ = url.port
            valid = (url.scheme in ('http', 'https') and url.hostname and not url.username and not url.password
                     and not any(ch.isspace() for ch in source.url))
        except ValueError:
            valid = False
        if not valid or not source.title.strip() or '\x00' in source.title + source.url:
            raise Rejected('INVALID_SOURCE')
    return body


def event_for(revision, info, now):
    event = ContentEvent()
    event.metadata.event_id, event.metadata.schema_version, event.metadata.source = str(uuid7()), 1, 'content'
    event.metadata.entity_type, event.metadata.entity_id = revision.entity_type, revision.material_id
    event.metadata.entity_version = revision.version
    event.metadata.operation_id, event.metadata.causation_id = info.operation_id, info.command_id
    event.metadata.correlation_id = info.correlation_id or info.operation_id
    event.metadata.occurred_at.FromDatetime(now)
    if revision.deleted:
        if revision.kind == 'doctor_route':
            event.doctor_route_deleted.route_id = revision.material_id
        else:
            event.article_deleted.article_id = revision.material_id
    elif revision.kind == 'doctor_route':
        event.doctor_route_changed.revision.CopyFrom(revision.to_article())
    else:
        event.article_changed.article.CopyFrom(revision.to_article())
    return event.SerializeToString(deterministic=True)


class ContentWorkflow:
    def __init__(self, storage: ContentStore, authorize, *, clock=lambda: datetime.now(UTC)):
        self.storage, self.authorize, self.clock = storage, authorize, clock

    def execute(self, command: ContentCommand) -> meta.Operation:
        with self.storage.transaction() as tx:
            return self.execute_in_transaction(tx, command)

    def execute_in_transaction(self, tx, command: ContentCommand, *, rejection_code=None,
                               failed=False, entity_type=None) -> meta.Operation:
        """Also used by the consumer to commit a terminal outcome and DLQ together."""
        info = command.metadata
        ids = (info.command_id, info.operation_id, info.actor.subject_id, info.actor.session_id,
               info.correlation_id or info.operation_id)
        if not all(map(uuid7_string, ids)):
            raise InvalidCommand('Command identifiers must be canonical UUIDv7')
        fingerprint = sha256(command.SerializeToString(deterministic=True)).digest()
        now = self.clock()
        operation = meta.Operation(operation_id=info.operation_id)
        operation.created_at.FromDatetime(now)
        operation.updated_at.CopyFrom(operation.created_at)
        tx.lock_command(info.command_id, info.operation_id)
        saved = tx.get_operation(info.operation_id)
        if saved:
            if isinstance(saved, OperationReservation):
                return self._reject(operation, 'OPERATION_OUTCOME_UNAVAILABLE')
            if saved.fingerprint == fingerprint and saved.subject_id == info.actor.subject_id:
                return meta.Operation.FromString(saved.response)
            return self._reject(operation, 'COMMAND_ID_CONFLICT' if saved.command_id == info.command_id else 'OPERATION_ID_CONFLICT')
        receipt = tx.get_receipt(info.command_id)
        try:
            if receipt:
                raise Rejected('COMMAND_ID_CONFLICT')
            if rejection_code:
                raise Rejected(rejection_code)
            if not info.HasField('issued_at'):
                raise Rejected('INVALID_COMMAND')
            try:
                info.issued_at.ToDatetime(UTC)
            except (ValueError, OverflowError):
                raise Rejected('INVALID_COMMAND') from None
            if info.schema_version != 1:
                raise Rejected('UNSUPPORTED_SCHEMA')
            action = command.WhichOneof('payload')
            with tx.mutation():
                if action == 'site_change':
                    from .site_settings import publish
                    resource = publish(tx, command, self.authorize)
                elif action in ACTIONS:
                    revision = self._apply(tx, command, action, now, entity_type=entity_type)
                    if not revision.deleted and len(revision.body) > MAX_ARTICLE_BODY_BYTES:
                        raise Rejected('MATERIAL_TOO_LARGE')
                    tx.save_revision(revision)
                    tx.append_event(event_for(revision, info, now))
                    resource = dict(resource_type=revision.entity_type, resource_id=revision.material_id, version=revision.version)
                else:
                    raise Rejected('INVALID_COMMAND')
        except Rejected as error:
            self._reject(operation, error.code)
            if failed:
                operation.state = meta.OPERATION_STATE_FAILED
        else:
            operation.state = meta.OPERATION_STATE_SUCCEEDED
            operation.resources.add(**resource)
        tx.save_operation(StoredOperation(info.operation_id, info.command_id, info.actor.subject_id,
                                         fingerprint, operation.SerializeToString(deterministic=True)))
        tx.save_receipt(Receipt(info.command_id, info.operation_id, fingerprint))
        return operation

    @staticmethod
    def _reject(operation, code):
        operation.state = meta.OPERATION_STATE_REJECTED
        operation.error.code, operation.error.message = code, code.replace('_', ' ').lower()
        return operation

    def _apply(self, tx, command, action, now, *, entity_type=None):
        info, request = command.metadata, getattr(command, action)
        mid = (request.material_id or info.command_id) if action == 'create' else request.expected_article.article_id
        if not uuid7_string(mid):
            raise Rejected('INVALID_MATERIAL_ID')
        tx.lock_material(mid)
        current = tx.get_current(mid)
        kind = current.entity_type if current else ('doctor_route' if action == 'create' and request.content.kind == content.MATERIAL_KIND_DOCTOR_ROUTE else 'knowledge_article')
        if entity_type is not None and entity_type != kind:
            raise Rejected('ENVELOPE_MISMATCH')
        check = CheckContentCommandAccessRequest(action=ACTIONS[action], command_id=info.command_id, operation_id=info.operation_id)
        check.context.actor.CopyFrom(info.actor)
        check.context.request_id = info.command_id
        check.resource.resource_type, check.resource.resource_id = kind, mid
        check.issued_at.CopyFrom(info.issued_at)
        if action != 'create' and request.expected_article.version:
            check.resource.version = request.expected_article.version
        decision = self.authorize(check)
        if not decision.allowed:
            raise Rejected('PUBLICATION_BANNED' if decision.reason_code == 'PUBLICATION_BANNED' else 'ACCESS_DENIED')
        try:
            expires = decision.expires_at.ToDatetime(UTC)
            evaluated = decision.evaluated_at.ToDatetime(UTC)
        except (ValueError, OverflowError):
            raise TimeoutError('Invalid authorization timestamp') from None
        if not datetime.now(UTC) < expires <= evaluated + timedelta(seconds=5):
            raise TimeoutError('Expired authorization')  # Roll back; retry for a fresh IAM decision.
        if action == 'create':
            if current:
                raise Rejected('MATERIAL_IDENTITY_CONFLICT')
            body = normalize_body(request.content)
            return Revision(mid, 1, body.SerializeToString(deterministic=True), info.actor.subject_id, 'draft', now)
        if current is None:
            raise Rejected('MATERIAL_NOT_FOUND')
        if current.deleted:
            raise Rejected('MATERIAL_DELETED')
        if request.expected_article.version != current.version:
            raise Rejected('MATERIAL_VERSION_CONFLICT')
        if current.version >= MAX_VERSION:
            raise Rejected('MATERIAL_VERSION_LIMIT')
        revision = replace(current, version=current.version + 1, updated_at=now)
        if action == 'update':
            body = normalize_body(request.content, current)
            return replace(revision, body=body.SerializeToString(deterministic=True), status='draft',
                           reviewer_id=None, reviewed_at=None, published_at=None, rejection_reason='')
        if action == 'delete':
            return replace(revision, status='archived', published_at=None, rejection_reason='')
        if action == 'reject':
            if current.status != 'under_review':
                raise Rejected('INVALID_TRANSITION')
            reason = request.reason.strip()
            if not reason or len(reason) > 2000 or '\x00' in reason:
                raise Rejected('INVALID_REJECTION_REASON')
            return replace(revision, status='rejected', reviewer_id=info.actor.subject_id,
                           reviewed_at=now, reviewer_name=REVIEWER_LABEL, published_at=None,
                           rejection_reason=reason)
        before, after = TRANSITIONS[action]
        if current.status != before:
            raise Rejected('INVALID_TRANSITION')
        revision = replace(revision, status=after)
        if action == 'approve':
            revision = replace(revision, reviewer_id=info.actor.subject_id, reviewed_at=now, reviewer_name=REVIEWER_LABEL)
        elif action == 'publish':
            if not revision.reviewer_id or not revision.reviewed_at or not revision.content.sources:
                raise Rejected('PUBLICATION_INCOMPLETE')
            revision = replace(revision, published_at=now)
        elif action == 'unpublish':
            revision = replace(revision, reviewer_id=None, reviewed_at=None, published_at=None)
        return revision
