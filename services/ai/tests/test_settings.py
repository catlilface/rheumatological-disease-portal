import unittest
from services.ai.settings import Settings


class SettingsTests(unittest.TestCase):
    def test_disabled_has_safe_defaults(self):
        s = Settings.from_environ({})
        self.assertFalse(s.enabled)
        self.assertEqual(s.max_history_pairs, 10)
        self.assertNotIn('secret', repr(s))

    def test_provider_and_limits_are_configurable(self):
        s = Settings.from_environ({'AI_ENABLED':'true', 'AI_API_HOSTNAME':'http://localhost:9000/v1/',
             'AI_MODEL':'custom-model', 'AI_API_KEY':'secret', 'AI_MAX_HISTORY_PAIRS':'3',
             'AI_REQUEST_TIMEOUT_SECONDS':'2.5'})
        self.assertEqual(s.hostname, 'http://localhost:9000/v1')
        self.assertEqual(s.model, 'custom-model')
        self.assertEqual(s.timeout, 2.5)
        self.assertEqual(s.max_history_pairs, 3)
        self.assertNotIn('secret', repr(s))

    def test_invalid_settings_fail_without_secrets(self):
        base = {'AI_ENABLED':'true', 'AI_API_HOSTNAME':'https://example.test/v1',
                'AI_MODEL':'model', 'AI_API_KEY':'secret'}
        for extra in ({'AI_ENABLED':'yes'}, {'AI_API_KEY':''}, {'AI_MODEL':' '},
                      {'AI_API_HOSTNAME':'ftp://host'}, {'AI_API_HOSTNAME':'https://user:secret@host'},
                      {'AI_API_HOSTNAME':'https://host/#secret'}, {'AI_API_HOSTNAME':'https://host/?key=secret'},
                      {'AI_API_HOSTNAME':'http://'}, {'AI_MAX_HISTORY_PAIRS':'0'},
                      {'AI_MAX_HISTORY_PAIRS':'1.5'}, {'AI_MAX_CONTEXT_CHARS':'999999999'},
                      {'AI_REQUEST_TIMEOUT_SECONDS':'nan'}, {'AI_REQUEST_TIMEOUT_SECONDS':'inf'},
                      {'AI_MAX_OUTPUT_TOKENS':'-1'}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, '^Invalid AI configuration$'):
                Settings.from_environ(base | extra)

    def test_context_limit_must_fit_system_prompt_and_minimal_snapshot(self):
        with self.assertRaises(ValueError):
            Settings.from_environ({'AI_MAX_CONTEXT_CHARS':'1024'})
