"""Public Content filtering/pagination on one PostgreSQL snapshot."""
from datetime import UTC, datetime
import unittest

import grpc
from contracts.common.v1 import content_pb2 as content
from contracts.grpc.v1 import content_pb2 as api
from services.content.queries import ContentQueries, QueryError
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

    def material(self, *, published=True, kind=content.MATERIAL_KIND_ARTICLE, section='diseases'):
        cmd = command()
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
