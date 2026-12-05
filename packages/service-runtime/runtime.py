"""Transport support only. Domain responses are defined by the owning service."""
import asyncio
import os
from pathlib import Path
import signal
from uuid import uuid4

import grpc
from grpc_health.v1 import health, health_pb2_grpc
from loguru import logger

from database import check_database


def reply(response=None, *, error=None, summary=''):
    """Static gRPC outcome. Log types and status, never payloads or credentials."""
    async def handle(self, request, context):
        call = uuid4().hex
        method = request.DESCRIPTOR.full_name
        logger.info('grpc.received call={} request={}', call, method)
        if error is not None:
            logger.info('grpc.response call={} request={} status={}', call, method, error.name)
            await context.abort(error, 'Static development response')
        logger.info('grpc.response call={} request={} status=OK response={} result={}',
                    call, method, response.DESCRIPTOR.full_name, summary)
        return response
    return handle


async def serve(name, register, handlers, *, private_tls=False):
    if 'PGHOST' in os.environ:  # Compose and Kubernetes verify owner migrations.
        check_database(name)
    server = grpc.aio.server()
    register(handlers, server)
    health_pb2_grpc.add_HealthServicer_to_server(health.aio.HealthServicer(), server)
    if private_tls:
        tls = Path('/run/iam-tls')
        creds = grpc.ssl_server_credentials([((tls/'tls.key').read_bytes(), (tls/'tls.crt').read_bytes())], root_certificates=(tls/'ca.crt').read_bytes(), require_client_auth=True)
        server.add_secure_port('[::]:50051', creds)
    else:
        server.add_insecure_port('[::]:50051')
    stopped = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stopped.set)

    try:
        await server.start()
        await stopped.wait()
    finally:
        await server.stop(3)
