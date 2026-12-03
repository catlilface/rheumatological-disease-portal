from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
import grpc
from grpc_health.v1 import health_pb2 as health, health_pb2_grpc as hrpc
from services.ai.main import build_server, serve, main
from services.ai.settings import Settings
from services.ai.tests.tls import certificates


class Probe:
    def __init__(self):
        self.fail = False
    def check(self):
        if self.fail:
            raise OSError('secret db detail')


class MainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory(prefix='ai-main-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        certificates(cls.root)
    def test_health_checks_database_and_unknown_service(self):
        store = Probe()
        server,port = build_server(Settings(),None,None,store,str(self.root/'ai'),'127.0.0.1:0')
        server.start()
        self.addCleanup(lambda:server.stop(0).wait())
        folder = self.root/'ai'
        creds = grpc.ssl_channel_credentials((folder/'ca.crt').read_bytes(),
                      (folder/'tls.key').read_bytes(),(folder/'tls.crt').read_bytes())
        with grpc.secure_channel(f'localhost:{port}',creds) as channel:
            client = hrpc.HealthStub(channel)
            self.assertEqual(client.Check(health.HealthCheckRequest(),timeout=3).status,health.HealthCheckResponse.SERVING)
            store.fail = True
            self.assertEqual(client.Check(health.HealthCheckRequest(),timeout=3).status,health.HealthCheckResponse.NOT_SERVING)
            self.assertEqual(client.Check(health.HealthCheckRequest(service='missing'),timeout=3).status,
                             health.HealthCheckResponse.SERVICE_UNKNOWN)
    def test_lifecycle_enabled_and_disabled(self):
        stopped = Event()
        stopped.set()
        for enabled in (False,True):
            settings = replace(Settings(),enabled=enabled,hostname='http://127.0.0.1:1/v1',model='test',api_key='test')
            serve(settings,Probe(),None,stopped,tls_dir=str(self.root/'ai'),address='127.0.0.1:0')
        probe = Probe()
        probe.fail = True
        with self.assertRaises(OSError):
            serve(Settings(),probe,None,stopped,tls_dir=str(self.root/'ai'),address='127.0.0.1:0')
    def test_startup_closes_iam_and_reports_only_safe_failure(self):
        with patch('services.ai.main.IAMAuthorizer') as auth, patch('services.ai.main.serve') as run, \
             patch('services.ai.main.signal.signal'), patch.dict(os.environ,{},clear=True):
            main()
            self.assertTrue(auth.return_value.close.called)
            run.side_effect = OSError('secret detail')
            with self.assertRaisesRegex(SystemExit,'AI startup failed'):
                main()
