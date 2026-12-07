"""Editorial permissions shared by browser prechecks and Content execution."""
from contracts.grpc.v1 import iam_pb2 as api

MATERIAL_TYPES = frozenset({'knowledge_article', 'doctor_route'})
COMMUNITY_COMMANDS = frozenset({'submitTopic', 'submitPost', 'flagContent', 'moderateContent', 'deleteTopic', 'deletePost'})
CONTENT_TYPES = MATERIAL_TYPES | {'site_settings', 'author_content', 'review_queue', 'content_operation', 'community', 'community_operation'}
EDITOR_COMMANDS = frozenset({'createArticle', 'updateArticle', 'submitArticleForReview'})
ADMIN_COMMANDS = frozenset({'approveArticle', 'publishArticle', 'unpublishArticle', 'deleteArticle', 'rejectArticle'})
COMMANDS = EDITOR_COMMANDS | ADMIN_COMMANDS
READS = frozenset({'getArticle', 'getCurrentArticle'})


def publication_banned(principal, action, resource_type):
    return principal.publication_restriction.active and (
        (resource_type in MATERIAL_TYPES and action in EDITOR_COMMANDS and list(principal.roles) == [api.USER_ROLE_EDITOR])
        or (resource_type == 'community' and action in ('submitTopic', 'submitPost')))


def can_access_content(principal, action, resource_type, owner):
    roles = list(principal.roles)
    if principal.is_guest or len(roles) != 1 or roles[0] not in (api.USER_ROLE_PATIENT, api.USER_ROLE_EDITOR, api.USER_ROLE_ADMIN):
        return False
    if publication_banned(principal, action, resource_type):
        return False
    if resource_type == 'site_settings':
        return action in ('stageSiteFile','publishSiteSetting') and roles == [api.USER_ROLE_ADMIN]
    if resource_type == 'author_content':
        return action == 'listAuthorContent' and (
            roles == [api.USER_ROLE_ADMIN]
            or (roles == [api.USER_ROLE_EDITOR] and owner == principal.actor.subject_id))
    if resource_type == 'review_queue':
        return action == 'listReviewQueue' and roles == [api.USER_ROLE_ADMIN]
    if resource_type == 'community_operation':
        return action == 'getOperation' and owner == principal.actor.subject_id
    if resource_type == 'community':
        if action in ('moderateContent', 'listModerationCases', 'deleteTopic', 'deletePost'):
            return roles[0] == api.USER_ROLE_ADMIN
        return action in COMMUNITY_COMMANDS
    if roles[0] == api.USER_ROLE_PATIENT:
        return False
    if resource_type == 'content_operation':
        return action == 'getOperation' and owner == principal.actor.subject_id
    if resource_type not in MATERIAL_TYPES:
        return False
    if action in READS:
        return True
    commands = EDITOR_COMMANDS if roles[0] == api.USER_ROLE_EDITOR else ADMIN_COMMANDS
    return action in commands
