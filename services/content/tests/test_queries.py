"""Public Content filtering/pagination on one PostgreSQL snapshot."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4
import unittest
from unittest.mock import patch

import grpc
from contracts.common.v1 import content_pb2 as content
from contracts.grpc.v1 import content_pb2 as api
from services.content.queries import ContentQueries, QueryError
from services.content.public_cache import PublicCache
from services.content.postgres_store import PostgresContentStore
from services.content.workflow import ContentWorkflow
from . import test_postgres
from .test_workflow import command, authorize, ADMIN


class PublicQueries(unittest.TestCase):
    def setUp(self):
        self.store = PostgresContentStore(test_postgres.CONNECT)
        self.queries = ContentQueries(self.store)
        self.now = datetime.now(UTC)
        self.workflow = ContentWorkflow(self.store, authorize, clock=lambda: self.now)
        self.tag = 'QUERY_' + command().metadata.command_id

    def material(self, *, published=True, kind=content.MATERIAL_KIND_ARTICLE, section='diseases', slug=None):
        cmd = command()
        if slug is not None:
            cmd.create.content.slug = slug
        cmd.create.content.kind, cmd.create.content.section = kind, section
        cmd.create.content.disease_tag = self.tag if kind == content.MATERIAL_KIND_ARTICLE else ''
        self.workflow.execute(cmd)
        mid = cmd.metadata.command_id
        if published:
            for action, version, actor in [('submit_for_review', 1, None), ('approve', 2, ADMIN), ('publish', 3, ADMIN)]:
                kwargs = {'actor': actor} if actor else {}
                self.workflow.execute(command(action, mid, version, **kwargs))
        return mid, cmd.create.content.slug

    def request(self, size=2):
        req = api.ListPublishedArticlesRequest(disease_tag=self.tag)
        req.page.page_size = size
        return req

    def test_author_directory_filters_and_returns_only_content_fields(self):
        from .test_workflow import EDITOR
        mid, _ = self.material(published=False)
        page = self.queries.author_content(EDITOR, 100, 0)
        entry = next(r for r in page['items'] if r['id'] == mid)
        self.assertEqual(set(entry), {'id', 'kind', 'title', 'body', 'status'})
        self.assertEqual((entry['kind'], entry['status']), ('article', 'draft'))
        self.assertNotIn(mid, [r['id'] for r in self.queries.author_content(ADMIN, 100, 0)['items']])

    def test_review_queue_only_contains_current_revisions_awaiting_admin_action(self):
        article, _ = self.material(published=False)
        route, _ = self.material(published=False, kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        def entries():
            page = self.queries.review_queue(100, 0)
            beyond = self.queries.review_queue(1, page.total)
            self.assertEqual((len(beyond.items), beyond.total), (0, page.total))
            return {r.material_id: r.status for r in page.items}
        self.assertNotIn(article, entries())
        for mid in (article, route):
            self.workflow.execute(command('submit_for_review', mid, 1))
        self.workflow.execute(command('approve', article, 2, actor=ADMIN))
        current = entries()
        self.assertEqual((current[article], current[route]), ('approved', 'under_review'))
        self.workflow.execute(command('publish', article, 3, actor=ADMIN))
        self.workflow.execute(command('delete', route, 2, actor=ADMIN))
        self.assertTrue({article, route}.isdisjoint(entries()))

    def test_editorial_author_filter_counts_all_matching_revisions_before_pagination(self):
        from .test_workflow import EDITOR
        baseline = self.queries.author_content(EDITOR, 1, 0, editorial_only=True, status='under_review')['total']
        draft, _ = self.material(published=False)
        reviewed, _ = self.material(published=False)
        route, _ = self.material(published=False, kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        for mid in (reviewed, route):
            self.workflow.execute(command('submit_for_review', mid, 1))
        rejected = command('reject', reviewed, 2, actor=ADMIN)
        rejected.reject.reason = 'Уточните ссылки.'
        self.workflow.execute(rejected)
        page = self.queries.author_content(EDITOR, 1, 0, editorial_only=True, status='under_review')
        self.assertEqual((page['total'], len(page['items'])), (baseline + 1, 1))
        self.assertEqual(page['items'][0]['id'], route)
        beyond = self.queries.author_content(EDITOR, 1, int(page['total']), editorial_only=True, status='under_review')
        self.assertEqual((beyond['total'], len(beyond['items'])), (baseline + 1, 0))
        rejection = self.queries.author_content(EDITOR, 100, 0, editorial_only=True, status='rejected')['items'][0]
        self.assertEqual((rejection['id'], rejection['version'], rejection['rejection_reason']), (reviewed, 3, 'Уточните ссылки.'))
        self.assertTrue(rejection['updated_at'])
        self.assertEqual(self.queries.author_content(ADMIN, 100, 0, editorial_only=True)['total'], 0)
        self.assertNotIn(draft, [row['id'] for row in page['items']])

    def test_default_doctor_route_selects_latest_current_publication_without_canonical_slug(self):
        older, older_slug = self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        self.addCleanup(self.workflow.execute, command('unpublish', older, 4, actor=ADMIN))
        self.now += timedelta(seconds=1)
        latest, _ = self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        unpublish_latest = command('unpublish', latest, 4, actor=ADMIN)
        self.addCleanup(self.workflow.execute, unpublish_latest)
        self.now += timedelta(seconds=1)
        self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='', published=False)

        self.assertEqual(self.queries.doctor_route('').route_id, latest)
        self.assertEqual(self.queries.doctor_route(older).route_id, older)
        self.assertEqual(self.queries.doctor_route(older_slug).route_id, older)
        self.workflow.execute(unpublish_latest)
        self.assertEqual(self.queries.doctor_route('').route_id, older)

    def test_default_doctor_route_prefers_the_canonical_publication(self):
        canonical, _ = self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='', slug='doctor-route')
        unpublish_canonical = command('unpublish', canonical, 4, actor=ADMIN)
        self.addCleanup(self.workflow.execute, unpublish_canonical)
        self.now += timedelta(seconds=1)
        other, _ = self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        self.addCleanup(self.workflow.execute, command('unpublish', other, 4, actor=ADMIN))
        self.assertEqual(self.queries.doctor_route('').route_id, canonical)
        self.assertEqual(self.queries.doctor_route(other).route_id, other)
        self.workflow.execute(unpublish_canonical)
        self.assertEqual(self.queries.doctor_route('').route_id, other)

    def test_filtering_excludes_drafts_routes_and_other_sections_before_total_and_page(self):
        public, slug = self.material()
        self.material(published=False)
        self.material(section='medications')
        self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        req = self.request()
        req.section = 'diseases'
        result = self.queries.list(req)
        self.assertTrue(result.HasField('total'))
        self.assertEqual(result.total, 1)
        self.assertEqual([a.reference.article_id for a in result.articles], [public])
        self.assertEqual(self.queries.article(slug).reference.version, 4)

    def test_offset_and_token_pages_keep_exact_total_with_uuid_tie_break(self):
        ids = sorted(self.material()[0] for _ in range(3))
        req = self.request()
        first = self.queries.list(req)
        self.assertEqual([a.reference.article_id for a in first.articles], ids[:2])
        self.assertEqual(first.total, 3)
        self.assertTrue(first.next_page_token)
        req.page.page_token = first.next_page_token
        last = self.queries.list(req)
        self.assertEqual([a.reference.article_id for a in last.articles], ids[2:])
        self.assertEqual(last.total, 3)
        self.assertEqual(last.next_page_token, '')
        req.page.ClearField('page_token')
        req.page.offset = 1000
        beyond = self.queries.list(req)
        self.assertEqual((len(beyond.articles), beyond.total), (0, 3))

    def test_bad_selectors_and_tokens_from_another_filter_are_invalid(self):
        for _ in range(3): self.material()
        req = self.request()
        token = self.queries.list(req).next_page_token
        requests = []
        for size in (-1, 101):
            requests.append(self.request(size))
        wrong_filter = self.request()
        wrong_filter.page.page_token, wrong_filter.section = token, 'medications'
        requests.append(wrong_filter)
        selectors = self.request()
        selectors.page.page_token, selectors.page.offset = token, 0
        requests.append(selectors)
        malformed = self.request()
        malformed.page.page_token = 'invalid!'
        requests.append(malformed)
        for req in requests:
            with self.assertRaises(QueryError) as caught:
                self.queries.list(req)
            self.assertEqual(caught.exception.status, grpc.StatusCode.INVALID_ARGUMENT)

    def temporary_cache(self):
        # Run the actual default Compose service, never a shared project or data volume.
        project = 'content-cache-test-' + uuid4().hex
        root = Path(__file__).resolve().parents[3]
        # Only the disposable project publishes a loopback port for this host-side runner.
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        override = Path(temporary.name) / 'test.yaml'
        override.write_text('networks: {content-cache: {internal: false}}\n', encoding='utf-8')
        compose = ['docker', 'compose', '-p', project, '-f', str(root / 'compose.yaml'), '-f', str(override)]
        self.addCleanup(subprocess.run, [*compose, 'down', '-v'], check=True)
        cid = subprocess.check_output([*compose, 'run', '--detach', '--no-deps',
                                       '-p', '127.0.0.1::6379', 'content-cache'], text=True).strip()
        self.addCleanup(subprocess.run, ['docker', 'rm', '-f', cid], check=True)
        def cli(*args):
            return subprocess.check_output(['docker', 'exec', cid, 'valkey-cli', *args], text=True).strip()
        port = subprocess.check_output(['docker', 'port', cid, '6379/tcp'], text=True).rsplit(':', 1)[1]
        cache = PublicCache('127.0.0.1', int(port))
        until = monotonic() + 10
        while monotonic() < until:
            try:
                if cli('PING') == 'PONG':
                    return cid, cache, cli
            except subprocess.CalledProcessError:
                pass
            sleep(.1)
        self.fail('Valkey did not start')

    def test_real_valkey_warm_hit_corruption_and_withdrawal(self):
        _, cache, cli = self.temporary_cache()
        queries = ContentQueries(self.store, cache)
        draft, draft_slug = self.material(published=False)
        self.assertEqual(queries.current(draft).status, 'draft')
        with self.assertRaises(QueryError): queries.article(draft_slug)
        self.assertEqual(cli('DBSIZE'), '0')
        mid, slug = self.material()
        expected = self.queries.article(slug)
        self.assertEqual(queries.article(slug), expected)
        key = cli('KEYS', '*')
        self.assertIn(mid, key)
        self.assertGreater(int(cli('TTL', key)), 0)
        with patch.object(queries, '_load_snapshot', side_effect=AssertionError('warm hit read DB body')):
            self.assertEqual(queries.article(slug), expected)
        # A valid protobuf with matching reference/status but different text must not pass.
        forged = content.Article()
        forged.CopyFrom(expected)
        forged.content.title = 'X' * len(expected.content.title)
        cache.put(key, forged.SerializeToString())
        self.assertEqual(cache.get(key), forged.SerializeToString())
        self.assertEqual(queries.article(slug), expected)
        self.assertEqual(cache.get(key), expected.SerializeToString())
        self.workflow.execute(command('unpublish', mid, 4, actor=ADMIN))
        self.assertGreater(int(cli('EXISTS', key)), 0)
        with patch.object(cache, 'get', side_effect=AssertionError('withheld body consulted')), self.assertRaises(QueryError) as caught:
            queries.article(slug)
        self.assertEqual(caught.exception.status, grpc.StatusCode.NOT_FOUND)

    def test_real_valkey_stalled_and_stopped_reads_fall_back_to_postgres(self):
        cid, cache, cli = self.temporary_cache()
        queries = ContentQueries(self.store, cache)
        _, slug = self.material()
        expected = queries.article(slug)
        self.assertEqual(cli('DBSIZE'), '1')
        self.assertEqual(cli('CLIENT', 'PAUSE', '5000', 'ALL'), 'OK')
        started = monotonic()
        self.assertEqual(queries.article(slug), expected)
        self.assertLess(monotonic() - started, 3)
        subprocess.run(['docker', 'stop', cid], check=True)
        self.assertEqual(queries.article(slug), expected)

    def test_default_page_size_and_empty_total(self):
        req = self.request(0)
        result = self.queries.list(req)
        self.assertEqual(result.total, 0)
        self.assertTrue(result.HasField('total'))
        for _ in range(21): self.material()
        result = self.queries.list(req)
        self.assertEqual((len(result.articles), result.total), (20, 21))
        req.page.page_size = 100
        result = self.queries.list(req)
        self.assertEqual((len(result.articles), result.total), (21, 21))

    def test_page_fetches_only_its_summaries_from_postgres(self):
        articles = sorted(self.material() for _ in range(3))
        expected = self.queries.article(articles[1][1])
        fetched = []
        transaction = self.store.transaction

        @contextmanager
        def observe_transaction():
            with transaction() as tx:
                fetch = tx.cursor.fetchall

                def fetch_page():
                    rows = fetch()
                    fetched.extend(rows)
                    return rows

                with patch.object(tx.cursor, 'fetchall', side_effect=fetch_page):
                    yield tx

        request = self.request(size=1)
        request.page.offset = 1
        with patch.object(self.store, 'transaction', side_effect=observe_transaction):
            page = self.queries.list(request)
        self.assertEqual((page.total, len(page.articles), len(fetched)), (3, 1, 1))
        self.assertFalse(any(isinstance(value, (bytes, bytearray, memoryview)) for value in fetched[0]))
        self.assertNotIn(expected.content.body_markdown, fetched[0])
        self.assertEqual(page.articles[0], content.ArticleSummary(
            reference=expected.reference, slug=expected.content.slug, disease_tag=expected.content.disease_tag,
            title=expected.content.title, summary=expected.content.summary, reviewer=expected.reviewer,
            published_at=expected.published_at, section=expected.content.section))

    def publication_from_previous_writer(self, snapshot_status=content.REVIEW_STATUS_PUBLISHED):
        mid, slug = self.material(published=False, section='medications')
        display_name = 'Редактор'
        with self.store.transaction() as tx:
            draft = tx.get_current(mid)
            published = replace(draft, version=2, status='published', reviewer_id=ADMIN,
                                reviewed_at=self.now, published_at=self.now, reviewer_name=display_name).to_article()
            published.status = snapshot_status
            published.content.body_markdown = 'Long article body. ' * 30
            # The previous Content image does not supply the catalogue columns.
            cur = tx.cursor
            cur.execute('''INSERT INTO material_versions
                (material_id,version,title,summary,body_markdown,disease_tag,author_id,reviewer_id,
                 reviewed_at,status,slug,snapshot,published_at)
                SELECT material_id,2,title,summary,%s,disease_tag,author_id,%s,%s,'published',slug,%s,%s
                FROM material_versions WHERE material_id=%s AND version=1 RETURNING id''',
                        (published.content.body_markdown, ADMIN, self.now,
                         published.SerializeToString(), self.now, mid))
            (version_id,) = cur.fetchone()
            for ordinal, source in enumerate(published.content.sources):
                cur.execute('INSERT INTO material_sources(version_id,ordinal,title,url) VALUES (%s,%s,%s,%s)',
                            (version_id, ordinal, source.title, source.url))
            cur.execute('UPDATE materials SET current_version=2 WHERE id=%s', (mid,))
        return slug, published

    def test_publication_from_previous_writer_keeps_section_and_reviewer(self):
        slug, published = self.publication_from_previous_writer()
        request = self.request()
        request.section = 'medications'
        result = self.queries.list(request)
        self.assertEqual(result.total, 1)
        self.assertEqual((result.articles[0].slug, result.articles[0].section), (slug, 'medications'))
        self.assertEqual(result.articles[0].reviewer, published.reviewer)

    def test_publication_from_previous_writer_with_draft_snapshot_stays_hidden(self):
        self.publication_from_previous_writer(content.REVIEW_STATUS_DRAFT)
        result = self.queries.list(self.request())
        self.assertEqual((result.total, len(result.articles)), (0, 0))

    def test_unpublish_hides_card_and_doctor_route_uses_persisted_revision(self):
        mid, slug = self.material()
        self.workflow.execute(command('unpublish', mid, 4, actor=ADMIN))
        with self.assertRaises(QueryError) as caught:
            self.queries.article(slug)
        self.assertEqual(caught.exception.status, grpc.StatusCode.NOT_FOUND)
        route, _ = self.material(kind=content.MATERIAL_KIND_DOCTOR_ROUTE, section='')
        self.assertEqual(self.queries.doctor_route(route).version, 4)
        self.workflow.execute(command('unpublish', route, 4, actor=ADMIN))
        with self.assertRaises(QueryError):
            self.queries.doctor_route(route)
