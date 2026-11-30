"""Durable import recovery over the owner workflow, without direct publication SQL."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from google.protobuf.json_format import MessageToDict
from contracts.common.v1 import content_pb2 as pb, metadata_pb2 as meta
from services.content.corpus import load_corpus, fingerprint, canonical, Material
from services.content.import_materials import Importer, ImportFailure, Journal
from services.content.storage import InMemoryContentStore
from services.content.workflow import ContentWorkflow
from .test_workflow import command, authorize, ADMIN, EDITOR


def revision(value):
    article = value.to_article()
    data = MessageToDict(article, preserving_proto_field_name=True, always_print_fields_with_no_presence=True,
                         use_integers_for_enums=True)
    body = data['content']
    body['kind'] = value.kind
    return dict(material_id=value.material_id, version=value.version, status=value.status, content=body,
                author_id=value.author_id, reviewer=data.get('reviewer'), updated_at=data['updated_at'],
                **{k: data[k] for k in ('reviewed_at', 'published_at') if k in data})


class OwnerAPI:
    """Test boundary uses actual domain/storage; only HTTP/Kafka delivery is replaced."""
    base_url = 'https://import.example.test'
    identities = {'editor': fingerprint('editor@example.test'), 'admin': fingerprint('admin@example.test')}

    def __init__(self):
        self.store = InMemoryContentStore()
        self.workflow = ContentWorkflow(self.store, authorize)
        self.commands, self.operations, self.sent = {}, {}, []
        self.lose_receipt, self.fail_read, self.conflict = None, False, False

    def send(self, role, action, key, mid, version, body):
        self.sent.append((role, action, key))
        if key not in self.commands:
            mapping = {'submit': 'submit_for_review'}
            cmd = command(mapping.get(action, action), mid or '', version or 0, actor=EDITOR if role == 'editor' else ADMIN)
            if action == 'create':
                copy = deepcopy(body)
                copy['kind'] = pb.MATERIAL_KIND_ARTICLE if copy['kind'] == 'article' else pb.MATERIAL_KIND_DOCTOR_ROUTE
                cmd.create.content.CopyFrom(pb.ArticleBody(**copy))
            self.commands[key] = cmd
        cmd = self.commands[key]
        if self.conflict and action == 'publish':
            self.conflict = False
            update = command('update', mid, version)
            with self.store.transaction() as tx:
                update.update.content.CopyFrom(tx.get_current(mid).content)
            update.update.content.title = 'External editor change'
            self.workflow.execute(update)
        op = self.workflow.execute(cmd)
        self.operations[op.operation_id] = op
        if self.lose_receipt == action:
            self.lose_receipt = None
            raise ImportFailure('HTTP_UNAVAILABLE')
        return {'operation_id': op.operation_id, 'status_url': '/api/v1/operations/content/' + op.operation_id}

    def operation(self, role, location):
        op = self.operations[location.rsplit('/', 1)[1]]
        result = dict(operation_id=op.operation_id, state=meta.OperationState.Name(op.state).removeprefix('OPERATION_STATE_').lower(),
                      resources=[dict(resource_type=r.resource_type, resource_id=r.resource_id, version=r.version) for r in op.resources])
        if op.HasField('error'): result['error'] = {'code': op.error.code, 'message': op.error.message}
        return result

    def current(self, mid):
        if self.fail_read:
            self.fail_read = False
            raise ImportFailure('HTTP_UNAVAILABLE')
        with self.store.transaction() as tx:
            value = tx.get_current(mid)
        if value is None or value.deleted: raise ImportFailure('MATERIAL_MISSING')
        return revision(value)

    def public_article(self, slug):
        with self.store.transaction() as tx:
            rows = list(tx._state.revisions.values())
        candidates = [r for r in rows if r.content.slug == slug and r.status == 'published']
        value = max(candidates, key=lambda r: r.version)
        body = revision(value)['content']
        return dict(version=value.version, title=body['title'], slug=body['slug'], section=body['section'], disease_tag=body['disease_tag'],
                    summary=body['summary'], template_version=body['template_version'], body_markdown=body['body_markdown'], sources=body['sources'],
                    reviewer={'display_name': value.reviewer_name})

    def public_route(self):
        article = self.public_article('doctor-route')
        return {k: article[k] for k in ('version', 'title', 'body_markdown', 'sources', 'reviewer')}

    def public_list(self):
        return {'items': [self.public_article(m.content['slug']) for m in load_corpus() if m.content['kind'] == 'article'], 'total': 4}


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix='mis34-import-unit-')
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / 'import.sqlite3'
        self.api = OwnerAPI()

    def run_import(self):
        return Importer(self.api, self.path, load_corpus(), wait_seconds=.2).run()

    def test_publish_all_five_with_real_domain_roles_and_reviewer(self):
        result = self.run_import()
        self.assertEqual(len(result), 5)
        self.assertEqual([entry['version'] for entry in result], [4] * 5)
        self.assertEqual([r[:2] for r in self.api.sent], [('editor', 'create'), ('editor', 'submit'), ('admin', 'approve'), ('admin', 'publish')] * 5)
        for entry in result:
            item = self.api.current(entry['material_id'])
            self.assertEqual(item['author_id'], EDITOR)
            self.assertEqual(item['reviewer']['subject_id'], ADMIN)
            self.assertEqual(item['reviewer']['display_name'], 'Редакция портала')
            self.assertIn('reviewed_at', item)

    def test_repeated_completed_import_sends_no_commands_or_events(self):
        initial = self.run_import()
        events, sent = len(self.api.store.outbox_events()), len(self.api.sent)
        self.assertEqual(self.run_import(), initial)
        self.assertEqual(len(self.api.sent), sent)
        self.assertEqual(len(self.api.store.outbox_events()), events)

    def test_resume_after_lost_receipt_for_every_stage_uses_same_keys(self):
        for action in ('create', 'submit', 'approve', 'publish'):
            with self.subTest(action=action), TemporaryDirectory() as directory:
                self.path, self.api = Path(directory) / 'state.sqlite3', OwnerAPI()
                self.api.lose_receipt = action
                with self.assertRaises(ImportFailure): self.run_import()
                key = self.api.sent[-1][2]
                self.run_import()
                self.assertEqual(sum(x[2] == key for x in self.api.sent), 2)
                self.assertEqual(len(self.api.store.outbox_events()), 20)

    def test_resume_after_operation_success_before_local_checkpoint(self):
        self.api.fail_read = True
        with self.assertRaises(ImportFailure): self.run_import()
        result = self.run_import()
        self.assertEqual(len(result), 5)
        self.assertEqual(len(self.api.store.outbox_events()), 20)

    def test_newer_editor_change_is_never_overwritten(self):
        result = self.run_import()
        mid = result[0]['material_id']
        update = command('update', mid, 4)
        with self.api.store.transaction() as tx:
            update.update.content.CopyFrom(tx.get_current(mid).content)
        update.update.content.body_markdown = 'Newer user content'
        self.api.workflow.execute(update)
        before = len(self.api.sent)
        with self.assertRaises(ImportFailure) as caught: self.run_import()
        self.assertEqual(caught.exception.code, 'MATERIAL_CHANGED')
        self.assertEqual(self.api.current(mid)['content']['body_markdown'], 'Newer user content')
        self.assertEqual(len(self.api.sent), before)

    def test_unpublication_is_not_undone_even_when_text_is_unchanged(self):
        result = self.run_import()
        mid = result[-1]['material_id']
        self.api.workflow.execute(command('unpublish', mid, 4, actor=ADMIN))
        with self.assertRaises(ImportFailure) as caught: self.run_import()
        self.assertEqual(caught.exception.code, 'MATERIAL_CHANGED')
        self.assertEqual(self.api.current(mid)['version'], 5)

    def test_concurrent_edit_before_publish_records_owner_conflict(self):
        self.api.conflict = True
        with self.assertRaises(ImportFailure) as caught: self.run_import()
        self.assertIn('MATERIAL_VERSION_CONFLICT', caught.exception.code)
        with self.api.store.transaction() as tx:
            rows = list(tx._state.revisions.values())
        self.assertTrue(any(r.content.title == 'External editor change' for r in rows))
        self.assertFalse(any(r.status == 'published' for r in rows))

    def test_state_is_bound_to_target_accounts_and_content_hash(self):
        self.run_import()
        before = len(self.api.sent)
        target, identities, corpus = self.api.base_url, self.api.identities, load_corpus()
        altered = corpus[0].content
        altered['title'] = 'Changed corpus'
        changed_corpus = (Material(corpus[0].code, canonical(altered), fingerprint(altered)), *corpus[1:])
        cases = [(target + '-other', identities, corpus),
                 (target, {'editor': fingerprint('other'), 'admin': identities['admin']}, corpus),
                 (target, identities, changed_corpus)]
        for base_url, accounts, materials in cases:
            with self.subTest(target=base_url, accounts=accounts):
                self.api.base_url, self.api.identities = base_url, accounts
                with self.assertRaises(ImportFailure) as caught: Importer(self.api, self.path, materials).run()
                self.assertEqual(caught.exception.code, 'IMPORT_CONTEXT_CHANGED')
                self.assertEqual(len(self.api.sent), before)

    def test_deleted_material_is_not_recreated(self):
        result = self.run_import()
        self.api.workflow.execute(command('delete', result[0]['material_id'], 4, actor=ADMIN))
        before = len(self.api.sent)
        with self.assertRaises(ImportFailure) as caught: self.run_import()
        self.assertEqual(caught.exception.code, 'MATERIAL_MISSING')
        self.assertEqual(len(self.api.sent), before)

    def test_journal_excludes_credentials_and_prevents_concurrent_writers(self):
        with Journal(self.path):
            with self.assertRaises(ImportFailure) as caught:
                with Journal(self.path): pass
            self.assertEqual(caught.exception.code, 'IMPORT_ALREADY_RUNNING')
        self.run_import()
        data = self.path.read_bytes()
        self.assertNotIn(b'portal_session', data)
        self.assertNotIn(b'password', data)
