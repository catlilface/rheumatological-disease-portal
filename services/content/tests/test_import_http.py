"""Import HTTP boundary must keep credentials on the configured origin."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import unittest
from uuid import uuid7

from services.content.import_materials import HttpAPI, ImportFailure


class ImportHTTP(unittest.TestCase):
    def fixture(self, status, payload, *, headers=None, origin_status=401):
        class Handler(BaseHTTPRequestHandler):
            calls = 0
            def do_GET(self):
                self.send_response(origin_status)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'code': 'SESSION_REQUIRED'}).encode())
            def do_POST(self):
                # Drain the request before closing so unread body bytes cannot
                # reset the TCP connection while the client reads our response.
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                type(self).calls += 1
                self.send_response(status)
                for key, value in (headers or {}).items(): self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload.encode() if isinstance(payload, str) else json.dumps(payload).encode())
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
        origin, _ = self.fixture(503, 'private-password private-cookie')
        with self.assertRaises(ImportFailure) as caught: HttpAPI(origin).login('editor', 'test@example.test', 'private-password')
        self.assertEqual(str(caught.exception), 'HTTP_503')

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
