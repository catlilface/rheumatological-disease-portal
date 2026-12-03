"""The Content wire boundary: MIS-29 envelope plus typed Protobuf command."""
from dataclasses import dataclass
import json
import re

from google.protobuf.message import DecodeError
from contracts.commands.v1.content_pb2 import ContentCommand

from .command_auth import DELIVERY_HEADER, validate_key, verify_record
from .workflow import uuid7_string

HEADER = DELIVERY_HEADER
TYPES = frozenset({'knowledge_article', 'doctor_route'})
TOPIC = re.compile(r'[A-Za-z0-9._-]{1,249}\Z')


@dataclass(frozen=True, slots=True)
class Record:
    topic: str
    key: str
    value: bytes
    headers: list[tuple[str, bytes]]
    partition: int
    offset: int

    @classmethod
    def from_message(cls, message):
        try:
            key = (message.key() or b'').decode('utf-8')
        except UnicodeDecodeError:
            key = ''
        return cls(message.topic(), key, message.value() or b'', message.headers() or [],
                   message.partition(), message.offset())


class WireError(ValueError):
    def __init__(self, code='INVALID_MESSAGE', command=None):
        self.code, self.command = code, command
        super().__init__(code)


def valid_topic(value):
    return isinstance(value, str) and bool(TOPIC.fullmatch(value)) and value not in ('.', '..')


def envelope_for(command: ContentCommand, entity_type: str) -> dict:
    action = command.WhichOneof('payload')
    if action == 'create':
        mid, version = command.create.material_id or command.metadata.command_id, 1
    elif action in ('community', 'site_change'):
        mid, version = command.metadata.command_id, 1
    elif action:
        reference = getattr(command, action).expected_article
        mid, version = reference.article_id, reference.version + 1
    else:
        mid, version = command.metadata.command_id, 1
    return dict(id=command.metadata.command_id, operation_id=command.metadata.operation_id,
                stream=entity_type, entity_id=mid, version=version, kind='command')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def decode_command(record: Record):
    headers = [value for key, value in record.headers if key == HEADER]
    try:
        if len(headers) != 1:
            raise ValueError
        envelope = json.loads(headers[0].decode('utf-8'), object_pairs_hook=_unique_object)
        if not isinstance(envelope, dict):
            raise ValueError
        if (not all(uuid7_string(envelope.get(key, '')) for key in ('id', 'operation_id', 'entity_id'))
                or type(envelope.get('version')) is not int or not 1 <= envelope['version'] <= (1 << 63) - 1
                or not isinstance(envelope.get('stream'), str) or not isinstance(envelope.get('kind'), str)):
            raise ValueError
        command = ContentCommand.FromString(record.value)
    except (ValueError, UnicodeError, AttributeError, DecodeError):
        raise WireError() from None
    info = command.metadata
    if (not all(uuid7_string(value) for value in (info.command_id, info.operation_id,
                                                 info.actor.subject_id, info.actor.session_id,
                                                 info.correlation_id or info.operation_id))
            or envelope['id'] != info.command_id or envelope['operation_id'] != info.operation_id):
        raise WireError()
    streams = {'community': {'community'}, 'site_change': {'site_settings'}}.get(command.WhichOneof('payload'), TYPES)
    if (envelope['stream'] not in streams or envelope['kind'] != 'command'
            or record.key != envelope['stream'] + ':' + envelope['entity_id']
            or envelope != {**envelope, **envelope_for(command, envelope['stream'])}):
        # Identity is recoverable only after envelope IDs agree with typed IDs.
        raise WireError('ENVELOPE_MISMATCH', command)
    return command, envelope


class ContentConsumer:
    def __init__(self, store, workflow, *, command_key, topic='dev.content.commands.v1'):
        if not valid_topic(topic):
            raise ValueError('Invalid Content command topic')
        self.store, self.workflow, self.topic = store, workflow, topic
        self.command_key = validate_key(command_key)

    @staticmethod
    def _dead_letter(tx, record, code, operation_id=None):
        tx.cursor.execute('''INSERT INTO content_dead_letters
            (source_topic,source_partition,source_offset,code,operation_id) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT(source_topic,source_partition,source_offset) DO NOTHING''',
                          (record.topic, record.partition, record.offset, code, operation_id))

    def handle(self, record: Record):
        from contracts.common.v1 import metadata_pb2 as meta
        from .workflow import InvalidCommand
        if not valid_topic(record.topic) or record.partition < 0 or record.offset < 0:
            raise ValueError('Invalid Kafka source coordinates')
        command, envelope, code = None, None, None
        try:
            if record.topic != self.topic:
                raise WireError('UNEXPECTED_TOPIC')
            if not verify_record(record, self.command_key):
                # Never recover operation/actor IDs from unauthenticated bytes:
                # a forgery must not reserve IDs or poison a legitimate outcome.
                raise WireError('UNAUTHENTICATED_COMMAND')
            command, envelope = decode_command(record)
        except WireError as error:
            command, code = error.command, error.code
        try:
            return self._persist(record, command, envelope, code)
        except InvalidCommand:
            return self._persist(record, None, None, 'INVALID_MESSAGE')
        except RuntimeError:
            # Domain/store invariant failure is terminal only after the failed
            # transaction has rolled back. Transient IAM/DB/network errors are
            # different exception types and propagate without offset commit.
            return self._persist(record, command, None, 'COMMAND_FAILED', failed=True)

    def _persist(self, record, command, envelope, code, *, failed=False):
        from contracts.common.v1 import metadata_pb2 as meta
        with self.store.transaction() as tx:
            result = None
            if command is not None and command.WhichOneof('payload') == 'community':
                from .community import execute
                return execute(tx, command, self.workflow.authorize, code)
            if command is not None:
                result = self.workflow.execute_in_transaction(
                    tx, command, rejection_code=code, failed=failed,
                    entity_type=envelope['stream'] if envelope else None)
            if code or (result is not None and result.state in (meta.OPERATION_STATE_REJECTED, meta.OPERATION_STATE_FAILED)):
                self._dead_letter(tx, record, code or result.error.code,
                                  command.metadata.operation_id if command else None)
            return result


def consume_one(client, handler: ContentConsumer, timeout=1):
    message = client.poll(timeout)
    if message is None:
        return False
    if message.error():
        from confluent_kafka import KafkaException
        raise KafkaException(message.error())
    handler.handle(Record.from_message(message))
    client.commit(message=message, asynchronous=False)
    return True
