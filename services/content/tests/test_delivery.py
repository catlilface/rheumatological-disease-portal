"""Wire validation, transactional delivery, and publisher recovery."""
from dataclasses import replace
import json
import os
import unittest
from unittest.mock import ANY, patch

from contracts.common.v1 import metadata_pb2 as meta
from services.content.command_auth import sign_record
from services.content.messaging import Record, decode_command, envelope_for, HEADER, WireError
from .test_workflow import command

TEST_COMMAND_KEY = bytes(range(32))

class ReadServerStartup(unittest.IsolatedAsyncioTestCase):
    async def test_grpc_requires_mtls_with_command_delivery_disabled(self):
        from services.content import main

        for env in ({}, {'CONTENT_COMMANDS_ENABLED': 'false'}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), patch.object(main, 'serve') as serve:
                await main.main()
                serve.assert_awaited_once_with('content', main.rpc.add_ContentQueryServiceServicer_to_server, ANY,
                                               private_tls=True)


def record_for(cmd, *, offset=0):
    envelope = envelope_for(cmd, 'knowledge_article')
    return sign_record(Record('dev.content.commands.v1', envelope['stream'] + ':' + envelope['entity_id'],
                  cmd.SerializeToString(deterministic=True),
                  [(HEADER, json.dumps(envelope, separators=(',', ':')).encode())], 0, offset), TEST_COMMAND_KEY)


class WireFormat(unittest.TestCase):
    def test_null_and_non_string_envelope_ids_are_untrusted_instead_of_poison_records(self):
        good = record_for(command())
        for field in ('id', 'operation_id', 'entity_id'):
            for invalid in (None, 0, True, [], {}):
                header = json.loads(good.headers[0][1])
                header[field] = invalid
                with self.subTest(field=field, value=invalid):
                    with self.assertRaises(WireError) as caught:
                        decode_command(replace(good, headers=[(HEADER, json.dumps(header).encode())]))
                    self.assertIsNone(caught.exception.command)
    def test_transport_topics_must_be_distinct_and_configuration_explicit(self):
        from services.content.transport import DeliverySettings
        self.assertFalse(DeliverySettings.from_environ({}).enabled)
        for env in ({'CONTENT_COMMANDS_ENABLED': 'wrong'},
                    {'CONTENT_COMMANDS_ENABLED': 'true', 'CONTENT_EVENT_TOPIC': 'dev.content.commands.v1'},
                    {'CONTENT_COMMANDS_ENABLED': 'true', 'KAFKA_BOOTSTRAP_SERVERS': ''}):
            with self.assertRaises(ValueError):
                DeliverySettings.from_environ(env)
    def test_broker_permanent_error_is_classified_without_losing_its_code(self):
        from confluent_kafka import KafkaError
        from services.content.outbox import KafkaPublisher, PublishFailure
        class Producer:
            def produce(self, topic, **kwargs):
                kwargs['on_delivery'](KafkaError(KafkaError.MSG_SIZE_TOO_LARGE), None)
            def flush(self, timeout): return 0
        with self.assertRaises(PublishFailure) as caught:
            KafkaPublisher(Producer())('topic', 'key', b'payload', [])
        self.assertTrue(caught.exception.permanent)
        self.assertEqual(caught.exception.code, str(KafkaError.MSG_SIZE_TOO_LARGE))
    def test_wire_header_uses_the_mis29_field_names_and_protobuf_identity(self):
        cmd = command()
        record = record_for(cmd)
        decoded, envelope = decode_command(record)
        self.assertEqual(decoded, cmd)
        self.assertEqual(set(envelope), {'id', 'operation_id', 'stream', 'entity_id', 'version', 'kind'})
        self.assertEqual(envelope['id'], cmd.metadata.command_id)
        self.assertEqual(envelope['entity_id'], cmd.metadata.command_id)
        self.assertEqual(envelope['kind'], 'command')
        self.assertEqual(envelope['version'], 1)

    def test_duplicate_headers_wrong_key_and_identity_substitution_are_rejected(self):
        cmd = command()
        good = record_for(cmd)
        bad_identity = dict(json.loads(good.headers[0][1]), operation_id=cmd.metadata.command_id)
        for record in (replace(good, headers=good.headers * 2), replace(good, key='wrong'),
                       replace(good, headers=[(HEADER, json.dumps(bad_identity).encode())])):
            with self.subTest(record=record.key), self.assertRaises(WireError):
                decode_command(record)

    def test_inconsistent_version_is_a_recoverable_protocol_rejection(self):
        cmd = command()
        good = record_for(cmd)
        header = json.loads(good.headers[0][1])
        header['version'] = 9
        with self.assertRaises(WireError) as caught:
            decode_command(replace(good, headers=[(HEADER, json.dumps(header).encode())]))
        self.assertEqual(caught.exception.code, 'ENVELOPE_MISMATCH')
        self.assertEqual(caught.exception.command, cmd)

    def test_non_integer_version_and_corrupt_payload_have_no_trusted_identity(self):
        good = record_for(command())
        header = json.loads(good.headers[0][1])
        header['version'] = True
        for record in (replace(good, value=b'not protobuf'),
                       replace(good, headers=[(HEADER, json.dumps(header).encode())])):
            with self.assertRaises(WireError) as caught:
                decode_command(record)
            self.assertIsNone(caught.exception.command)
