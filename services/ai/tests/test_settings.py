from dataclasses import replace
import unittest
from contracts.grpc.v1 import ai_pb2 as api
from services.ai.settings import Settings


class SettingsTests(unittest.TestCase):
    def test_public_view_is_write_only(self):
        stored = Settings(hostname='https://host/v1',api_key='test-only')
        self.assertNotIn('test-only',repr(stored))
        self.assertNotIn('test-only',str(stored.public()))
        self.assertTrue(stored.public().has_api_key)
        req = api.UpdateAISettingsRequest(settings=stored.public())
        req.settings.has_api_key = False
        previous = stored.public()
        self.assertTrue(Settings.from_update(req,previous).public(has_api_key=True).has_api_key)
        req.settings.hostname += '/'
        self.assertEqual(Settings.from_update(req,previous).hostname,stored.hostname)
        req.settings.hostname += 'new'
        with self.assertRaises(ValueError):
            Settings.from_update(req,previous)
        req.api_key = 'replacement'
        self.assertEqual(Settings.from_update(req,previous).api_key,'replacement')
        req.api_key = ''
        self.assertFalse(Settings.from_update(req,previous).public().has_api_key)

    def test_encryption_secret_format(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from services.ai.store import encryption_secret
        with TemporaryDirectory() as folder:
            path = Path(folder)/'secret'
            path.write_text('ab'*32+'\n')
            self.assertEqual(encryption_secret(path),'ab'*32)
            path.write_text('invalid-marker')
            with self.assertRaisesRegex(RuntimeError,'^Invalid AI settings encryption secret$'):
                encryption_secret(path)

    def test_invalid_settings_fail_without_input(self):
        base = Settings(True,'https://host/v1','model','test-only')
        for extra in ({'hostname':''},{'model':' '},{'api_key':''},{'hostname':'https://host:99999'},
                      {'hostname':'ftp://host'},{'hostname':'https://user:test-only@host'},
                      {'hostname':'https://host/#'},{'hostname':'https://host/?secret'},
                      {'hostname':'http://'}, {'hostname':'https://host\\evil'}, {'model':'bad\nmodel'},
                      {'api_key':'bad\nkey'}, {'max_output_tokens':0},{'max_history_pairs':101},
                      {'max_context_chars':1024},{'timeout':float('nan')},{'timeout':301}):
            with self.subTest(fields=list(extra)),self.assertRaisesRegex(ValueError,'^Invalid AI configuration$'):
                replace(base,**extra).validated()
        with self.assertRaises(ValueError):
            replace(base,enabled=False,hostname='https://user:pass@host').validated()
