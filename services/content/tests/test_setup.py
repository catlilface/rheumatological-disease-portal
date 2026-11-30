"""Operator setup must preserve credentials across repeated local runs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from infra.content_setup import operators, SetupError


class Setup(unittest.TestCase):
    def test_requested_operator_accounts_have_distinct_random_persistent_passwords(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            first = operators(path)
            self.assertEqual(first['admin']['email'], 'admin@mis.local')
            self.assertEqual(first['editor']['email'], 'editor@mis.local')
            self.assertGreaterEqual(len(first['admin']['password']), 32)
            self.assertNotEqual(first['admin']['password'], first['editor']['password'])
            self.assertEqual(operators(path), first)

    def test_invalid_existing_credentials_are_never_regenerated(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            original = '{"do":"not replace"}'
            path.write_text(original, encoding='utf-8')
            with self.assertRaises(SetupError): operators(path)
            self.assertEqual(path.read_text(encoding='utf-8'), original)
