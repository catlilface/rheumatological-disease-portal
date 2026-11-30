"""Compatibility and semantic distinctions at the Content wire boundary."""
import unittest

from contracts.common.v1 import content_pb2 as content
from contracts.commands.v1.content_pb2 import ContentCommand
from contracts.events.v1.content_pb2 import ContentEvent
from contracts.grpc.v1 import iam_pb2 as iam


class ContentContracts(unittest.TestCase):
    def test_legacy_article_body_wire_keeps_original_fields(self):
        # Encoded by the pre-MIS-34 schema: slug=ra, disease_tag=RA, title=Title.
        body = content.ArticleBody.FromString(b'\x0a\x02ra\x12\x02RA\x1a\x05Title')
        self.assertEqual((body.slug, body.disease_tag, body.title), ('ra', 'RA', 'Title'))
        self.assertEqual(body.kind, content.MATERIAL_KIND_UNSPECIFIED)

    def test_doctor_route_revision_preserves_review_and_status_for_invalidation(self):
        event = ContentEvent()
        revision = event.doctor_route_changed.revision
        revision.reference.article_id = '019b0000-0000-7000-8000-000000000001'
        revision.reference.version = 5
        revision.content.kind = content.MATERIAL_KIND_DOCTOR_ROUTE
        revision.content.editorial_code = 'REFERRAL_GUIDE'
        revision.content.source_version = '1.0'
        revision.status = content.REVIEW_STATUS_DRAFT
        decoded = ContentEvent.FromString(event.SerializeToString())
        self.assertEqual(decoded.WhichOneof('payload'), 'doctor_route_changed')
        self.assertEqual(decoded.doctor_route_changed.revision.status, content.REVIEW_STATUS_DRAFT)
        self.assertEqual(decoded.doctor_route_changed.revision.reference.version, 5)
        deleted = ContentEvent()
        deleted.metadata.entity_version = 6
        deleted.doctor_route_deleted.route_id = revision.reference.article_id
        self.assertEqual(ContentEvent.FromString(deleted.SerializeToString()).WhichOneof('payload'), 'doctor_route_deleted')

    def test_legacy_article_event_keeps_wire_payload_tag(self):
        # Empty ArticleChanged (old oneof field 2), including empty Article field 1.
        event = ContentEvent.FromString(b'\x12\x02\x0a\x00')
        self.assertEqual(event.WhichOneof('payload'), 'article_changed')

    def test_command_authorization_payload_contains_no_browser_credential(self):
        self.assertNotIn('access_token', iam.CheckContentCommandAccessRequest.DESCRIPTOR.fields_by_name)
        self.assertNotIn('refresh_token', iam.CheckContentCommandAccessRequest.DESCRIPTOR.fields_by_name)
        command = ContentCommand.FromString(b'\x12\x04\x0a\x02\x0a\x00')
        self.assertEqual(command.WhichOneof('payload'), 'create')
        self.assertEqual(command.create.material_id, '')
