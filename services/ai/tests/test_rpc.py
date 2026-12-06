from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
import grpc
from pg8000.dbapi import connect
from contracts.grpc.v1 import ai_pb2 as api, ai_pb2_grpc as rpc, iam_pb2 as iam, iam_pb2_grpc as irpc
from services.ai.auth import IAMAuthorizer
from services.ai.rpc import AiService
from services.ai.rpc import cancellation_check
from services.ai.errors import ServiceError
from services.ai.graph import ExplanationGraph
from services.ai.store import PostgresStore
from services.ai.workflow import ChatWorkflow
from services.ai.settings import Settings
from services.ai.tests.fixtures import request, Model
from services.ai.tests.tls import certificates


class FakeIAM(irpc.IamServiceServicer):
    def __init__(self):
        self.actor = None
        self.denied = False
        self.unavailable = False
        self.expiry = 5
        self.checks = []
        self.revoke_after = None
        self.reason = 'ACCESS_REVOKED'
    def Authenticate(self,req,context):
        if self.unavailable:
            context.abort(grpc.StatusCode.UNAVAILABLE,'private IAM detail')
        if req.access_token!='test-token':
            context.abort(grpc.StatusCode.UNAUTHENTICATED,'private IAM detail')
        return iam.Principal(actor=self.actor,roles=[iam.USER_ROLE_PATIENT],has_medical_consent=True)
    def CheckAccess(self,req,context):
        self.checks.append(req)
        if self.unavailable:
            context.abort(grpc.StatusCode.UNAVAILABLE,'private IAM detail')
        allowed = not self.denied and (self.revoke_after is None or len(self.checks)<=self.revoke_after)
        d = iam.AccessDecision(allowed=allowed,reason_code='ALLOW' if allowed else self.reason)
        now = datetime.now(UTC)
        d.evaluated_at.FromDatetime(now)
        d.expires_at.FromDatetime(now+timedelta(seconds=self.expiry))
        return d


