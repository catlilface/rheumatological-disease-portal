from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from pathlib import Path
import os
import signal
import threading

import grpc
from google.protobuf.empty_pb2 import Empty
from grpc_health.v1 import health, health_pb2_grpc
from loguru import logger
from pg8000.exceptions import Error as DatabaseError

from contracts.grpc.v1 import iam_pb2_grpc as rpc
from .content_policy import CONTENT_TYPES, READS
from .sessions import Authority, CABINET_READS, Denied, connect_db


SERVICE_METHODS = {
    b'bff': frozenset({'CreateGuestSession', 'RegisterPatient', 'SetRole', 'WithdrawMedicalConsent', 'AcceptMedicalConsent',
                       'SignInStaff', 'RefreshTokens', 'Authenticate', 'CheckAccess', 'EndSession', 'ListAccounts', 'SetPublicationRestriction'}),
    b'screening': frozenset({'Authenticate', 'CheckAccess', 'CheckScreeningCommandAccess'}),
    b'content': frozenset({'Authenticate', 'CheckAccess', 'CheckContentCommandAccess'}),
    b'reporting': frozenset({'CheckReportCommandAccess'}),
    b'cabinet': frozenset({'Authenticate', 'CheckAccess', 'CheckCabinetCommandAccess', 'UpdateCabinetEmail'}),
    b'documents': frozenset({'CheckAccess', 'CheckReportCommandAccess', 'CheckShareOwner'}),
    b'ai': frozenset({'Authenticate', 'CheckAccess'}),
}


def authority():
    return Authority(connect_db, bytes.fromhex(Path('/run/secrets/iam-key').read_text().strip()))


def service_authorized(method):
    @wraps(method)
    def call(self, request, context):
        caller = context.auth_context().get('x509_common_name')
        identity = caller[0] if caller and len(caller) == 1 else None
        if method.__name__ not in SERVICE_METHODS.get(identity, ()):
            context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Service not authorized')
        if identity == b'documents' and method.__name__ == 'CheckAccess':
            permitted = {'result': {'getFile', 'downloadFile'},
                         'doctor_report': {'getFile', 'downloadFile', 'getOperation'},
                         'report_operation': {'getOperation'}}
            if (request.action not in permitted.get(request.resource.resource_type, ())
                    or (request.resource.resource_type == 'result' and request.resource.version < 1)):
                context.abort(
                    grpc.StatusCode.PERMISSION_DENIED,
                    'Service not authorized',
                )
        if identity == b'screening' and method.__name__ == 'CheckAccess':
            reads = {'cabinet': {'listScreeningResults'}, 'screening': {'getScreening', 'getLatestResult'},
                     'result': {'getExactResult'}, 'operation': {'getOperation'}, 'survey_publication': {'getOperation'}}
            if (request.action not in reads.get(request.resource.resource_type, ()) or
                    (request.resource.resource_type == 'result' and request.resource.version < 1)):
                context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Service not authorized')
        if identity == b'cabinet' and method.__name__ == 'CheckAccess':
            if not ((request.resource.resource_type == 'cabinet' and request.action in CABINET_READS)
                    or (request.resource.resource_type == 'cabinet_operation' and request.action == 'getOperation')):
                context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Service not authorized')
        if identity == b'content' and method.__name__ == 'CheckAccess':
            if request.resource.resource_type not in CONTENT_TYPES or request.action not in READS | {'getOperation', 'listModerationCases', 'listReviewQueue', 'listAuthorContent', 'stageSiteFile'}:
                context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Service not authorized')
        if identity == b'ai' and method.__name__ == 'CheckAccess':
            if (request.resource.resource_type != 'result' or request.resource.version < 1
                    or request.action not in ('getExplanation', 'requestExplanation')):
                context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Service not authorized')
        try:
            if method.__name__ in ('CheckAccess', 'CheckReportCommandAccess'):
                return method(self, request, audience=identity.decode('ascii'))
            return method(self, request)
        except Denied as error:
            context.abort(error.status, error.reason)
        except (DatabaseError, OSError):
            # Driver errors may include statement parameters. Do not log them.
            logger.error('IAM database unavailable: {}', method.__name__)
            context.abort(grpc.StatusCode.UNAVAILABLE, 'AUTHORIZATION_UNAVAILABLE')
    return call


class IAM(rpc.IamServiceServicer):
    def __init__(self, sessions):
        self.sessions = sessions

    @service_authorized
    def CreateGuestSession(self, req):
        return self.sessions.guest(req.request_id, req.access_token)

    @service_authorized
    def RegisterPatient(self, req):
        return self.sessions.register(req)

    @service_authorized
    def ListAccounts(self, req):
        return self.sessions.list_accounts(req)

    @service_authorized
    def SetRole(self, req):
        self.sessions.set_role(req)
        return Empty()

    @service_authorized
    def AcceptMedicalConsent(self, req):
        self.sessions.accept_consent(req.access_token, req.consent_version)
        return Empty()

    @service_authorized
    def SetPublicationRestriction(self, req):
        return self.sessions.set_publication_restriction(req)

    @service_authorized
    def WithdrawMedicalConsent(self, req):
        self.sessions.withdraw_consent(req.access_token)
        return Empty()

    @service_authorized
    def SignInStaff(self, req):
        return self.sessions.sign_in(req.email, req.password)

    @service_authorized
    def RefreshTokens(self, req):
        return self.sessions.rotate(req.refresh_token)

    @service_authorized
    def Authenticate(self, req):
        return self.sessions.authenticate(req.access_token)

    @service_authorized
    def EndSession(self, req):
        self.sessions.end(req.access_token)
        return Empty()

    @service_authorized
    def CheckAccess(self, req, *, audience='bff'):
        return self.sessions.check(req, audience=audience)

    @service_authorized
    def UpdateCabinetEmail(self, req):
        return self.sessions.update_cabinet_email(req)

    @service_authorized
    def CheckCabinetCommandAccess(self, req):
        return self.sessions.check_cabinet_command(req)

    @service_authorized
    def CheckScreeningCommandAccess(self, req):
        return self.sessions.check_command(req, audience='screening')

    @service_authorized
    def CheckReportCommandAccess(self, req, *, audience):
        return self.sessions.check_command(req, audience=audience)

    @service_authorized
    def CheckShareOwner(self, req):
        return self.sessions.check_share_owner(req)

    @service_authorized
    def CheckContentCommandAccess(self, req):
        return self.sessions.check_content_command(req)


def main():
    tls = Path('/run/iam-tls')
    creds = grpc.ssl_server_credentials([((tls/'tls.key').read_bytes(), (tls/'tls.crt').read_bytes())],
                                        root_certificates=(tls/'ca.crt').read_bytes(), require_client_auth=True)
    sessions = authority()
    sessions.bootstrap(os.getenv('IAM_ADMIN_EMAIL', ''), os.getenv('IAM_ADMIN_PASSWORD', ''))
    with sessions.transaction() as cur:
        cur.execute('SELECT token_hash FROM session_refresh_tokens LIMIT 0')
    server = grpc.server(ThreadPoolExecutor(max_workers=8), maximum_concurrent_rpcs=32,
                         options=[('grpc.max_receive_message_length', 16384)])
    rpc.add_IamServiceServicer_to_server(IAM(sessions), server)
    health_pb2_grpc.add_HealthServicer_to_server(health.HealthServicer(), server)
    server.add_secure_port('[::]:50051', creds)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    server.start()
    stop.wait()
    server.stop(3).wait()


if __name__ == '__main__':
    main()
