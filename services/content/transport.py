"""Content Kafka workers and the authenticated IAM execution boundary."""
from dataclasses import dataclass
import math
from pathlib import Path

import grpc
from loguru import logger
from contracts.grpc.v1 import iam_pb2_grpc as iam_rpc

from .command_auth import load_command_key
from .messaging import ContentConsumer, consume_one, valid_topic
from .outbox import KafkaPublisher, OutboxPublisher
from .workflow import ContentWorkflow


@dataclass(frozen=True, slots=True)
class DeliverySettings:
    enabled: bool = False
    brokers: str = 'kafka:19092'
    command_topic: str = 'dev.content.commands.v1'
    event_topic: str = 'dev.content.events.v1'
    dead_topic: str = 'dev.content.dead.v1'
    group: str = 'content-v1'
    retry_delay: float = .5
    command_key_file: str = '/run/command-auth/key'

    @classmethod
    def from_environ(cls, env):
        raw = env.get('CONTENT_COMMANDS_ENABLED', 'false').lower()
        if raw not in ('true', 'false', '1', '0'):
            raise ValueError('Invalid CONTENT_COMMANDS_ENABLED')
        settings = cls(raw in ('true', '1'), env.get('KAFKA_BOOTSTRAP_SERVERS', 'kafka:19092'),
                       env.get('CONTENT_COMMAND_TOPIC', 'dev.content.commands.v1'),
                       env.get('CONTENT_EVENT_TOPIC', 'dev.content.events.v1'),
                       env.get('CONTENT_DEAD_TOPIC', 'dev.content.dead.v1'),
                       env.get('CONTENT_GROUP', 'content-v1'), float(env.get('CONTENT_RETRY_DELAY', '.5')),
                       env.get('CONTENT_COMMAND_KEY_FILE', '/run/command-auth/key'))
        if (not isinstance(settings.brokers, str) or not settings.brokers.strip() or not settings.group
                or not all(valid_topic(t) for t in (settings.command_topic, settings.event_topic, settings.dead_topic))
                or len({settings.command_topic, settings.event_topic, settings.dead_topic}) != 3
                or not settings.command_key_file.strip()
                or not math.isfinite(settings.retry_delay) or settings.retry_delay <= 0):
            raise ValueError('Invalid Content delivery settings')
        return settings


class CommandAuthorizer:
    def __init__(self, address='iam:50051', tls_dir='/run/iam-tls', *, timeout=5):
        root = Path(tls_dir)
        credentials = grpc.ssl_channel_credentials(root_certificates=(root / 'ca.crt').read_bytes(),
                                                   private_key=(root / 'tls.key').read_bytes(),
                                                   certificate_chain=(root / 'tls.crt').read_bytes())
        self.channel = grpc.secure_channel(address, credentials)
        self.rpc, self.timeout = iam_rpc.IamServiceStub(self.channel), timeout

    def __call__(self, request):
        return self.rpc.CheckContentCommandAccess(request, timeout=self.timeout)

    def close(self):
        self.channel.close()


class ContentTransport:
    def __init__(self, store, authorize, settings):
        self.store, self.settings = store, settings
        command_key = load_command_key(settings.command_key_file)
        self.handler = ContentConsumer(store, ContentWorkflow(store, authorize), command_key=command_key,
                                       topic=settings.command_topic)

    def consume(self, stopped):
        from confluent_kafka import Consumer
        while not stopped.is_set():
            client = None
            try:
                client = Consumer({'bootstrap.servers': self.settings.brokers, 'group.id': self.settings.group,
                                   'enable.auto.commit': False, 'enable.auto.offset.store': False,
                                   'auto.offset.reset': 'earliest', 'log_level': 0})
                client.subscribe([self.settings.command_topic])
                while not stopped.is_set():
                    consume_one(client, self.handler)
            except Exception:
                # Retry the uncommitted record in a new group session. Do not
                # log raw exceptions: a DB driver error can contain parameters.
                logger.warning('Content consumer will retry an uncommitted message')
            finally:
                if client is not None:
                    client.close()
            stopped.wait(self.settings.retry_delay)

    def publish(self, stopped):
        from confluent_kafka import Producer
        producer = Producer({'bootstrap.servers': self.settings.brokers, 'enable.idempotence': True,
                             'partitioner': 'murmur2_random', 'message.timeout.ms': 10000, 'log_level': 0})
        publisher = OutboxPublisher(self.store, KafkaPublisher(producer), topic=self.settings.event_topic,
                                    dead_topic=self.settings.dead_topic)
        try:
            while not stopped.is_set():
                try:
                    handled = publisher.publish_one()
                except Exception:
                    logger.warning('Content publisher will retry a pending outbox record')
                    handled = False
                if not handled:
                    stopped.wait(self.settings.retry_delay)
        finally:
            producer.flush(3)
