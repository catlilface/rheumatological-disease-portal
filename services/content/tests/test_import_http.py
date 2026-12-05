"""Import HTTP boundary must keep credentials on the configured origin."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid7

from services.content.import_materials import HttpAPI, ImportFailure


class ImportHTTP(unittest.TestCase):
    def setUp(self):
        delay = patch('services.content.import_materials.sleep')
        delay.start()
        self.addCleanup(delay.stop)

    def fixture(self, status, payload, *, headers=None, origin_status=401, truncations=(), chunked=False):
        class Handler(BaseHTTPRequestHandler):
            calls = 0
            requests = []
            def do_GET(self):
                if self.path != '/api/v1/auth/session':
                    return self.respond()
                self.send_response(origin_status)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'code': 'SESSION_REQUIRED'}).encode())
            def do_POST(self):
                self.respond()
            def do_PUT(self):
                self.respond()
            def respond(self):
                # Drain the request before closing so unread body bytes cannot
                # reset the TCP connection while the client reads our response.
                body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                type(self).requests.append((self.command, self.headers.get('Idempotency-Key'), body))
                type(self).calls += 1
                code, response = (status[min(self.calls - 1, len(status) - 1)]
                                  if isinstance(status, list) else (status, payload))
                if code is None:
                    self.close_connection = True
                    return
                self.send_response(code)
                for key, value in (headers or {}).items(): self.send_header(key, value)
                encoded = response.encode() if isinstance(response, str) else json.dumps(response).encode()
                if self.calls <= len(truncations):
                    # Advertise a complete body, then close after headers or a
                    # JSON prefix. Exercise real urllib/http.client framing.
                    partial = truncations[self.calls - 1]
                    if chunked:
                        self.send_header('Transfer-Encoding', 'chunked')
                    else:
                        self.send_header('Content-Length', str(len(encoded)))
                    self.end_headers()
                    if chunked: self.wfile.write(f'{len(encoded):x}\r\n'.encode())
                    self.wfile.write(partial)
                    self.close_connection = True
                    return
                self.end_headers()
                self.wfile.write(encoded)
            def log_message(self, *args): pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def cleanup():
            server.shutdown(); server.server_close(); thread.join(5)
        self.addCleanup(cleanup)
        return f'http://127.0.0.1:{server.server_port}', Handler

    def test_plaintext_remote_and_embedded_credentials_are_rejected(self):
        for target in ('http://example.test', 'https://user:secret@example.test', 'https://localhost/api/v1',
                       'https://localhost?token=secret', 'https://localhost/#secret'):
            with self.subTest(target=target), self.assertRaises(ImportFailure) as caught: HttpAPI(target)
            self.assertEqual(caught.exception.code, 'INVALID_IMPORT_TARGET')

    def test_redirect_does_not_forward_password_or_cookie(self):
        other, target = self.fixture(200, {'roles': ['editor']})
        origin, _ = self.fixture(307, '', headers={'Location': other + '/api/v1/auth/session'})
        client = HttpAPI(origin)
        client._cookies['editor'] = 'private-cookie'
        with self.assertRaises(ImportFailure) as caught: client.login('editor', 'test@example.test', 'private-password')
        self.assertEqual(caught.exception.code, 'HTTP_307')
        self.assertEqual(target.calls, 0)
        self.assertNotIn('private', str(caught.exception))

    def test_error_body_is_not_exposed(self):
        origin, handler = self.fixture(503, 'private-password private-cookie')
        with self.assertRaises(ImportFailure) as caught: HttpAPI(origin).login('editor', 'test@example.test', 'private-password')
        self.assertEqual(caught.exception.code, 'HTTP_503')
        self.assertIn('POST /api/v1/auth/session', str(caught.exception))
        self.assertNotIn('private', str(caught.exception))
        self.assertEqual(handler.calls, 1)

    def test_transient_read_failure_is_retried(self):
        origin, handler = self.fixture([(503, 'private'), (200, {'items': []})], None)
        self.assertEqual(HttpAPI(origin).public_list(), {'items': []})
        self.assertEqual(handler.calls, 2)

    def test_uncertain_command_retries_keep_the_same_key_and_payload(self):
        for failure in (502, 503, 504, None):
            with self.subTest(failure=failure):
                origin, handler = self.fixture([(failure, 'private'), (202, {'accepted': True})], None)
                result = HttpAPI(origin).request('POST', '/api/v1/content/materials',
                    key='stable-command-key', body={'content': 'same payload'})
                self.assertEqual(result, {'accepted': True})
                self.assertEqual(handler.calls, 2)
                self.assertEqual(handler.requests[0], handler.requests[1])
                self.assertEqual(handler.requests[1][1], 'stable-command-key')

    def test_persistent_unavailability_stops_after_bounded_attempts(self):
        origin, handler = self.fixture(503, 'private-password private-cookie')
        with self.assertRaises(ImportFailure) as caught:
            HttpAPI(origin).request('GET', '/api/v1/knowledge-base/articles?token=private-query')
        self.assertEqual(handler.calls, 4)
        self.assertEqual(caught.exception.code, 'HTTP_503')
        self.assertIn('GET /api/v1/knowledge-base/articles', str(caught.exception))
        self.assertNotIn('private', str(caught.exception))

    def test_truncated_command_receipts_retry_with_the_original_key_and_body(self):
        for chunked in (False, True):
            for partial in (b'', b'{"accepted":', b'{"accepted": true}'):
                with self.subTest(chunked=chunked, partial=partial):
                    origin, handler = self.fixture(202, {'accepted': True, 'version': 1},
                        truncations=[partial], chunked=chunked)
                    result = HttpAPI(origin).request('POST', '/api/v1/content/materials',
                        key='original-key', body={'content': 'original body'})
                    self.assertEqual(result, {'accepted': True, 'version': 1})
                    self.assertEqual(handler.calls, 2)
                    self.assertEqual(handler.requests[0], handler.requests[1])
                    self.assertEqual(handler.requests[1][1], 'original-key')

    def test_truncated_read_is_retried(self):
        origin, handler = self.fixture(200, {'items': []}, truncations=[b'{'])
        self.assertEqual(HttpAPI(origin).public_list(), {'items': []})
        self.assertEqual(handler.calls, 2)

    def test_truncated_bodies_obey_retry_limits_without_exposing_partial_data(self):
        for key, attempts in ((None, 1), ('original-key', 4)):
            for chunked in (False, True):
                with self.subTest(key=key, chunked=chunked):
                    origin, handler = self.fixture(202, {'accepted': True, 'detail': 'x' * 50},
                        truncations=[b'{"private-password":'] * 4, chunked=chunked)
                    with self.assertRaises(ImportFailure) as caught:
                        HttpAPI(origin).request('POST', '/api/v1/content/materials', key=key)
                    self.assertEqual(caught.exception.code, 'HTTP_UNAVAILABLE')
                    self.assertEqual(handler.calls, attempts)
                    self.assertNotIn('private', str(caught.exception))

    def test_non_idempotent_writes_and_terminal_responses_are_not_retried(self):
        for method, status, key in (('POST', 503, None), ('PUT', 503, None),
                                    ('POST', 422, 'key'), ('GET', 403, None)):
            with self.subTest(method=method, status=status, key=key):
                origin, handler = self.fixture(status, 'private')
                with self.assertRaises(ImportFailure) as caught:
                    HttpAPI(origin).request(method, '/api/v1/content/materials', key=key)
                self.assertEqual(caught.exception.code, f'HTTP_{status}')
                self.assertEqual(handler.calls, 1)

    def test_foreign_operation_location_is_not_followed(self):
        oid = str(uuid7())
        origin, _ = self.fixture(202, {'operation_id': oid, 'status_url': 'https://other.test/api/v1/operations/content/' + oid})
        with self.assertRaises(ImportFailure) as caught: HttpAPI(origin).send('editor', 'create', str(uuid7()), None, 0, {})
        self.assertEqual(caught.exception.code, 'INVALID_OPERATION_RECEIPT')

    def test_login_requires_expected_live_role(self):
        origin, _ = self.fixture(200, {'roles': ['patient'], 'session_id': str(uuid7())}, headers={'Set-Cookie': 'portal_session=private-cookie; HttpOnly; Secure'})
        client = HttpAPI(origin)
        with self.assertRaises(ImportFailure) as caught: client.login('editor', 'test@example.test', 'private-password')
        self.assertEqual(caught.exception.code, 'EDITORIAL_ROLE_REQUIRED')
        self.assertNotIn('editor', client._cookies)

    def test_non_object_response_is_rejected_without_raw_body(self):
        origin, _ = self.fixture(200, ['private-cookie'], headers={'Set-Cookie': 'portal_session=private-cookie'})
        with self.assertRaises(ImportFailure) as caught: HttpAPI(origin).login('editor', 'test@example.test', 'private-password')
        self.assertEqual(caught.exception.code, 'INVALID_HTTP_RESPONSE')

    def test_malformed_target_port_is_rejected_before_credentials(self):
        with self.assertRaises(ImportFailure) as caught: HttpAPI('https://localhost:invalid')
        self.assertEqual(caught.exception.code, 'INVALID_IMPORT_TARGET')

    def test_empty_no_content_response_is_valid_for_role_management(self):
        origin, _ = self.fixture(204, '')
        self.assertEqual(HttpAPI(origin).request('POST', '/api/v1/admin/account-role'), {})

    def test_wrong_local_service_receives_no_login_password(self):
        origin, handler = self.fixture(404, '', origin_status=404)
        with self.assertRaises(ImportFailure) as caught: HttpAPI(origin).login('admin', 'admin@mis.local', 'private-password')
        self.assertEqual(caught.exception.code, 'PORTAL_ORIGIN_NOT_CONFIRMED')
        self.assertEqual(handler.calls, 0)
