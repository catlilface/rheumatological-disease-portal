"""Private AI process: durable memory, mTLS gRPC and database-aware health."""
from concurrent.futures import ThreadPoolExecutor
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


def build_server(authorizer,store,tls_dir,address):
    def workflow(settings):
        graph = ExplanationGraph(OpenAIProvider(settings),settings) if settings.enabled else None
        return ChatWorkflow(PostgresStore(store.connection,settings.max_history_pairs),graph,settings)

    server = grpc.server(ThreadPoolExecutor(max_workers=8),maximum_concurrent_rpcs=32,
        options=[('grpc.max_receive_message_length',200000*4+16384)])
    rpc.add_AiServiceServicer_to_server(AiService(workflow,authorizer,store),server)
    health_pb2_grpc.add_HealthServicer_to_server(DatabaseHealth(store),server)
    root = Path(tls_dir)
    credentials = grpc.ssl_server_credentials([((root/'tls.key').read_bytes(),(root/'tls.crt').read_bytes())],
                           root_certificates=(root/'ca.crt').read_bytes(),require_client_auth=True)
    port = server.add_secure_port(address,credentials)
    return server,port


def serve(store,authorizer,stopped,*,tls_dir='/run/iam-tls',address='[::]:50051'):
    store.check()
    server,_ = build_server(authorizer,store,tls_dir,address)
    try:
        server.start()
        stopped.wait()
    finally:
        server.stop(3).wait()


def main():
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    try:
        authorizer = IAMAuthorizer(os.getenv('AI_IAM_ADDRESS','iam:50051'))
        try:
            stopped = Event()
            for sig in (signal.SIGINT,signal.SIGTERM):
                signal.signal(sig,lambda *_:stopped.set())
            serve(PostgresStore(connect_ai),authorizer,stopped)
        finally:
            authorizer.close()
    except Exception:
        raise SystemExit('AI startup failed') from None


if __name__ == '__main__':  # pragma: no cover — process entry only
    main()
