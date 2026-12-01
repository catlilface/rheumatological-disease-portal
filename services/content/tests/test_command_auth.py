"""Command authenticity is independent of disclosed actor/session identifiers."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from contracts.commands.v1.content_pb2 import ContentCommand
from services.content.command_auth import COMMAND_SIGNATURE_HEADER, load_command_key, sign_record, verify_record
from services.content.messaging import HEADER, Record, ContentConsumer
from services.content.transport import ContentTransport, DeliverySettings
from .test_delivery import record_for, TEST_COMMAND_KEY
from .test_workflow import command


class CommandAuthentication(unittest.TestCase):
    def test_signature_matches_cross_language_protocol_vector(self):
        raw = Record('dev.content.commands.v1', 'knowledge_article:fixture', b'\x00\x01\xff',
                     [(HEADER, b'{"id":"test"}')], 0, 0)
        signed = sign_record(raw, TEST_COMMAND_KEY)
        signature = dict(signed.headers)[COMMAND_SIGNATURE_HEADER]
        self.assertEqual(signature.hex(), '648ee5063cec37fca793f37b83c7d8cbd7e311eec19b610e2eb82624765657b7')
        self.assertTrue(verify_record(signed, TEST_COMMAND_KEY))

    def test_signature_binds_topic_key_body_and_delivery_metadata(self):
        good = record_for(command())
        metadata, signature = good.headers
        for bad in (replace(good, topic='dev.other.commands.v1'), replace(good, key=good.key + 'x'),
                    replace(good, value=good.value + b'\x78\x01'),
                    replace(good, headers=[(HEADER, metadata[1] + b' '), signature])):
            with self.subTest(topic=bad.topic, key=bad.key, value_size=len(bad.value)):
                self.assertFalse(verify_record(bad, TEST_COMMAND_KEY))

    def test_actor_session_ids_timestamps_and_privileged_payload_cannot_be_substituted(self):
        good = record_for(command())
        for field in ('actor', 'session', 'issued_at', 'operation', 'command', 'payload'):
            cmd = ContentCommand.FromString(good.value)
            if field == 'actor':
                cmd.metadata.actor.subject_id = cmd.metadata.command_id
            elif field == 'session':
                cmd.metadata.actor.session_id = cmd.metadata.operation_id
            elif field == 'issued_at':
                cmd.metadata.issued_at.seconds += 1
            elif field == 'operation':
                cmd.metadata.operation_id = cmd.metadata.command_id
            elif field == 'command':
                cmd.metadata.command_id = cmd.metadata.operation_id
            else:
                cmd.delete.expected_article.article_id = cmd.metadata.command_id
                cmd.delete.expected_article.version = 1
            with self.subTest(field=field):
                self.assertFalse(verify_record(replace(good, value=cmd.SerializeToString()), TEST_COMMAND_KEY))

    def test_missing_duplicate_malformed_or_wrong_key_signatures_fail_closed(self):
        good = record_for(command())
        metadata, signature = good.headers
        for headers in ([metadata], [metadata, signature, signature], [metadata, metadata, signature],
                        [metadata, (COMMAND_SIGNATURE_HEADER, None)],
                        [metadata, (COMMAND_SIGNATURE_HEADER, b'x' * 31)],
                        [metadata, (COMMAND_SIGNATURE_HEADER, b'x' * 32)]):
            with self.subTest(headers_count=len(headers)):
                self.assertFalse(verify_record(replace(good, headers=headers), TEST_COMMAND_KEY))
        self.assertFalse(verify_record(good, b'x' * 32))

    def test_key_file_is_required_validated_and_not_exposed_in_errors(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'key'
            with self.assertRaises(ValueError):
                load_command_key(path)
            for value in ('', 'secret-value', '00' * 31, '00' * 33, 'gg' * 32, '\xff' * 64):
                path.write_bytes(value.encode('utf-8'))
                with self.subTest(size=len(value)), self.assertRaises(ValueError) as caught:
                    load_command_key(path)
                if value:
                    self.assertNotIn(value, str(caught.exception))
            path.write_text(TEST_COMMAND_KEY.hex() + '\n', encoding='ascii')
            self.assertEqual(load_command_key(path), TEST_COMMAND_KEY)

    def test_consumer_and_worker_cannot_start_without_an_authentication_key(self):
        for key in (None, b'', b'x' * 31, b'x' * 33):
            with self.subTest(size=len(key) if key else 0), self.assertRaises(ValueError):
                ContentConsumer(None, None, command_key=key)
        with TemporaryDirectory() as temporary, self.assertRaises(ValueError):
            ContentTransport(None, None, DeliverySettings(enabled=True, command_key_file=str(Path(temporary) / 'missing')))
