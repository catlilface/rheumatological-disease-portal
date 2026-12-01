"""Operator setup must preserve credentials across repeated local runs."""
import json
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

    def test_existing_admin_can_be_supplied_without_replacing_editor(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            first = operators(path)
            admin = {'email': 'existing@example.test', 'password': 'existing-password'}
            updated = operators(path, admin=admin)
            self.assertEqual(updated['admin'], admin)
            self.assertEqual(updated['editor'], first['editor'])
            self.assertEqual(operators(path), updated)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_existing_admin_is_saved_on_first_setup(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            admin = {'email': 'existing@example.test', 'password': 'existing-password'}
            data = operators(path, admin=admin)
            self.assertEqual(data['admin'], admin)
            self.assertEqual(operators(path), data)

    def test_invalid_admin_override_does_not_change_credentials(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            first = operators(path)
            original = path.read_bytes()
            for admin in ({'email': 'existing@example.test', 'password': 'short'},
                          {'email': first['editor']['email'], 'password': 'existing-password'}):
                with self.subTest(admin=admin), self.assertRaises(SetupError):
                    operators(path, admin=admin)
                self.assertEqual(path.read_bytes(), original)

    def test_iam_password_length_is_accepted_in_existing_file(self):
        with TemporaryDirectory(prefix='mis34-operators-') as temporary:
            path = Path(temporary) / 'operators.json'
            data = operators(path)
            data['admin'] = {'email': 'existing@example.test', 'password': 'twelve-chars'}
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertEqual(operators(path), data)
