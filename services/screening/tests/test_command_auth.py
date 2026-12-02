import unittest
from unittest.mock import Mock
from services.screening.commands import TOPIC, verified


class CommandAuthenticationTests(unittest.TestCase):
    def test_requires_matching_screening_signature_before_processing(self):
        key = bytes(range(32))
        record = Mock()
        record.topic.return_value = TOPIC
        record.key.return_value = b'screening_session:test'
        record.value.return_value = b'payload'
        # Same fixed protocol vector as the Go BFF producer test.
        mac = bytes.fromhex('d631bcee6a23692e22fa539c3b0324a40dfe4fc31430807d46fbbb87bbf1f159')
        delivery, signature = ('mis-delivery', b'header'), ('mis-screening-signature', mac)
        record.headers.return_value = [delivery, signature]
        self.assertTrue(verified(record, key))
        self.assertFalse(verified(record, bytes(32)))
        for headers in ([signature], [delivery], [delivery, signature, signature],
                        [delivery, delivery, signature], [('mis-delivery', b'other'), signature]):
            record.headers.return_value = headers
            self.assertFalse(verified(record, key))
