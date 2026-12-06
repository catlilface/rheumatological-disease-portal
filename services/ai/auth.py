"""Fresh IAM decisions bound to an authenticated BFF request and exact result."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import grpc
from contracts.common.v1 import metadata_pb2 as meta
from contracts.grpc.v1 import iam_pb2 as api, iam_pb2_grpc as rpc
from .errors import ServiceError
from .domain import identifier


class IAMAuthorizer:
    def __init__(self,address='iam:50051',tls_dir='/run/iam-tls'):
        root = Path(tls_dir)
        credentials = grpc.ssl_channel_credentials((root/'ca.crt').read_bytes(),
                         (root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())
        self.channel = grpc.secure_channel(address,credentials)
        self.rpc = rpc.IamServiceStub(self.channel)

    def close(self):
        self.channel.close()

    def call(self,method,request,context):
        remaining = context.time_remaining()
        timeout = min(5,remaining) if remaining is not None else 5
        if timeout<=0:
            raise ServiceError(grpc.StatusCode.DEADLINE_EXCEEDED,'DEADLINE_EXCEEDED')
        try:
            return method(request,timeout=timeout)
        except grpc.RpcError as error:
            if error.code()==grpc.StatusCode.UNAUTHENTICATED:
                raise ServiceError(grpc.StatusCode.UNAUTHENTICATED,'SESSION_REQUIRED') from None
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'AUTHORIZATION_UNAVAILABLE') from None

    def authenticate(self,request,context,*,admin=False):
        if context.auth_context().get('x509_common_name')!=[b'bff']:
            raise ServiceError(grpc.StatusCode.PERMISSION_DENIED,'SERVICE_NOT_AUTHORIZED')
        identifier(request.context.request_id)
        identifier(request.context.actor.subject_id)
        identifier(request.context.actor.session_id)
        values = [value for key,value in context.invocation_metadata() if key=='authorization']
        if len(values)!=1 or not values[0].startswith('Bearer '):
            raise ServiceError(grpc.StatusCode.UNAUTHENTICATED,'SESSION_REQUIRED')
        token = values[0][7:]
        if not token or len(token)>8192 or any(c.isspace() for c in token):
            raise ServiceError(grpc.StatusCode.UNAUTHENTICATED,'SESSION_REQUIRED')
        principal = self.call(self.rpc.Authenticate,api.AuthenticateRequest(
            request_id=request.context.request_id,access_token=token),context)
        if principal.actor!=request.context.actor:
            raise ServiceError(grpc.StatusCode.UNAUTHENTICATED,'SESSION_REQUIRED')
        if admin and api.USER_ROLE_ADMIN not in principal.roles:
            raise ServiceError(grpc.StatusCode.PERMISSION_DENIED,'ADMIN_REQUIRED')
        return token

    def authorize(self,request,context,token,snapshot,action):
        decision = self.call(self.rpc.CheckAccess,api.CheckAccessRequest(context=request.context,
            action=action,resource=meta.ResourceReference(resource_type='result',resource_id=snapshot.result_id,
            version=snapshot.version),resource_owner_subject_id=snapshot.owner_subject_id,access_token=token),context)
        if not decision.allowed:
            revoked = decision.reason_code=='ACCESS_REVOKED'
            raise ServiceError(grpc.StatusCode.UNAUTHENTICATED if revoked else grpc.StatusCode.PERMISSION_DENIED,
                               'SESSION_REQUIRED' if revoked else 'ACCESS_DENIED')
        now = datetime.now(UTC)
        if (not decision.HasField('expires_at') or not decision.HasField('evaluated_at')
                or decision.expires_at.ToDatetime(UTC)<=now
                or decision.evaluated_at.ToDatetime(UTC)>now+timedelta(seconds=1)
                or decision.expires_at.ToDatetime(UTC)>decision.evaluated_at.ToDatetime(UTC)+timedelta(seconds=5)):
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'AUTHORIZATION_UNAVAILABLE')

        return decision.expires_at.ToDatetime(UTC)
