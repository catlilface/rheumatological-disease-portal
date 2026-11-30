import asyncio
import os
from threading import Event

from contracts.grpc.v1 import content_pb2_grpc as rpc
from runtime import serve
from .query_service import Content
from .queries import ContentQueries


async def main():
    from .transport import CommandAuthorizer, ContentTransport, DeliverySettings
    from .postgres_store import PostgresContentStore, connect_content
    settings = DeliverySettings.from_environ(os.environ)
    store = PostgresContentStore(connect_content)
    if not settings.enabled:
        await serve('content', rpc.add_ContentQueryServiceServicer_to_server,
                    Content(ContentQueries(store), None), private_tls=True)
        return
    authorizer = CommandAuthorizer(os.getenv('CONTENT_IAM_ADDRESS', 'iam:50051'))
    transport = ContentTransport(store, authorizer, settings)
    stopped = Event()
    async def server():
        try:
            await serve('content', rpc.add_ContentQueryServiceServicer_to_server, Content(ContentQueries(store), authorizer), private_tls=True)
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
