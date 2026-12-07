"""Read boundary. Editorial data requires a BFF certificate and fresh IAM audit."""
import asyncio
from datetime import UTC, datetime, timedelta
from functools import wraps
from http.cookies import SimpleCookie, CookieError
from uuid import uuid7

import grpc
from pg8000.exceptions import Error as DatabaseError
from contracts.common.v1 import metadata_pb2 as meta
from contracts.grpc.v1 import content_pb2_grpc as rpc, iam_pb2 as iam
from .queries import QueryError, missing
from . import community_reads


def endpoint(method):
    @wraps(method)
    async def call(self, request, context):
        try:
            # pg8000 and the IAM client are synchronous; keep the aio loop free.
            return await asyncio.to_thread(method, self, request, context)
        except QueryError as error:
            await context.abort(error.status, error.code)
        except grpc.RpcError as error:
            status = grpc.StatusCode.UNAUTHENTICATED if error.code() == grpc.StatusCode.UNAUTHENTICATED else grpc.StatusCode.UNAVAILABLE
            await context.abort(status, 'SESSION_REQUIRED' if status == grpc.StatusCode.UNAUTHENTICATED else 'AUTHORIZATION_UNAVAILABLE')
        except (DatabaseError, OSError, ValueError):
            await context.abort(grpc.StatusCode.UNAVAILABLE, 'CONTENT_UNAVAILABLE')
    return call


class Content(rpc.ContentQueryServiceServicer):
    def __init__(self, queries, authorizer):
        self.queries, self.authorizer = queries, authorizer

    def authenticate(self, request, context):
        if context.auth_context().get('x509_common_name') != [b'bff']:
            raise QueryError(grpc.StatusCode.PERMISSION_DENIED, 'SERVICE_NOT_AUTHORIZED')
        cookies = [value for key, value in context.invocation_metadata() if key == 'cookie']
        token = ''
        try:
            parsed = SimpleCookie()
            if len(cookies) == 1 and cookies[0].count('portal_session=') == 1:
                parsed.load(cookies[0])
                token = parsed['portal_session'].value if 'portal_session' in parsed else ''
        except CookieError:
            pass
        if not token:
            raise QueryError(grpc.StatusCode.UNAUTHENTICATED, 'SESSION_REQUIRED')
        if self.authorizer is None:
            raise QueryError(grpc.StatusCode.UNAVAILABLE, 'AUTHORIZATION_UNAVAILABLE')
        principal = self.authorizer.rpc.Authenticate(iam.AuthenticateRequest(request_id=str(uuid7()), access_token=token), timeout=self.timeout(context))
        if principal.actor != request.context.actor:
            raise QueryError(grpc.StatusCode.UNAUTHENTICATED, 'SESSION_REQUIRED')
        return token

    def timeout(self, context):
        return max(.001, min(self.authorizer.timeout, context.time_remaining() or self.authorizer.timeout))

    def authorize(self, request, context, token, action, kind, target, owner='', version=None):
        resource = meta.ResourceReference(resource_type=kind, resource_id=target)
        if version is not None:
            resource.version = version
        decision = self.authorizer.rpc.CheckAccess(iam.CheckAccessRequest(
            context=request.context, access_token=token, action=action, resource=resource,
            resource_owner_subject_id=owner), timeout=self.timeout(context))
        if not decision.allowed:
            status = grpc.StatusCode.UNAUTHENTICATED if decision.reason_code == 'ACCESS_REVOKED' else (
                grpc.StatusCode.NOT_FOUND if kind in ('content_operation', 'community_operation') else grpc.StatusCode.PERMISSION_DENIED)
            raise QueryError(status, 'SESSION_REQUIRED' if status == grpc.StatusCode.UNAUTHENTICATED else status.name)
        now = datetime.now(UTC)
        if (not decision.HasField('expires_at') or not decision.HasField('evaluated_at')
                or decision.expires_at.ToDatetime(UTC) <= now
                or decision.expires_at.ToDatetime(UTC) > decision.evaluated_at.ToDatetime(UTC) + timedelta(seconds=5)):
            raise QueryError(grpc.StatusCode.UNAVAILABLE, 'AUTHORIZATION_UNAVAILABLE')

    def editorial(self, request, context, mid, version=None):
        token = self.authenticate(request, context)
        revision, lookup = None, None
        try:
            revision = self.queries.current(mid, version)
        except QueryError as error:
            if error.status != grpc.StatusCode.NOT_FOUND: raise
            lookup = error
        self.authorize(request, context, token, 'getCurrentArticle' if version is None else 'getArticle',
                       revision.entity_type if revision else 'knowledge_article', mid,
                       revision.author_id if revision else '', version)
        if lookup: raise lookup
        return revision.to_article()

    @endpoint
    def ReadCommunity(self, request, context):
        return community_reads.read(self, request, context)

    @endpoint
    def GetSiteSettings(self, request, context):
        from .site_settings import current
        return current(self.queries.store)

    @endpoint
    def GetSiteFile(self, request, context):
        from .site_settings import file_revision
        return file_revision(self.queries.store, request.revision_id)

    @endpoint
    def StageSiteFile(self, request, context):
        from .site_settings import stage
        token = self.authenticate(request, context)
        self.authorize(request, context, token, 'stageSiteFile', 'site_settings', request.context.actor.subject_id)
        return stage(request.field, request.data)

    @endpoint
    def ListAuthorContent(self, request, context):
        token = self.authenticate(request, context)
        from .workflow import uuid7_string
        from .queries import invalid
        if not uuid7_string(request.author_id):
            invalid()
        self.authorize(request, context, token, 'listAuthorContent', 'author_content', request.author_id,
                       owner=request.author_id)
        return self.queries.author_content(request.author_id, request.limit, request.offset,
                                          editorial_only=request.editorial_only,
                                          status=request.status if request.HasField('status') else None)

    @endpoint
    def ListReviewQueue(self, request, context):
        token = self.authenticate(request, context)
        self.authorize(request, context, token, 'listReviewQueue', 'review_queue', request.context.actor.subject_id)
        return self.queries.review_queue(request.limit, request.offset)

    @endpoint
    def ListPublishedArticles(self, request, context):
        return self.queries.list(request)

    @endpoint
    def GetPublishedArticle(self, request, context):
        return self.queries.article(request.slug)

    @endpoint
    def GetDoctorRoute(self, request, context):
        return self.queries.doctor_route(request.route_id)

    @endpoint
    def GetCurrentArticle(self, request, context):
        return self.editorial(request, context, request.article_id)

    @endpoint
    def GetArticle(self, request, context):
        return self.editorial(request, context, request.article.article_id, request.article.version)

    @endpoint
    def GetOperation(self, request, context):
        token = self.authenticate(request, context)
        operation = None
        try:
            operation = self.queries.operation(request.operation_id)
        except QueryError as error:
            if error.status != grpc.StatusCode.NOT_FOUND: raise
        self.authorize(request, context, token, 'getOperation', 'content_operation', request.operation_id,
                       operation.subject_id if operation else '')
        if operation is None: missing()
        return meta.Operation.FromString(operation.response)
