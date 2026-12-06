from dataclasses import replace
import unittest
import grpc
from services.ai.settings import Settings
from services.ai.provider import OpenAIProvider
from services.ai.errors import ServiceError
from services.ai.tests.http_provider import provider_server


def generate(provider,messages,check):
    chunks = []
    provider.generate(messages,check,lambda kind,text:chunks.append((kind,text)))
    return chunks


class ProviderTests(unittest.TestCase):
    def config(self, url):
        return Settings(True,url,'test-free-model','test-secret').validated()

    def test_real_sdk_uses_configured_endpoint_model_and_stream(self):
        for path in ('/v1', '/custom/api'):
            with provider_server() as (url, calls, replies):
                config = self.config(url.removesuffix('/v1')+path)
                with OpenAIProvider(config) as p:
                    self.assertEqual(generate(p,[{'role':'user','content':'question'}], lambda:None),
                                     [('delta','Нейтральное '),('delta','пояснение.')])
                    self.assertTrue(p.validate('question','answer',lambda:None))
                self.assertEqual(calls[0][0], path+'/chat/completions')
                self.assertEqual(calls[0][1], 'Bearer test-secret')
                self.assertEqual(calls[0][2]['model'], 'test-free-model')
                self.assertTrue(calls[0][2]['stream'])
                self.assertFalse(calls[1][2]['stream'])
                self.assertEqual(calls[1][2]['messages'][0]['role'], 'system')
                self.assertEqual(calls[1][2]['temperature'], 0)
                schema = calls[1][2]['response_format']['json_schema']
                self.assertIs(schema['strict'], True)
                self.assertEqual(schema['schema']['properties']['verdict']['enum'], ['ALLOW','BLOCK'])

    def test_generation_failure_is_closed_and_sanitized(self):
        fixtures = [({'status':401},grpc.StatusCode.UNAVAILABLE),
                    ({'tokens':[]},grpc.StatusCode.UNAVAILABLE),
                    ({'tokens':[{'reasoning':'Only reasoning.'}]},grpc.StatusCode.UNAVAILABLE),
                    ({'tokens':[{'reasoning':['invalid']}]},grpc.StatusCode.UNAVAILABLE),
                    ({'finish':False},grpc.StatusCode.UNAVAILABLE),
                    ({'reason':'length'},grpc.StatusCode.RESOURCE_EXHAUSTED),
                    ({'reason':'tool_calls'},grpc.StatusCode.UNAVAILABLE),
                    ({'raw':b'data: invalid-json\n\n'},grpc.StatusCode.UNAVAILABLE),
                    ({'tokens':['a'*100000]},grpc.StatusCode.RESOURCE_EXHAUSTED)]
        with provider_server() as (url, calls, replies), OpenAIProvider(self.config(url)) as p:
            for reply, status in fixtures:
                with self.subTest(reply=str(reply)[:70]):
                    replies.append(reply)
                    with self.assertRaises(ServiceError) as caught:
                        generate(p,[],lambda:None)
                    self.assertEqual(caught.exception.status,status)
                    self.assertNotIn('secret',str(caught.exception))

    def test_usage_only_stream_frame_does_not_discard_answer(self):
        with provider_server() as (url,calls,replies), OpenAIProvider(self.config(url)) as p:
            replies.append({'raw':b'data: {"id":"usage","choices":[]}\n\n'})
            self.assertEqual(generate(p,[],lambda:None),[('delta','Нейтральное '),('delta','пояснение.')])

    def test_timeout_and_cancellation(self):
        with provider_server() as (url, calls, replies):
            replies.append({'delay':.1})
            with OpenAIProvider(replace(self.config(url),timeout=.01)) as p:
                with self.assertRaises(ServiceError) as caught:
                    generate(p,[],lambda:None)
                self.assertEqual(caught.exception.status,grpc.StatusCode.DEADLINE_EXCEEDED)
            def cancelled():
                raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
            with OpenAIProvider(self.config(url)) as p:
                with self.assertRaises(ServiceError) as caught:
                    generate(p,[],cancelled)
                self.assertEqual(caught.exception.status,grpc.StatusCode.CANCELLED)

    def test_checker_timeout_fails_closed(self):
        with provider_server() as (url,calls,replies):
            replies.append({'delay':.1})
            with OpenAIProvider(replace(self.config(url),timeout=.01)) as p:
                with self.assertRaises(ServiceError) as caught:
                    p.validate('question','answer',lambda:None)
                self.assertEqual(caught.exception.status,grpc.StatusCode.DEADLINE_EXCEEDED)

    def test_checker_accepts_only_explicit_allow_or_block(self):
        with provider_server() as (url, calls, replies), OpenAIProvider(self.config(url)) as p:
            replies.append({'verdict':'{"verdict":"BLOCK"}'})
            self.assertFalse(p.validate('question','unsafe answer',lambda:None))
            for reply in ({'verdict':'maybe'}, {'verdict':None}, {'reason':'length'}, {'status':500},
                          {'verdict':'{"verdict":"BLOCK","verdict":"ALLOW"}'}, {'verdict':'{"verdict":"maybe"}'},
                          {'verdict':'{"verdict":"ALLOW","other":1}'}, {'verdict':'[["verdict","ALLOW"]]'},
                          {'refusal':'refused','verdict':'{"verdict":"ALLOW"}'}):
                replies.append(reply)
                with self.assertRaises(ServiceError):
                    p.validate('question','answer',lambda:None)

    def test_heartbeat_only_stream_is_cut_off_by_absolute_deadline(self):
        from time import monotonic
        from threading import Event
        closed = Event()
        with provider_server() as (url,calls,replies):
            replies.append({'heartbeat_seconds':1.2,'closed':closed})
            with OpenAIProvider(replace(self.config(url),timeout=.3)) as p:
                start = monotonic()
                with self.assertRaises(ServiceError) as caught:
                    generate(p,[],lambda:None)
                self.assertEqual(caught.exception.status,grpc.StatusCode.DEADLINE_EXCEEDED)
                self.assertLess(monotonic()-start,1)
                self.assertTrue(closed.wait(1))

    def test_slow_json_checker_has_absolute_deadline(self):
        from time import monotonic
        with provider_server() as (url,calls,replies):
            replies.append({'slow_json':True})
            with OpenAIProvider(replace(self.config(url),timeout=.1)) as p:
                start = monotonic()
                with self.assertRaises(ServiceError) as caught:
                    p.validate('question','answer',lambda:None)
                self.assertEqual(caught.exception.status,grpc.StatusCode.DEADLINE_EXCEEDED)
                self.assertLess(monotonic()-start,.5)

    def test_cancellation_closes_heartbeat_http_connection(self):
        from time import monotonic
        from threading import Event
        closed,started = Event(),Event()
        with provider_server() as (url,calls,replies):
            replies.append({'heartbeat_seconds':1.2,'closed':closed,'started':started})
            until = None
            def check():
                nonlocal until
                if started.is_set() and until is None:
                    until = monotonic()+.1
                if until is not None and monotonic()>until:
                    raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
            with OpenAIProvider(replace(self.config(url),timeout=2)) as p:
                with self.assertRaises(ServiceError) as caught:
                    generate(p,[],check)
                self.assertEqual(caught.exception.status,grpc.StatusCode.CANCELLED)
                self.assertTrue(closed.wait(.5))

    def test_sdk_debug_does_not_log_medical_payload(self):
        import logging
        from io import StringIO
        output = StringIO()
        handler = logging.StreamHandler(output)
        logger = logging.getLogger('openai._base_client')
        before = logger.level
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler,handler)
        self.addCleanup(logger.setLevel,before)
        with provider_server() as (url,calls,replies), OpenAIProvider(self.config(url)) as p:
            generate(p,[{'role':'user','content':'PRIVATE_MEDICAL_MARKER'}],lambda:None)
            replies.append({'status':500})
            with self.assertRaises(ServiceError):
                p.validate('PRIVATE_MEDICAL_MARKER','PRIVATE_ANSWER',lambda:None)
        self.assertNotIn('PRIVATE_MEDICAL_MARKER',output.getvalue())
        self.assertNotIn('PRIVATE_ANSWER',output.getvalue())
