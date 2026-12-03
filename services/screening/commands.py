"""Private Kafka ingress. Never use an actor ID as proof of producer identity."""
import asyncio
import hmac
import os
from datetime import UTC, datetime
from pathlib import Path

import grpc
from confluent_kafka import Consumer, KafkaError, KafkaException
from google.protobuf.message import DecodeError
from contracts.commands.v1.screening_pb2 import ScreeningCommand
from contracts.grpc.v1 import iam_pb2, iam_pb2_grpc
from .identity import tls_credentials
from .workflow import InvalidCommand

TOPIC = 'dev.screening.commands.v1'
ACTIONS = {'start': 'startScreening', 'save_answer': 'saveAnswer', 'continue_after_red_flag': 'continueAfterRedFlag',
           'complete': 'completeScreening', 'abandon': 'abandonScreening', 'publish_survey': 'publishSurvey'}


def verified(record, key):
    headers = record.headers() or ()
    metadata = [v for k, v in headers if k == 'mis-delivery']
    signatures = [v for k, v in headers if k == 'mis-screening-signature']
    if len(key) != 32 or record.topic() != TOPIC or len(metadata) != 1 or len(signatures) != 1:
        return False
    digest = hmac.new(key, b'rheuma.screening-command.v1\0', 'sha256')
    for value in (TOPIC.encode(), record.key(), record.value(), metadata[0]):
        if not isinstance(value, bytes):
            return False
        digest.update(len(value).to_bytes(8, 'big'))
        digest.update(value)
    return isinstance(signatures[0], bytes) and hmac.compare_digest(digest.digest(), signatures[0])


def authorize(stub, command, owner):
    action = command.WhichOneof('payload')
    info = command.metadata
    req = iam_pb2.CheckScreeningCommandAccessRequest(action=ACTIONS[action], command_id=info.command_id,
        issued_at=info.issued_at, operation_id=info.operation_id, resource_owner_subject_id=owner)
    req.context.actor.CopyFrom(info.actor)
    if action == 'publish_survey':
        req.resource.resource_type, req.resource.resource_id = 'survey_publication', info.operation_id
    else:
        req.resource.resource_type = 'subject' if action == 'start' else 'screening'
        req.resource.resource_id = info.actor.subject_id if action == 'start' else getattr(command, action).session_id
    try:
        decision = stub.CheckScreeningCommandAccess(req, timeout=3)
    except grpc.RpcError as error:
        if error.code() == grpc.StatusCode.INVALID_ARGUMENT:
            return False
        raise
    return decision.allowed and decision.expires_at.ToDatetime(UTC) > datetime.now(UTC)


async def consume(workflow):
    key = bytes.fromhex(Path('/run/screening-command-auth/key').read_text('ascii').strip())
    if len(key) != 32:
        raise ValueError('Invalid Screening command authentication key')
    consumer = Consumer({'bootstrap.servers': os.environ['KAFKA_BOOTSTRAP_SERVERS'], 'group.id': 'screening-owner-v1',
                         'enable.auto.commit': False, 'auto.offset.reset': 'earliest', 'allow.auto.create.topics': True})
    with grpc.secure_channel('iam:50051', tls_credentials()) as channel:
        stub = iam_pb2_grpc.IamServiceStub(channel)
        consumer.subscribe([TOPIC])
        try:
            while True:
                record = await asyncio.to_thread(consumer.poll, 0.3)
                if record is None:
                    continue
                if record.error():
                    # On a fresh broker the topic may not exist until the BFF's
                    # first produce. Keep serving empty-catalog reads meanwhile.
                    if record.error().code() == KafkaError.UNKNOWN_TOPIC_OR_PART:
                        continue
                    raise KafkaException(record.error())
                if verified(record, key):
                    try:
                        command = ScreeningCommand.FromString(record.value())
                        await asyncio.to_thread(workflow.execute, command, authorize=lambda c, o: authorize(stub, c, o))
                    except (DecodeError, InvalidCommand):
                        pass  # No trustworthy operation to record. Never log the body.
                    except Exception:
                        # Database exceptions can include medical payloads. Leave the
                        # offset uncommitted; the supervisor restarts the consumer.
                        raise RuntimeError('Screening command execution unavailable') from None
                await asyncio.to_thread(consumer.commit, message=record, asynchronous=False)
        finally:
            await asyncio.to_thread(consumer.close)