@unittest.skipUnless(os.getenv('AI_TEST_PORT'),'requires isolated PostgreSQL (--postgres)')
class RpcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory(prefix='ai-rpc-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        certificates(cls.root)
    def server(self,register,service,identity):
        server = grpc.server(ThreadPoolExecutor(max_workers=8))
        register(service,server)
        folder = self.root/identity
        creds = grpc.ssl_server_credentials([((folder/'tls.key').read_bytes(),(folder/'tls.crt').read_bytes())],
                   root_certificates=(folder/'ca.crt').read_bytes(),require_client_auth=True)
        port = server.add_secure_port('127.0.0.1:0',creds)
        server.start()
        self.addCleanup(lambda:server.stop(0).wait())
        return 'localhost:'+str(port)
    def channel(self,target,identity):
        folder = self.root/identity
        creds = grpc.ssl_channel_credentials((folder/'ca.crt').read_bytes(),
                      (folder/'tls.key').read_bytes(),(folder/'tls.crt').read_bytes())
        channel = grpc.secure_channel(target,creds)
        self.addCleanup(channel.close)
        return channel
    def setUp(self):
        self.iam = FakeIAM()
        target = self.server(irpc.add_IamServiceServicer_to_server,self.iam,'iam')
        authorizer = IAMAuthorizer(target,str(self.root/'ai'))
        self.addCleanup(authorizer.close)
        self.req = request()
        self.iam.actor = iam.Principal(actor=self.req.context.actor).actor
        self.model = Model()
        settings = replace(Settings(),enabled=True)
        connection = lambda:connect(host='127.0.0.1',port=int(os.environ['AI_TEST_PORT']),
                  user='mis_ai_app',database='mis_ai',password=os.environ['AI_TEST_PASSWORD'])
        self.workflow = ChatWorkflow(PostgresStore(connection),ExplanationGraph(self.model,settings),settings)
        self.service = AiService(self.workflow,authorizer,settings)
        self.target = self.server(rpc.add_AiServiceServicer_to_server,self.service,'ai')
        self.client = rpc.AiServiceStub(self.channel(self.target,'bff'))
        self.metadata = [('authorization','Bearer test-token')]
    def denied(self,call,req,status,metadata=None):
        with self.assertRaises(grpc.RpcError) as caught:
            call(req,metadata=self.metadata if metadata is None else metadata,timeout=5)
        self.assertEqual(caught.exception.code(),status)
        self.assertNotIn('private',caught.exception.details())

    def test_unary_stream_history_and_fresh_authorization_on_retry(self):
        events = list(self.client.StreamChat(self.req,metadata=self.metadata,timeout=5))
        self.assertEqual([e.sequence for e in events],list(range(1,len(events)+1)))
        self.assertEqual([e.state for e in events[:3]],['preparing','generating','validating'])
        self.assertEqual(''.join(e.delta for e in events),self.model.answer)
        self.assertEqual(events[-1].WhichOneof('payload'),'completed')
        replay = self.client.Chat(self.req,metadata=self.metadata,timeout=5)
        self.assertEqual(replay,events[-1].completed)
        self.assertEqual(len(self.model.messages),1)
        conversation = self.client.GetConversation(api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),metadata=self.metadata,timeout=5)
        self.assertEqual(conversation.revision,1)
        self.assertEqual(conversation.turns[0].answer,self.model.answer)
        self.assertEqual(self.iam.checks[-1].resource.version,1)
        self.iam.denied = True
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED)

    def test_credentials_caller_and_actor_are_checked(self):
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED,[])
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED,
                    self.metadata+self.metadata)
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED,
                    [('authorization','Basic test-token')])
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED,
                    [('authorization','Bearer bad')])
        for token in ('Bearer ','Bearer tok en'):
            self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED,[('authorization',token)])
        stranger = rpc.AiServiceStub(self.channel(self.target,'untrusted'))
        self.denied(stranger.Chat,self.req,grpc.StatusCode.PERMISSION_DENIED)
        self.req.context.actor.session_id = request().context.actor.session_id
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED)
        channel = grpc.secure_channel(self.target,grpc.ssl_channel_credentials((self.root/'ca.crt').read_bytes()))
        self.addCleanup(channel.close)
        self.denied(rpc.AiServiceStub(channel).Chat,self.req,grpc.StatusCode.UNAVAILABLE)

    def test_iam_unavailable_denied_or_expired_prevents_generation(self):
        self.iam.unavailable = True
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAVAILABLE)
        self.iam.unavailable = False
        for expiry in (-1,10):
            self.iam.expiry = expiry
            self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAVAILABLE)
        self.iam.expiry = 5
        self.iam.denied = True
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAUTHENTICATED)
        self.assertEqual(self.model.messages,[])
        self.assertEqual(self.model.relevance_messages,[])
        self.iam.reason = 'ACCESS_DENIED'
        self.denied(self.client.Chat,self.req,grpc.StatusCode.PERMISSION_DENIED)

    def test_revocation_after_generation_never_leaks_candidate(self):
        self.iam.revoke_after = 1
        events = []
        with self.assertRaises(grpc.RpcError) as caught:
            for e in self.client.StreamChat(self.req,metadata=self.metadata,timeout=5):
                events.append(e)
        self.assertEqual(caught.exception.code(),grpc.StatusCode.UNAUTHENTICATED)
        self.assertTrue(events)
        self.assertTrue(all(e.WhichOneof('payload')=='state' for e in events))

    def test_revocation_on_preview_stops_live_provider_and_rolls_back(self):
        cancelled = Event()
        def generate(messages,check,emit):
            emit('thinking','Разрешено.')
            emit('delta','Ответ.')
            try:
                # Generation remains open when IAM rejects the second fragment.
                for _ in range(100):
                    check()
                    cancelled.wait(.025)
            except ServiceError:
                cancelled.set()
                raise
        self.model.generate = generate
        self.iam.revoke_after = 2
        preview = []
        with self.assertRaises(grpc.RpcError) as caught:
            for event in self.client.StreamChat(self.req,metadata=self.metadata,timeout=5):
                if not event.HasField('state'):
                    preview.append(event)
        self.assertEqual(caught.exception.code(),grpc.StatusCode.UNAUTHENTICATED)
        self.assertEqual([(e.WhichOneof('payload'),e.thinking) for e in preview],[('thinking','Разрешено.')])
        self.assertTrue(cancelled.wait(1))
        self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),grpc.StatusCode.NOT_FOUND)

    def test_sse_thinking_and_answer_stream_before_finish_and_replay_only_completion(self):
        from services.ai.provider import OpenAIProvider
        from services.ai.tests.http_provider import provider_server
        finish = Event()
        with provider_server() as (url,calls,replies):
            replies.extend([{}, {'tokens':[{'reasoning_content':'Термин.'},'Часть ','ответа.'],
                                'before_finish':finish}])
            settings = replace(self.service.settings,hostname=url,model='test',api_key='test')
            self.workflow.graph = ExplanationGraph(OpenAIProvider(settings),settings)
            stream = self.client.StreamChat(self.req,metadata=self.metadata,timeout=8)
            try:
                preview = [next(stream) for _ in range(6)]
                self.assertEqual([(e.WhichOneof('payload'),e.thinking or e.delta) for e in preview[3:]],
                                 [('thinking','Термин.'),('delta','Часть '),('delta','ответа.')])
                self.assertEqual([r.action for r in self.iam.checks],['requestExplanation']+['getExplanation']*3)
            finally:
                finish.set()
            completed, = list(stream)
            self.assertEqual(completed.completed.answer,'Часть ответа.')
            self.assertEqual(completed.sequence,7)
            replay, = self.client.StreamChat(self.req,metadata=self.metadata,timeout=5)
            self.assertEqual(replay.completed,completed.completed)
            history = self.client.GetConversation(api.GetConversationRequest(context=self.req.context,
                conversation_id=self.req.conversation_id),metadata=self.metadata,timeout=5)
            self.assertEqual(history.turns[0].answer,'Часть ответа.')
            self.assertNotIn('Термин.',str(history))

    def test_late_block_keeps_complete_checked_explanation_in_completion_history_and_replay(self):
        answer = 'Нейтральное пояснение.'
        partial = 'начало следующего предложения ' * 10
        self.model.chunks = [('delta',answer),('delta',partial),('delta','unsafe')]
        self.model.validate = lambda q,p,check: 'unsafe' not in p
        events = list(self.client.StreamChat(self.req,metadata=self.metadata,timeout=5))
        self.assertEqual([e.delta for e in events if e.HasField('delta')],[answer,partial])
        self.assertTrue(events[-1].completed.safety_refusal)
        self.assertEqual(events[-1].completed.answer,answer)
        replay, = self.client.StreamChat(self.req,metadata=self.metadata,timeout=5)
        self.assertEqual(replay.completed,events[-1].completed)
        history = self.client.GetConversation(api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),metadata=self.metadata,timeout=5)
        self.assertEqual(history.turns[0].answer,answer)

    def test_checker_error_after_preview_never_completes_or_saves_a_turn(self):
        self.model.chunks = [('delta','Первое.'),('delta','Последнее.')]
        preview_seen = Event()
        def validate(question,prefix,check):
            if prefix=='Первое.':
                return True
            preview_seen.wait(3)
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'SAFETY_CHECK_UNAVAILABLE')
        self.model.validate = validate
        events = []
        with self.assertRaises(grpc.RpcError) as caught:
            for event in self.client.StreamChat(self.req,metadata=self.metadata,timeout=5):
                events.append(event)
                if event.HasField('delta'):
                    preview_seen.set()
        self.assertEqual(caught.exception.code(),grpc.StatusCode.UNAVAILABLE)
        self.assertEqual([e.delta for e in events if not e.HasField('state')],['Первое.'])
        self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),grpc.StatusCode.NOT_FOUND)

    def test_unsafe_response_is_replaced(self):
        self.model.answer = 'unsafe'
        self.model.allowed = False
        result = self.client.Chat(self.req,metadata=self.metadata,timeout=5)
        self.assertTrue(result.safety_refusal)
        self.assertNotIn('unsafe',result.answer)

    def test_deadline_and_cancel_roll_back(self):
        started,release = Event(),Event()
        original = self.model.generate
        def slow(messages,check,on_chunk):
            started.set()
            release.wait(2)
            check()
            return original(messages,check,on_chunk)
        self.model.generate = slow
        stream = self.client.StreamChat(self.req,metadata=self.metadata,timeout=.1)
        self.assertEqual(next(stream).state,'preparing')
        self.assertTrue(started.wait(1))
        with self.assertRaises(grpc.RpcError) as caught:
            list(stream)
        self.assertEqual(caught.exception.code(),grpc.StatusCode.DEADLINE_EXCEEDED)
        release.set()
        # The next transaction waits for the cancelled worker to release its lock.
        self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),grpc.StatusCode.NOT_FOUND)

    def test_database_errors_are_sanitized_for_all_rpc_types(self):
        def disconnected():
            raise OSError('private db detail with secret')
        self.workflow.store.connection = disconnected
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAVAILABLE)
        self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
            conversation_id=self.req.conversation_id),grpc.StatusCode.UNAVAILABLE)
        with self.assertRaises(grpc.RpcError) as caught:
            list(self.client.StreamChat(self.req,metadata=self.metadata,timeout=5))
        self.assertEqual(caught.exception.code(),grpc.StatusCode.UNAVAILABLE)
        self.assertNotIn('private',caught.exception.details())

    def test_incomplete_workflow_never_returns_unary_success(self):
        self.workflow.stream = lambda *_:iter(())
        self.denied(self.client.Chat,self.req,grpc.StatusCode.UNAVAILABLE)

    def test_cancelled_context_and_exhausted_iam_deadline(self):
        class Context:
            def time_remaining(self): return None
            def is_active(self): return False
        with self.assertRaises(ServiceError) as caught:
            cancellation_check(Context(),1)()
        self.assertEqual(caught.exception.status,grpc.StatusCode.CANCELLED)
        class Expired(Context):
            def time_remaining(self): return 0
        with self.assertRaises(ServiceError) as caught:
            self.service.authorizer.call(None,None,Expired())
        self.assertEqual(caught.exception.status,grpc.StatusCode.DEADLINE_EXCEEDED)

    def test_rpc_logs_safe_request_id_stage_and_outcome(self):
        self.req.message = 'PRIVATE_MEDICAL_LOG_MARKER'
        with self.assertLogs('services.ai.rpc',level='INFO') as captured:
            self.client.Chat(self.req,metadata=self.metadata,timeout=5)
            def disconnected():
                raise OSError('PRIVATE_DATABASE_EXCEPTION')
            self.workflow.store.connection = disconnected
            self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
                        conversation_id=self.req.conversation_id),grpc.StatusCode.UNAVAILABLE)
            invalid = request()
            invalid.context.actor.CopyFrom(self.req.context.actor)
            invalid.context.request_id = 'PRIVATE_BAD_ID'
            self.denied(self.client.Chat,invalid,grpc.StatusCode.INVALID_ARGUMENT)
        text = '\n'.join(captured.output)
        self.assertIn(self.req.context.request_id,text)
        self.assertIn('generating',text)
        self.assertIn('OK',text)
        self.assertIn('UNAVAILABLE',text)
        self.assertNotIn('PRIVATE_MEDICAL_LOG_MARKER',text)
        self.assertNotIn('PRIVATE_DATABASE_EXCEPTION',text)
        self.assertNotIn('PRIVATE_BAD_ID',text)

    def test_heartbeat_provider_deadline_closes_http_and_releases_transaction(self):
        from services.ai.provider import OpenAIProvider
        from services.ai.tests.http_provider import provider_server
        closed = Event()
        with provider_server() as (url,calls,replies):
            replies.extend([{}, {'heartbeat_seconds':2,'closed':closed}])
            settings = replace(self.service.settings,hostname=url,model='test',api_key='test',timeout=.5)
            with OpenAIProvider(settings) as provider:
                self.workflow.graph = ExplanationGraph(provider,settings)
                self.service.settings = settings
                events = []
                with self.assertRaises(grpc.RpcError) as caught:
                    for event in self.client.StreamChat(self.req,metadata=self.metadata,timeout=5):
                        events.append(event)
                self.assertEqual(caught.exception.code(),grpc.StatusCode.DEADLINE_EXCEEDED)
                self.assertTrue(closed.wait(1))
                self.assertTrue(all(e.WhichOneof('payload')=='state' for e in events))
                self.denied(self.client.GetConversation,api.GetConversationRequest(context=self.req.context,
                    conversation_id=self.req.conversation_id),grpc.StatusCode.NOT_FOUND)
