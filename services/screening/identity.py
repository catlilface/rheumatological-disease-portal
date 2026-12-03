"""Verify the forwarded access cookie with IAM; never use caller-supplied actor IDs as credentials."""
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4
import grpc
from contracts.grpc.v1 import iam_pb2, iam_pb2_grpc

TLS = Path('/run/iam-tls')

def tls_credentials():
    return grpc.ssl_channel_credentials((TLS/'ca.crt').read_bytes(), (TLS/'tls.key').read_bytes(), (TLS/'tls.crt').read_bytes())


async def principal_for(context, *, exact_result=False, patient_only=False, operation=False):
    caller = context.auth_context().get('x509_common_name')
    if caller != [b'bff'] and not (exact_result and caller in ([b'documents'], [b'reporting'])):
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, 'Trusted client certificate required')
    cookies = [v for k, v in context.invocation_metadata() if k == 'cookie']
    # BFF forwards only the access cookie, never refresh or the whole browser header.
    if len(cookies) != 1 or not cookies[0].startswith('portal_session=') or ';' in cookies[0]:
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, 'Session required')
    token = cookies[0].removeprefix('portal_session=')
    async with grpc.aio.secure_channel('iam:50051', tls_credentials()) as channel:
        try:
            principal = await iam_pb2_grpc.IamServiceStub(channel).Authenticate(iam_pb2.AuthenticateRequest(request_id=str(uuid4()), access_token=token), timeout=3)
        except grpc.aio.AioRpcError as exc:
            code = grpc.StatusCode.UNAUTHENTICATED if exc.code() == grpc.StatusCode.UNAUTHENTICATED else grpc.StatusCode.UNAVAILABLE
            await context.abort(code, 'Session verification failed')
    if operation and not principal.is_guest and list(principal.roles) == [iam_pb2.USER_ROLE_ADMIN]:
        return principal.actor  # the operation-specific IAM check still follows
    if (principal.is_guest and patient_only) or (not principal.is_guest and (
            list(principal.roles) != [iam_pb2.USER_ROLE_PATIENT] or not principal.has_medical_consent)):
        await context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Patient or guest required')
    return principal.actor


async def check_read(request_context, context, action, kind, identifier, owner, version=None):
    # principal_for already verified caller, cookie shape and actor binding.
    cookie = next(v for k, v in context.invocation_metadata() if k == 'cookie')
    req = iam_pb2.CheckAccessRequest(context=request_context, action=action, resource_owner_subject_id=owner,
                                    access_token=cookie.removeprefix('portal_session='))
    req.resource.resource_type, req.resource.resource_id = kind, identifier
    if version is not None:
        req.resource.version = version
    async with grpc.aio.secure_channel('iam:50051', tls_credentials()) as channel:
        try:
            decision = await iam_pb2_grpc.IamServiceStub(channel).CheckAccess(req, timeout=3)
        except grpc.aio.AioRpcError:
            await context.abort(grpc.StatusCode.UNAVAILABLE, 'Screening access check unavailable.')
    if not decision.allowed or decision.expires_at.ToDatetime(UTC) <= datetime.now(UTC):
        await context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Screening access denied.')
