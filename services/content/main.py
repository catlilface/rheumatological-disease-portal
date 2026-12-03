import asyncio
import os
from threading import Event

from contracts.grpc.v1 import content_pb2_grpc as rpc
from runtime import serve
from .query_service import Content
from .queries import ContentQueries
from .public_cache import PublicCache


async def main():
    from .transport import CommandAuthorizer, ContentTransport, DeliverySettings
    from .postgres_store import PostgresContentStore, connect_content
    settings = DeliverySettings.from_environ(os.environ)
    store = PostgresContentStore(connect_content)
    host = os.getenv('CONTENT_PUBLIC_CACHE_HOST')
    queries = ContentQueries(store, PublicCache(host) if host else None)
    if not settings.enabled:
        await serve('content', rpc.add_ContentQueryServiceServicer_to_server,
                    Content(queries, None), private_tls=True)
        return
    authorizer = CommandAuthorizer(os.getenv('CONTENT_IAM_ADDRESS', 'iam:50051'))
    transport = ContentTransport(store, authorizer, settings)
    stopped = Event()
    async def server():
        try:
            await serve('content', rpc.add_ContentQueryServiceServicer_to_server, Content(queries, authorizer), private_tls=True)
        finally:
            stopped.set()
    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(server())
            tasks.create_task(asyncio.to_thread(transport.consume, stopped))
            tasks.create_task(asyncio.to_thread(transport.publish, stopped))
    finally:
        stopped.set()
        authorizer.close()


if __name__ == '__main__':
    asyncio.run(main())
