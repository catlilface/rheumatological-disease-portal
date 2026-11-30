"""Exercise the smoke probe against real TLS and a blocked Service route."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socketserver
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

import grpc
from contracts.grpc.v1 import content_pb2 as content_api, content_pb2_grpc as content_rpc
from contracts.grpc.v1 import iam_pb2 as api, iam_pb2_grpc as rpc

from .test_infrastructure import ROOT, bash


class ServiceTransportProbes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory(prefix='mis34-probe-tls-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        result = subprocess.run([bash(), 'infra/db/prepare-content-tls.sh'], cwd=ROOT,
            env={**os.environ, 'MIS_SECRET_DIR': cls.root.as_posix(), 'MSYS_NO_PATHCONV': '1'},
            capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.bundle = cls.root / 'portal-tls-v3'

    def server(self, require_certificate, identity='iam'):
        class IAM(rpc.IamServiceServicer):
            def CreateGuestSession(self, request, context):
                return api.TokenPair()
        class Content(content_rpc.ContentQueryServiceServicer):
            def ListPublishedArticles(self, request, context):
                return content_api.ListPublishedArticlesResponse(total=0)
        server = grpc.server(ThreadPoolExecutor(max_workers=2))
        rpc.add_IamServiceServicer_to_server(IAM(), server)
        content_rpc.add_ContentQueryServiceServicer_to_server(Content(), server)
        tls = self.bundle / identity
        credentials = grpc.ssl_server_credentials(
            [((tls / 'tls.key').read_bytes(), (tls / 'tls.crt').read_bytes())],
            root_certificates=(tls / 'ca.crt').read_bytes(), require_client_auth=require_certificate)
        port = server.add_secure_port('127.0.0.1:0', credentials)
        server.start()
        self.addCleanup(lambda: server.stop(0).wait())
        return f'127.0.0.1:{port}'

    def blocked(self):
        # A real TCP connection that never completes TLS models a dropped route.
        released = Event()
        class Drop(socketserver.BaseRequestHandler):
            def handle(self):
                released.wait(10)
        server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Drop)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def stop():
            released.set()
            server.shutdown()
            server.server_close()
            thread.join(5)
        self.addCleanup(stop)
        return f'127.0.0.1:{server.server_address[1]}'

    def probe(self, local_target, service_target):
        source = (ROOT / 'infra/check-transport.sh').read_text(encoding='utf-8')
        script = source.split("run iam python - <<'PY'\n", 1)[1].split('\nPY', 1)[0]
        self.execute_probe(script, local_target, service_target, 'iam')

    def execute_probe(self, script, local_target, service_target, identity):
        read_bytes, secure_channel = Path.read_bytes, grpc.secure_channel
        def certificates(path):
            if path.is_relative_to(Path('/run/iam-tls')):
                return read_bytes(self.bundle / identity / path.relative_to(Path('/run/iam-tls')))
            return read_bytes(path)
        def route(target, credentials, options=(), **kwargs):
            # Only redirect network endpoints; gRPC, certificates and the RPC are real.
            if target == identity + ':50051':
                return secure_channel(service_target, credentials,
                    options=[*options, ('grpc.ssl_target_name_override', identity)], **kwargs)
            if target != '127.0.0.1:50051':
                raise AssertionError('Probe must use service loopback, not an unrelated endpoint')
            return secure_channel(local_target, credentials, options=options, **kwargs)
        with patch.object(Path, 'read_bytes', certificates), patch.object(grpc, 'secure_channel', route):
            exec(compile(script, 'infra/check-transport.sh:' + identity, 'exec'), {})

    def test_rejects_missing_certificate_even_when_service_route_is_blocked(self):
        self.probe(self.server(True), self.blocked())

    def test_fails_when_server_accepts_a_client_without_certificate(self):
        with self.assertRaisesRegex(AssertionError, 'IAM accepted a client without a service certificate'):
            self.probe(self.server(False), self.blocked())

    def test_does_not_treat_loopback_timeout_as_certificate_rejection(self):
        with self.assertRaises(AssertionError):
            self.probe(self.blocked(), self.blocked())

    def test_content_query_works_when_its_self_service_route_is_blocked(self):
        source = (ROOT / 'infra/check-transport.sh').read_text(encoding='utf-8')
        scripts = (part.split('\nPY', 1)[0] for part in source.split("run content python - <<'PY'\n")[1:])
        script = next(part for part in scripts if 'ListPublishedArticles(' in part)
        self.execute_probe(script, self.server(True, 'content'), self.blocked(), 'content')
