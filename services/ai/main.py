"""Private AI process: durable memory, mTLS gRPC and database-aware health."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
import logging
from pathlib import Path
import signal
from threading import Event
import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from contracts.grpc.v1 import ai_pb2_grpc as rpc
from .auth import IAMAuthorizer
from .graph import ExplanationGraph
from .provider import OpenAIProvider
from .rpc import AiService
from .settings import Settings
from .store import PostgresStore, connect_ai
from .workflow import ChatWorkflow


class DatabaseHealth(health.HealthServicer):
    def __init__(self,store):
        super().__init__()
        self.store = store

    def Check(self,request,context):
        if request.service not in ('','rheuma.ai.grpc.v1.AiService'):
            return health_pb2.HealthCheckResponse(status=health_pb2.HealthCheckResponse.SERVICE_UNKNOWN)
        try:
            self.store.check()
            status = health_pb2.HealthCheckResponse.SERVING
        except Exception:
            status = health_pb2.HealthCheckResponse.NOT_SERVING
        return health_pb2.HealthCheckResponse(status=status)


def build_server(settings,workflow,authorizer,store,tls_dir,address):
    server = grpc.server(ThreadPoolExecutor(max_workers=8),maximum_concurrent_rpcs=32,
        options=[('grpc.max_receive_message_length',settings.max_context_chars*4+16384)])
    rpc.add_AiServiceServicer_to_server(AiService(workflow,authorizer,settings),server)
    health_pb2_grpc.add_HealthServicer_to_server(DatabaseHealth(store),server)
    root = Path(tls_dir)
    credentials = grpc.ssl_server_credentials([((root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())],
                           root_certificates=(root/'ca.crt').read_bytes(),require_client_auth=True)
    port = server.add_secure_port(address,credentials)
    return server,port


def serve(settings,store,authorizer,stopped,*,tls_dir='/run/iam-tls',address='[::]:50051'):
    store.check()
    with ExitStack() as stack:
        provider = stack.enter_context(OpenAIProvider(settings)) if settings.enabled else None
        graph = ExplanationGraph(provider,settings) if provider else None
        workflow = ChatWorkflow(store,graph,settings)
        server,_ = build_server(settings,workflow,authorizer,store,tls_dir,address)
        try:
            server.start()
            stopped.wait()
        finally:
            server.stop(3).wait()


def main():
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    try:
        settings = Settings.from_environ(os.environ)
        authorizer = IAMAuthorizer(os.getenv('AI_IAM_ADDRESS','iam:50051'))
        try:
            stopped = Event()
            for sig in (signal.SIGINT,signal.SIGTERM):
                signal.signal(sig,lambda *_:stopped.set())
            serve(settings,PostgresStore(connect_ai,settings.max_history_pairs),authorizer,stopped)
        finally:
            authorizer.close()
    except Exception:
        raise SystemExit('AI startup failed') from None


if __name__ == '__main__':  # pragma: no cover — process entry only
    main()
