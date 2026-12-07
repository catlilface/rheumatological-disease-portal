"""Content privileges must not imply patient access or combine staff roles."""
import unittest

from contracts.grpc.v1 import iam_pb2 as api
from ..sessions import can_access


class ContentPolicy(unittest.TestCase):
    def principal(self, role):
        p = api.Principal(is_guest=role is None, roles=[] if role is None else [role])
        p.actor.subject_id = 'actor'
        return p

    def test_roles_separate_authoring_from_publication_for_both_material_kinds(self):
        expected = {
            'createArticle': {3}, 'updateArticle': {3}, 'submitArticleForReview': {3},
            'approveArticle': {2}, 'publishArticle': {2}, 'unpublishArticle': {2}, 'deleteArticle': {2}, 'rejectArticle': {2},
            'getArticle': {2, 3}, 'getCurrentArticle': {2, 3},
        }
        for kind in ('knowledge_article', 'doctor_route'):
            for action, allowed_roles in expected.items():
                for role in (None, 1, 2, 3):
                    with self.subTest(kind=kind, action=action, role=role):
                        self.assertEqual(can_access(self.principal(role), action, kind, 'material', 'author'),
                                         role in allowed_roles)

    def test_community_access_is_not_editorial_or_medical_authority(self):
        for role in (None, 1, 2, 3):
            p = self.principal(role)
            for action in ('submitTopic', 'submitPost', 'flagContent'):
                self.assertEqual(can_access(p, action, 'community', 'id', ''), role is not None)
            for action in ('listModerationCases', 'moderateContent', 'deleteTopic', 'deletePost'):
                self.assertEqual(can_access(p, action, 'community', 'id', ''), role == api.USER_ROLE_ADMIN)
            self.assertEqual(can_access(p, 'getOperation', 'community_operation', 'id', 'actor'), role is not None)
            self.assertFalse(can_access(p, 'getOperation', 'community_operation', 'id', 'other'))
            self.assertFalse(can_access(p, 'publishArticle', 'community', 'id', 'actor'))

    def test_operation_requires_initiator_and_current_editorial_role(self):
        for role in (None, 1, 2, 3):
            p = self.principal(role)
            self.assertEqual(can_access(p, 'getOperation', 'content_operation', 'op', 'actor'), role in (2, 3))
            self.assertFalse(can_access(p, 'getOperation', 'content_operation', 'op', 'other'))
            self.assertFalse(can_access(p, 'publishArticle', 'content_operation', 'op', 'actor'))

    def test_editors_can_list_only_their_own_content_and_admins_can_list_any_author(self):
        for role in (None, 1, 2, 3):
            p = self.principal(role)
            self.assertEqual(can_access(p, 'listAuthorContent', 'author_content', 'actor', 'actor'), role in (2, 3))
            self.assertEqual(can_access(p, 'listAuthorContent', 'author_content', 'other', 'other'), role == 2)
        editor = self.principal(3)
        editor.publication_restriction.active = True
        self.assertTrue(can_access(editor, 'listAuthorContent', 'author_content', 'actor', 'actor'))

    def test_unknown_roles_actions_and_malformed_principals_fail_closed(self):
        for roles, guest in (([], False), ([99], False), ([2, 3], False), ([2], True)):
            p = api.Principal(roles=roles, is_guest=guest)
            p.actor.subject_id = 'actor'
            self.assertFalse(can_access(p, 'publishArticle', 'knowledge_article', 'id', 'actor'))
        for role in (2, 3):
            p = self.principal(role)
            for kind, action in (('knowledge_article', 'unknown'), ('unknown', 'publishArticle'),
                                 ('doctor_route', 'getOperation'), ('result', 'getExactResult')):
                self.assertFalse(can_access(p, action, kind, 'id', 'actor'))
