"""Publication rules exercised against both memory and PostgreSQL stores."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import unittest
from uuid import uuid7

from contracts.commands.v1.content_pb2 import ContentCommand
from contracts.common.v1 import content_pb2 as content, metadata_pb2 as meta
from contracts.events.v1.content_pb2 import ContentEvent
from contracts.grpc.v1 import iam_pb2 as iam

from services.content.storage import InMemoryContentStore
from services.content.workflow import ContentWorkflow, InvalidCommand, event_for

EDITOR, ADMIN = str(uuid7()), str(uuid7())
EDITOR_SESSION, ADMIN_SESSION = str(uuid7()), str(uuid7())


def authorize(request):
    # A synchronous test IAM boundary. Real service checks/mTLS were covered in step 1.
    allowed = ((request.context.actor.subject_id == EDITOR and request.context.actor.session_id == EDITOR_SESSION
                and request.action in {'createArticle', 'updateArticle', 'submitArticleForReview'})
               or (request.context.actor.subject_id == ADMIN and request.context.actor.session_id == ADMIN_SESSION
                   and request.action in {'approveArticle', 'publishArticle', 'unpublishArticle', 'deleteArticle', 'rejectArticle'}))
    now = datetime.now(UTC)
    decision = iam.AccessDecision(allowed=allowed)
    decision.evaluated_at.FromDatetime(now)
    decision.expires_at.FromDatetime(now + timedelta(seconds=5))
    return decision


def command(action='create', material_id='', version=0, *, actor=EDITOR):
    cmd = ContentCommand()
    cmd.metadata.command_id, cmd.metadata.operation_id = str(uuid7()), str(uuid7())
    cmd.metadata.schema_version = 1
    cmd.metadata.actor.subject_id = actor
    cmd.metadata.actor.session_id = ADMIN_SESSION if actor == ADMIN else EDITOR_SESSION
    cmd.metadata.issued_at.FromDatetime(datetime.now(UTC))
    payload = getattr(cmd, action)
    payload.SetInParent()
    if action != 'create':
        payload.expected_article.article_id, payload.expected_article.version = material_id, version
    if action in ('create', 'update'):
        body = payload.content
        body.slug, body.editorial_code = 'article-' + uuid7().hex, 'CODE_' + uuid7().hex
        body.kind, body.section = content.MATERIAL_KIND_ARTICLE, 'diseases'
        body.title, body.summary, body.body_markdown = 'Материал', 'Кратко', 'Точный текст материала.'
        body.source_version, body.template_version = '1.0', 'mis25-v1'
        body.sources.add(title='Источник', url='https://example.org/source')
    return cmd


def size_body(body, size):
    body.body_markdown = 'x' * size
    available = size - (body.ByteSize() - size)
    # Non-ASCII text verifies a byte limit rather than a character limit.
    body.body_markdown = 'я' * (available // 2) + 'x' * (available % 2)


class WorkflowRules:
    """Shared behavior contract. Subclasses provide a transactional store."""
    def setUp(self):
        self.store = self.make_store()
        self.workflow = ContentWorkflow(self.store, authorize)

    def current(self, material_id):
        with self.store.transaction() as tx:
            return tx.get_current(material_id)

    def test_expired_editorial_allow_rolls_back_and_rechecks_after_ban(self):
        cmd = command()
        expired = iam.AccessDecision(allowed=True)
        now = datetime.now(UTC)
        expired.evaluated_at.FromDatetime(now - timedelta(seconds=6))
        expired.expires_at.FromDatetime(now - timedelta(seconds=1))
        workflow = ContentWorkflow(self.store, lambda req: expired)
        with self.assertRaises(TimeoutError):
            workflow.execute(cmd)
        self.assertIsNone(self.current(cmd.metadata.command_id))
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(cmd.metadata.operation_id))
        workflow.authorize = lambda req: iam.AccessDecision(allowed=False, reason_code='PUBLICATION_BANNED')
        result = workflow.execute(cmd)
        self.assertEqual(result.error.code, 'PUBLICATION_BANNED')
        self.assertIsNone(self.current(cmd.metadata.command_id))

    def revision(self, material_id, version):
        with self.store.transaction() as tx:
            return tx.get_revision(material_id, version)

    def execute(self, cmd, *, code=None):
        result = self.workflow.execute(cmd)
        self.assertEqual(result.state, meta.OPERATION_STATE_REJECTED if code else meta.OPERATION_STATE_SUCCEEDED)
        if code:
            self.assertEqual(result.error.code, code)
        return result

    def create(self, *, kind=content.MATERIAL_KIND_ARTICLE, sources=True):
        cmd = command()
        cmd.create.content.kind = kind
        if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
            cmd.create.content.section = ''
        if not sources:
            cmd.create.content.ClearField('sources')
        result = self.execute(cmd)
        return result.resources[0].resource_id, cmd

    def publish(self, material_id, version=1):
        for action, actor in (('submit_for_review', EDITOR), ('approve', ADMIN), ('publish', ADMIN)):
            result = self.execute(command(action, material_id, version, actor=actor))
            version = result.resources[0].version
        return version

    def test_rejection_preserves_the_original_author_and_immutable_review_history(self):
        mid, _ = self.create()
        self.execute(command('submit_for_review', mid, 1))
        reject = command('reject', mid, 2, actor=ADMIN)
        reject.reject.reason = '  Уточните источники.  '
        operation = self.execute(reject)
        current = self.current(mid)
        self.assertEqual((current.version, current.status, current.author_id), (3, 'rejected', EDITOR))
        self.assertEqual(current.rejection_reason, 'Уточните источники.')
        self.assertEqual(current.reviewer_id, ADMIN)
        self.assertIsNotNone(current.reviewed_at)
        self.assertFalse(current.is_public)
        self.assertEqual(self.revision(mid, 2).status, 'under_review')
        self.assertEqual(self.revision(mid, 2).rejection_reason, '')
        snapshot = current.to_article()
        self.assertEqual(snapshot.status, content.REVIEW_STATUS_REJECTED)
        self.assertEqual(snapshot.rejection_reason, 'Уточните источники.')
        self.assertEqual(self.execute(reject).SerializeToString(), operation.SerializeToString())
        self.assertEqual(self.current(mid).version, 3)
        event = ContentEvent.FromString(self.store.outbox_events()[-1])
        self.assertEqual(event.article_changed.article.rejection_reason, 'Уточните источники.')

    def test_rejection_requires_editing_before_resubmission_and_keeps_old_reason(self):
        mid, original = self.create()
        self.execute(command('submit_for_review', mid, 1))
        reject = command('reject', mid, 2, actor=ADMIN)
        reject.reject.reason = 'Нужна доработка.'
        self.execute(reject)
        self.execute(command('submit_for_review', mid, 3), code='INVALID_TRANSITION')
        self.execute(command('publish', mid, 3, actor=ADMIN), code='INVALID_TRANSITION')
        update = command('update', mid, 3)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.body_markdown = 'Исправленный текст.'
        self.execute(update)
        self.assertEqual((self.current(mid).status, self.current(mid).rejection_reason), ('draft', ''))
        self.assertIsNone(self.current(mid).reviewer_id)
        self.execute(command('submit_for_review', mid, 4))
        self.assertEqual(self.current(mid).status, 'under_review')
        self.assertEqual(self.revision(mid, 3).rejection_reason, 'Нужна доработка.')

    def test_rejection_requires_admin_current_version_and_review_state(self):
        mid, _ = self.create()
        reject = command('reject', mid, 1, actor=ADMIN)
        reject.reject.reason = 'Причина.'
        self.execute(reject, code='INVALID_TRANSITION')
        self.execute(command('submit_for_review', mid, 1))
        unauthorized = command('reject', mid, 2)
        unauthorized.reject.reason = 'Причина.'
        self.execute(unauthorized, code='ACCESS_DENIED')
        stale = command('reject', mid, 1, actor=ADMIN)
        stale.reject.reason = 'Причина.'
        self.execute(stale, code='MATERIAL_VERSION_CONFLICT')
        self.assertEqual(self.current(mid).version, 2)

    def test_rejection_requires_a_nonempty_bounded_reason(self):
        mid, _ = self.create()
        self.execute(command('submit_for_review', mid, 1))
        for reason in ('', ' \n ', 'Недопустимый\x00текст', 'я' * 2001):
            with self.subTest(reason_length=len(reason)):
                reject = command('reject', mid, 2, actor=ADMIN)
                reject.reject.reason = reason
                self.execute(reject, code='INVALID_REJECTION_REASON')
                self.assertEqual(self.current(mid).version, 2)

    def test_publication_creates_immutable_revisions_with_real_reviewer(self):
        mid, original = self.create()
        self.assertEqual(mid, original.metadata.command_id)
        version = self.publish(mid)
        self.assertEqual(version, 4)
        revision = self.current(mid)
        public = revision.to_article()
        self.assertTrue(revision.is_public)
        self.assertEqual(public.reviewer.subject_id, ADMIN)
        self.assertEqual(public.reviewer.display_name, 'Редакция портала')
        self.assertTrue(public.HasField('reviewed_at') and public.HasField('published_at'))
        self.assertEqual(public.content, original.create.content)
        self.assertEqual(self.revision(mid, 1).to_article().status, content.REVIEW_STATUS_DRAFT)
        self.assertEqual(self.revision(mid, 3).to_article().status, content.REVIEW_STATUS_APPROVED)

    def test_editing_published_content_immediately_hides_it_and_clears_approval(self):
        mid, original = self.create()
        self.publish(mid)
        update = command('update', mid, 4)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.body_markdown = 'Новая редакция.'
        self.execute(update)
        latest = self.current(mid)
        self.assertEqual(latest.version, 5)
        self.assertFalse(latest.is_public)
        self.assertEqual(latest.status, 'draft')
        self.assertFalse(latest.to_article().HasField('reviewer'))
        self.assertFalse(latest.to_article().HasField('published_at'))
        self.assertTrue(self.revision(mid, 4).is_public)
        self.assertEqual(self.revision(mid, 4).to_article().content.body_markdown, 'Точный текст материала.')
        self.execute(command('publish', mid, 5, actor=ADMIN), code='INVALID_TRANSITION')

    def test_unpublish_and_delete_create_versioned_invalidation_events(self):
        mid, _ = self.create()
        self.publish(mid)
        self.execute(command('unpublish', mid, 4, actor=ADMIN))
        self.assertFalse(self.current(mid).is_public)
        self.execute(command('delete', mid, 5, actor=ADMIN))
        self.assertTrue(self.current(mid).deleted)
        self.assertEqual(self.current(mid).version, 6)
        events = [ContentEvent.FromString(data) for data in self.store.outbox_events()]
        changed = next(e for e in events if e.metadata.entity_id == mid and e.metadata.entity_version == 5)
        deleted = next(e for e in events if e.metadata.entity_id == mid and e.metadata.entity_version == 6)
        self.assertEqual(changed.article_changed.article.status, content.REVIEW_STATUS_DRAFT)
        self.assertEqual(deleted.WhichOneof('payload'), 'article_deleted')
        self.assertEqual(deleted.article_deleted.article_id, mid)
        self.execute(command('submit_for_review', mid, 6), code='MATERIAL_DELETED')

    def test_route_has_same_workflow_but_distinct_events(self):
        mid, _ = self.create(kind=content.MATERIAL_KIND_DOCTOR_ROUTE)
        self.publish(mid)
        self.execute(command('delete', mid, 4, actor=ADMIN))
        events = [ContentEvent.FromString(data) for data in self.store.outbox_events()]
        events = [e for e in events if e.metadata.entity_id == mid]
        self.assertTrue(all(e.metadata.entity_type == 'doctor_route' for e in events))
        self.assertEqual(events[-1].WhichOneof('payload'), 'doctor_route_deleted')
        self.assertEqual(events[-2].doctor_route_changed.revision.status, content.REVIEW_STATUS_PUBLISHED)

    def test_permissions_and_expected_versions_are_enforced_without_events(self):
        mid, _ = self.create()
        count = len(self.store.outbox_events())
        self.execute(command('publish', mid, 1), code='ACCESS_DENIED')
        self.execute(command('submit_for_review', mid, 99), code='MATERIAL_VERSION_CONFLICT')
        self.execute(command('approve', mid, 1, actor=ADMIN), code='INVALID_TRANSITION')
        self.assertEqual(len(self.store.outbox_events()), count)
        self.assertEqual(self.current(mid).version, 1)

    def test_sources_are_required_for_publication(self):
        mid, _ = self.create(sources=False)
        self.execute(command('submit_for_review', mid, 1))
        self.execute(command('approve', mid, 2, actor=ADMIN))
        self.execute(command('publish', mid, 3, actor=ADMIN), code='PUBLICATION_INCOMPLETE')
        self.assertFalse(self.current(mid).is_public)

    def test_redelivery_is_exact_and_conflicting_ids_preserve_original_outcomes(self):
        cmd = command()
        first = self.execute(cmd)
        count = len(self.store.outbox_events())
        self.assertEqual(self.execute(cmd), first)
        cmd.create.content.title = 'Конфликт'
        self.execute(cmd, code='COMMAND_ID_CONFLICT')
        cmd.metadata.operation_id = str(uuid7())
        rejected = self.execute(cmd, code='COMMAND_ID_CONFLICT')
        self.assertEqual(self.workflow.execute(cmd), rejected)
        cmd.metadata.command_id = str(uuid7())
        self.execute(cmd, code='OPERATION_ID_CONFLICT')
        self.assertEqual(len(self.store.outbox_events()), count)
        with self.store.transaction() as tx:
            self.assertEqual(meta.Operation.FromString(tx.get_operation(first.operation_id).response), first)

    def test_concurrent_edits_with_same_expected_version_have_one_winner(self):
        mid, original = self.create()
        commands = [command('update', mid, 1) for _ in range(2)]
        for i, cmd in enumerate(commands):
            cmd.update.content.CopyFrom(original.create.content)
            cmd.update.content.title = f'Редакция {i}'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.workflow.execute, commands))
        self.assertEqual(sorted(r.state for r in results), [meta.OPERATION_STATE_SUCCEEDED, meta.OPERATION_STATE_REJECTED])
        self.assertEqual(self.current(mid).version, 2)
        self.assertEqual(sum(e.metadata.entity_id == mid for e in map(ContentEvent.FromString, self.store.outbox_events())), 2)

    def test_historical_slugs_and_deleted_editorial_codes_cannot_be_reused(self):
        mid, original = self.create()
        update = command('update', mid, 1)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.slug += '-new'
        self.execute(update)
        duplicate = command()
        duplicate.create.content.slug = original.create.content.slug
        self.execute(duplicate, code='MATERIAL_IDENTITY_CONFLICT')
        self.execute(command('delete', mid, 2, actor=ADMIN))
        duplicate = command()
        duplicate.create.content.editorial_code = original.create.content.editorial_code
        self.execute(duplicate, code='MATERIAL_IDENTITY_CONFLICT')

    def test_material_kind_and_editorial_code_are_stable(self):
        mid, original = self.create()
        update = command('update', mid, 1)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.kind = content.MATERIAL_KIND_DOCTOR_ROUTE
        update.update.content.section = ''
        self.execute(update, code='MATERIAL_IDENTITY_IMMUTABLE')
        update.update.content.CopyFrom(original.create.content)
        update.update.content.editorial_code = 'OTHER_CODE'
        self.execute(update, code='COMMAND_ID_CONFLICT')
        update.metadata.command_id, update.metadata.operation_id = str(uuid7()), str(uuid7())
        self.execute(update, code='MATERIAL_IDENTITY_IMMUTABLE')

    def test_source_version_is_required_on_create_and_update(self):
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            for action in ('create', 'update'):
                for invalid in ('', ' \t\r\n', '\u2003', '\x00', '1.0\x00'):
                    with self.subTest(kind=kind, action=action, source_version=invalid):
                        if action == 'update':
                            mid, original = self.create(kind=kind)
                            self.publish(mid)
                            saved = self.current(mid)
                            cmd = command(action, mid, saved.version)
                        else:
                            cmd = command()
                        body = getattr(cmd, action).content
                        if action == 'update':
                            body.CopyFrom(original.create.content)
                        else:
                            body.kind = kind
                            if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
                                body.section = ''
                        body.source_version = invalid
                        count = len(self.store.outbox_events())
                        rejected = self.execute(cmd, code='INVALID_MATERIAL')
                        self.assertEqual(self.workflow.execute(cmd), rejected)
                        self.assertEqual(len(self.store.outbox_events()), count)
                        if action == 'create':
                            self.assertIsNone(self.current(cmd.metadata.command_id))
                        else:
                            self.assertEqual(self.current(mid), saved)
                            self.assertIsNone(self.revision(mid, saved.version + 1))

    def test_source_version_changes_preserve_history_and_event_snapshots(self):
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            with self.subTest(kind=kind):
                cmd = command()
                cmd.create.content.kind = kind
                if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
                    cmd.create.content.section = ''
                cmd.create.content.source_version = 'source-edition-A'
                mid = self.execute(cmd).resources[0].resource_id
                update = command('update', mid, 1)
                update.update.content.CopyFrom(cmd.create.content)
                update.update.content.source_version = 'source-edition-B'
                self.execute(update)
                self.assertEqual(self.current(mid).content.source_version, 'source-edition-B')
                self.assertEqual(self.revision(mid, 1).content.source_version, 'source-edition-A')
                events = [ContentEvent.FromString(raw) for raw in self.store.outbox_events()]
                events = [event for event in events if event.metadata.entity_id == mid]
                self.assertEqual([event.metadata.entity_version for event in events], [1, 2])
                snapshots = [event.article_changed.article if kind == content.MATERIAL_KIND_ARTICLE
                             else event.doctor_route_changed.revision for event in events]
                self.assertEqual([snapshot.content.source_version for snapshot in snapshots],
                                 ['source-edition-A', 'source-edition-B'])

    def test_legacy_create_defaults_and_preallocated_id(self):
        cmd = command()
        cmd.create.content.ClearField('kind')
        cmd.create.content.ClearField('editorial_code')
        cmd.create.content.ClearField('section')
        cmd.create.material_id = str(uuid7())
        result = self.execute(cmd)
        self.assertEqual(result.resources[0].resource_id, cmd.create.material_id)
        body = self.current(cmd.create.material_id).to_article().content
        self.assertEqual(body.kind, content.MATERIAL_KIND_ARTICLE)
        self.assertEqual(body.section, 'diseases')
        self.assertEqual(body.editorial_code, body.slug)

    def test_event_identity_and_snapshot_match_the_saved_revision(self):
        mid, cmd = self.create()
        event = next(e for e in map(ContentEvent.FromString, self.store.outbox_events()) if e.metadata.entity_id == mid)
        self.assertEqual(event.metadata.entity_version, 1)
        self.assertEqual(event.metadata.source, 'content')
        self.assertEqual(event.metadata.operation_id, cmd.metadata.operation_id)
        self.assertEqual(event.metadata.causation_id, cmd.metadata.command_id)
        self.assertEqual(event.metadata.correlation_id, cmd.metadata.operation_id)
        self.assertEqual(event.article_changed.article, self.current(mid).to_article())

    def test_oversized_body_is_rejected_without_revision_or_event(self):
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            for action in ('create', 'update'):
                with self.subTest(kind=kind, action=action):
                    mid, original = self.create(kind=kind)
                    cmd = command(action, mid, 1)
                    body = getattr(cmd, action).content
                    body.CopyFrom(original.create.content)
                    if action == 'create':
                        body.slug += '-oversized'
                        body.editorial_code += '_OVERSIZED'
                    size_body(body, 995_917)
                    count = len(self.store.outbox_events())
                    result = self.execute(cmd, code='MATERIAL_TOO_LARGE')
                    self.assertEqual(self.workflow.execute(cmd), result)
                    self.assertEqual(len(self.store.outbox_events()), count)
                    self.assertEqual(self.current(mid).version, 1)
                    if action == 'create':
                        self.assertIsNone(self.current(cmd.metadata.command_id))

    def test_body_at_limit_fits_events_through_publication(self):
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            with self.subTest(kind=kind):
                cmd = command()
                cmd.create.content.kind = kind
                if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
                    cmd.create.content.section = ''
                size_body(cmd.create.content, 995_916)
                mid = self.execute(cmd).resources[0].resource_id
                update = command('update', mid, 1)
                update.update.content.CopyFrom(cmd.create.content)
                self.execute(update)
                self.publish(mid, 2)
                # The reserve also covers maximum version/timestamp widths.
                last_time = datetime.max.replace(tzinfo=UTC)
                largest = replace(self.current(mid), version=(1 << 63) - 1,
                                  updated_at=last_time, reviewed_at=last_time, published_at=last_time)
                snapshots = (*self.store.outbox_events(), event_for(largest, cmd.metadata, last_time))
                for raw in snapshots:
                    event = ContentEvent.FromString(raw)
                    info = event.metadata
                    header = dict(id=info.event_id, operation_id=info.operation_id, stream=info.entity_type,
                                  entity_id=info.entity_id, version=info.entity_version, kind='event')
                    key = f'{info.entity_type}:{info.entity_id}'.encode()
                    record_size = len(raw) + len(key) + len('mis-delivery') + 128
                    record_size += len(json.dumps(header, separators=(',', ':')).encode())
                    self.assertLessEqual(record_size, 1_000_012)

    def test_body_limit_is_checked_after_normalizing_defaults_and_inherited_fields(self):
        cmd = command()
        cmd.create.content.template_version = ''
        size_body(cmd.create.content, 995_916)
        self.execute(cmd, code='MATERIAL_TOO_LARGE')
        self.assertIsNone(self.current(cmd.metadata.command_id))

        original = command()
        original.create.content.template_version = 'v' * 1_000
        mid = self.execute(original).resources[0].resource_id
        update = command('update', mid, 1)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.template_version = ''
        size_body(update.update.content, 995_916)
        count = len(self.store.outbox_events())
        self.execute(update, code='MATERIAL_TOO_LARGE')
        self.assertEqual(self.current(mid).version, 1)
        self.assertEqual(len(self.store.outbox_events()), count)

    def test_legacy_oversized_body_cannot_emit_snapshot_but_can_be_deleted(self):
        mid, original = self.create()
        size_body(original.create.content, 999_500)
        # Simulate a material saved before the body limit existed.
        with self.store.transaction() as tx:
            tx.save_revision(replace(tx.get_current(mid), version=2,
                                     body=original.create.content.SerializeToString(deterministic=True)))
        count = len(self.store.outbox_events())
        self.execute(command('submit_for_review', mid, 2), code='MATERIAL_TOO_LARGE')
        self.assertEqual(self.current(mid).version, 2)
        self.assertEqual(len(self.store.outbox_events()), count)
        self.execute(command('delete', mid, 2, actor=ADMIN))
        self.assertTrue(self.current(mid).deleted)
        event = ContentEvent.FromString(self.store.outbox_events()[-1])
        self.assertEqual(event.WhichOneof('payload'), 'article_deleted')

    def test_concurrent_redelivery_creates_one_material_operation_and_event(self):
        cmd = command()
        count = len(self.store.outbox_events())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(self.workflow.execute, [cmd, cmd]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0].state, meta.OPERATION_STATE_SUCCEEDED)
        self.assertEqual(len(self.store.outbox_events()), count + 1)

    def test_invalid_source_and_unsupported_schema_have_stable_rejections(self):
        cmd = command()
        cmd.create.content.sources[0].url = 'javascript:alert(1)'
        first = self.execute(cmd, code='INVALID_SOURCE')
        self.assertEqual(self.workflow.execute(cmd), first)
        self.assertIsNone(self.current(cmd.metadata.command_id))
        cmd = command()
        cmd.metadata.schema_version = 2
        self.execute(cmd, code='UNSUPPORTED_SCHEMA')

    def test_invalid_source_ports_are_rejected_on_create_and_update(self):
        invalid_urls = ('https://example.org:bad/reference', 'https://example.org:-1/reference',
                        'https://example.org:65536/reference', 'https://[2001:db8::1]:bad/reference',
                        'https://example.org:１２３/reference')
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            for action in ('create', 'update'):
                for url in invalid_urls:
                    with self.subTest(kind=kind, action=action, url=url):
                        if action == 'update':
                            mid, original = self.create(kind=kind)
                            self.publish(mid)
                            saved = self.current(mid)
                            cmd = command('update', mid, saved.version)
                            cmd.update.content.CopyFrom(original.create.content)
                        else:
                            cmd = command()
                            cmd.create.content.kind = kind
                            if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
                                cmd.create.content.section = ''
                        getattr(cmd, action).content.sources[0].url = url
                        count = len(self.store.outbox_events())
                        result = self.execute(cmd, code='INVALID_SOURCE')
                        self.assertEqual(self.workflow.execute(cmd), result)
                        self.assertEqual(len(self.store.outbox_events()), count)
                        if action == 'create':
                            self.assertIsNone(self.current(cmd.metadata.command_id))
                        else:
                            self.assertEqual(self.current(mid), saved)
                            self.assertIsNone(self.revision(mid, saved.version + 1))

    def test_valid_source_ports_and_links_without_ports_are_preserved(self):
        valid_urls = ('https://example.org/reference', 'https://example.org:443/reference',
                      'http://example.org:80/reference', 'https://example.org:8443/reference',
                      'https://example.org:65535/reference', 'https://example.org:0/reference',
                      'https://[2001:db8::1]:8443/reference')
        for kind in (content.MATERIAL_KIND_ARTICLE, content.MATERIAL_KIND_DOCTOR_ROUTE):
            for url in valid_urls:
                with self.subTest(kind=kind, url=url):
                    cmd = command()
                    cmd.create.content.kind = kind
                    if kind == content.MATERIAL_KIND_DOCTOR_ROUTE:
                        cmd.create.content.section = ''
                    cmd.create.content.sources[0].url = url
                    mid = self.execute(cmd).resources[0].resource_id
                    update = command('update', mid, 1)
                    update.update.content.CopyFrom(cmd.create.content)
                    self.execute(update)
                    self.assertEqual(self.current(mid).content.sources[0].url, url)
                    self.assertEqual(self.revision(mid, 1).content.sources[0].url, url)

    def test_republication_keeps_old_published_revision_and_advances_current(self):
        mid, original = self.create()
        self.publish(mid)
        update = command('update', mid, 4)
        update.update.content.CopyFrom(original.create.content)
        update.update.content.title = 'Новый заголовок'
        self.execute(update)
        self.publish(mid, 5)
        self.assertTrue(self.revision(mid, 4).is_public)
        self.assertEqual(self.current(mid).version, 8)
        self.assertTrue(self.current(mid).is_public)
        self.assertEqual(self.revision(mid, 4).content.title, 'Материал')
        self.assertEqual(self.current(mid).content.title, 'Новый заголовок')

    def test_missing_expected_version_is_a_persisted_business_conflict(self):
        mid, original = self.create()
        def checked(request):
            # The real IAM rejects a present zero-valued resource.version.
            if request.resource.HasField('version'):
                self.assertGreater(request.resource.version, 0)
            return authorize(request)
        self.workflow = ContentWorkflow(self.store, checked)
        cmd = command('update', mid, 0)
        cmd.update.content.CopyFrom(original.create.content)
        result = self.execute(cmd, code='MATERIAL_VERSION_CONFLICT')
        self.assertEqual(self.workflow.execute(cmd), result)


class MemoryWorkflow(WorkflowRules, unittest.TestCase):
    make_store = staticmethod(InMemoryContentStore)

    def test_outbox_failure_rolls_back_material_operation_and_inbox(self):
        @contextmanager
        def failing_transaction():
            with self.store.transaction() as tx:
                def fail(_):
                    raise OSError('simulated outbox failure')
                tx.append_event = fail
                yield tx
        failing = type('FailingStore', (), {'transaction': staticmethod(failing_transaction)})()
        cmd = command()
        with self.assertRaises(OSError):
            ContentWorkflow(failing, authorize).execute(cmd)
        self.assertIsNone(self.current(cmd.metadata.command_id))
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(cmd.metadata.operation_id))
            self.assertIsNone(tx.get_receipt(cmd.metadata.command_id))
        self.execute(cmd)

    def test_unavailable_iam_does_not_save_a_terminal_rejection(self):
        def unavailable(_):
            raise OSError('IAM unavailable')
        cmd = command()
        with self.assertRaises(OSError):
            ContentWorkflow(self.store, unavailable).execute(cmd)
        with self.store.transaction() as tx:
            self.assertIsNone(tx.get_operation(cmd.metadata.operation_id))
        self.execute(cmd)

    def test_missing_actor_identity_is_not_persisted(self):
        cmd = command()
        cmd.metadata.actor.subject_id = ''
        with self.assertRaises(InvalidCommand):
            self.workflow.execute(cmd)
