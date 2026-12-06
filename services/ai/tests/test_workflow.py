from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import os
import unittest
from uuid import uuid7
import grpc
from pg8000.dbapi import connect
from services.ai.domain import Snapshot
from services.ai.errors import ServiceError
from services.ai.graph import ExplanationGraph
from services.ai.settings import Settings
from services.ai.store import PostgresStore
from services.ai.workflow import ChatWorkflow
from services.ai.tests.fixtures import request, Model
from contracts.grpc.v1 import ai_pb2 as api


@unittest.skipUnless(os.getenv('AI_TEST_PORT'), 'requires isolated PostgreSQL (--postgres)')
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.connection = lambda: connect(host='127.0.0.1',port=int(os.environ['AI_TEST_PORT']),
            database='mis_ai',user='mis_ai_app',password=os.environ['AI_TEST_PASSWORD'])
        self.model = Model()
        self.settings = replace(Settings(),enabled=True)
        self.store = PostgresStore(self.connection,self.settings.max_history_pairs)
        self.workflow = ChatWorkflow(self.store,ExplanationGraph(self.model,self.settings),self.settings)
        self.req = request()
        self.auth = []
    def allow(self,snapshot,action):
        from datetime import UTC,datetime,timedelta
        self.auth.append((snapshot.version,action))
        return datetime.now(UTC)+timedelta(seconds=5)
    def chat(self,req=None,authorize=None,check=lambda:None):
        return list(self.workflow.stream(req or self.req,authorize or self.allow,check))
    def followup(self):
        req = api.ChatRequest()
        req.CopyFrom(self.req)
        req.context.request_id = str(uuid7())
        req.expected_revision = 1
        req.message = 'Объясните подробнее'
        req.ClearField('snapshot')
        return req
    def get(self,req=None):
        r = req or self.req
        return self.workflow.get(api.GetConversationRequest(context=r.context,
                   conversation_id=r.conversation_id),self.allow,lambda:None)

    def test_persistence_restart_history_and_retry(self):
        events = self.chat()
        self.assertEqual([e['state'] for e in events if 'state' in e],['preparing','generating','validating'])
        self.assertEqual(events[-1]['completed'].revision,1)
        self.workflow = ChatWorkflow(PostgresStore(self.connection,10),ExplanationGraph(self.model,self.settings),self.settings)
        self.assertEqual(len(self.get().turns),1)
        replay = self.chat()[-1]['completed']
        self.assertEqual(replay,events[-1]['completed'])
        self.assertEqual(len(self.model.messages),1)
        self.assertEqual(self.auth[-1],(1,'getExplanation'))
        self.chat(self.followup())
        self.assertEqual(self.get().revision,2)
        self.assertEqual(len(self.get().turns),2)
        self.assertIn(self.req.message,[m['content'] for m in self.model.messages[-1]])

    def test_cabinet_facts_refresh_without_mutating_result_snapshot(self):
        self.req.patient_facts.update({'cabinet': {'diagnosis': 'Артроз'}})
        self.chat()
        followup = self.followup()
        followup.patient_facts.update({'cabinet': {'diagnosis': 'Подагра'}})
        self.chat(followup)
        for messages in (self.model.messages, self.model.relevance_messages):
            self.assertIn('Артроз', messages[0][1]['content'])
            self.assertIn('Подагра', messages[1][1]['content'])
            self.assertNotIn('Артроз', messages[1][1]['content'])
        self.assertEqual(self.get().snapshot, self.req.snapshot)
        # BFF re-reads cabinet data on reconnect; the same user intent replays
        # the committed answer rather than failing or generating it again.
        self.req.patient_facts.CopyFrom(followup.patient_facts)
        self.assertEqual(self.chat()[-1]['completed'].revision, 1)
        self.assertEqual(len(self.model.messages), 2)

    def test_off_topic_checks_initial_and_followup_without_persisting_or_generating(self):
        from services.ai.relevance import OFF_TOPIC_REPLY
        self.model.on_topic = False
        initial = self.chat()
        self.assertEqual(len(initial),1)
        self.assertEqual(initial[0]['completed'],api.ChatResponse(conversation_id=self.req.conversation_id,
                         answer=OFF_TOPIC_REPLY,off_topic=True,revision=0))
        self.assertEqual(self.auth,[(1,'requestExplanation'),(1,'getExplanation')])
        self.assertEqual(self.model.messages,[])
        self.assertEqual(json.loads(self.model.relevance_messages[0][-1]['content'].splitlines()[0]),
                         {'question': self.req.message})
        with self.assertRaises(ServiceError):
            self.get()
        self.model.on_topic = True
        self.chat()
        self.model.on_topic = False
        reply = self.chat(self.followup())[-1]['completed']
        self.assertTrue(reply.off_topic)
        self.assertEqual(reply.revision,1)
        self.assertEqual(self.get().revision,1)
        self.assertEqual(len(self.model.messages),1)
        history = self.model.relevance_messages[-1][2:]
        self.assertEqual([m['content'] for m in history[:-1]], [self.req.message, self.model.answer])
        self.assertEqual(json.loads(history[-1]['content'].splitlines()[0]), {'question': self.followup().message})
        # An accepted idempotent replay skips both generation and classification.
        self.assertFalse(self.chat()[-1]['completed'].off_topic)
        self.assertEqual(len(self.model.relevance_messages),3)

    def test_stale_revision_and_changed_idempotency_payload(self):
        self.chat()
        other = self.followup()
        other.expected_revision = 0
        for req in (other, self.req):
            req.message = 'different'
            with self.assertRaises(ServiceError) as caught:
                self.chat(req)
            self.assertEqual(caught.exception.status,grpc.StatusCode.ABORTED)
        self.assertEqual(self.get().revision,1)

    def test_snapshot_upgrade_excludes_old_history_and_rejects_stale_or_conflicting_context(self):
        self.chat()
        req = self.followup()
        req.snapshot.CopyFrom(self.req.snapshot)
        req.snapshot.version = 2
        req.snapshot.questionnaire.Clear()
        req.snapshot.questionnaire.update({'weights_version':'new-weights'})
        self.chat(req)
        self.assertEqual(self.get().snapshot.version,2)
        self.assertNotIn(self.req.message,[m['content'] for m in self.model.messages[-1]])
        self.assertNotIn('initial-weights', self.model.messages[-1][1]['content'])
        self.assertIn('new-weights', self.model.messages[-1][1]['content'])
        for mutate in (lambda s:setattr(s,'version',1), lambda s:s.result.update({'score':9}),
                       lambda s:setattr(s,'result_id',str(uuid7()))):
            other = api.ChatRequest()
            other.CopyFrom(req)
            other.context.request_id = str(uuid7())
            other.expected_revision = 2
            mutate(other.snapshot)
            with self.assertRaises(ServiceError) as caught:
                self.chat(other)
            self.assertEqual(caught.exception.status,grpc.StatusCode.ABORTED)
        # A previously completed request remains readable only with its original version authorization.
        self.chat(self.req)
        self.assertEqual(self.auth[-1],(1,'getExplanation'))

    def test_owner_isolation_and_snapshot_owner_mismatch(self):
        self.chat()
        other = self.followup()
        other.context.actor.subject_id = str(uuid7())
        with self.assertRaises(ServiceError) as caught:
            self.chat(other)
        self.assertEqual(caught.exception.status,grpc.StatusCode.NOT_FOUND)
        with self.assertRaises(ServiceError):
            self.get(other)
        req = request()
        req.snapshot.owner_subject_id = str(uuid7())
        with self.assertRaises(ServiceError) as caught:
            self.chat(req)
        self.assertEqual(caught.exception.status,grpc.StatusCode.PERMISSION_DENIED)

    def test_failure_cancellation_and_revocation_roll_back(self):
        self.chat()
        for failure in ('provider','cancel','revoke'):
            req = self.followup()
            req.snapshot.CopyFrom(self.req.snapshot)
            req.snapshot.version = 2
            self.model.fail = ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_UNAVAILABLE') if failure=='provider' else None
            def auth(snap,action):
                if failure=='revoke' and action=='getExplanation':
                    raise ServiceError(grpc.StatusCode.PERMISSION_DENIED,'ACCESS_DENIED')
            checks = 0
            def check():
                nonlocal checks
                checks += 1
                if failure=='cancel' and checks >= 6:
                    raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
            with self.assertRaises(ServiceError):
                self.chat(req,auth,check)
            saved = self.get()
            self.assertEqual(saved.revision,1)
            self.assertEqual(saved.snapshot.version,1)
        with self.connection() as db:
            cursor = db.cursor()
            cursor.execute('SELECT count(*) FROM ai_turns WHERE conversation_id=%s',(self.req.conversation_id,))
            self.assertEqual(cursor.fetchone()[0],1)

    def test_parallel_retries_generate_only_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:self.chat()[-1]['completed'],range(2)))
        self.assertEqual(results[0],results[1])
        self.assertEqual(len(self.model.messages),1)
        self.assertEqual(self.get().revision,1)

    def test_missing_snapshot_unknown_conversation_disabled_and_invalid_request(self):
        get = api.GetConversationRequest(context=self.req.context,conversation_id=str(uuid7()))
        with self.assertRaises(ServiceError) as caught:
            self.workflow.get(get,self.allow,lambda:None)
        self.assertEqual(caught.exception.status,grpc.StatusCode.NOT_FOUND)
        req = self.followup()
        for mutate, status in ((lambda r:r.ClearField('snapshot'),grpc.StatusCode.FAILED_PRECONDITION),
                               (lambda r:setattr(r,'message',' '),grpc.StatusCode.INVALID_ARGUMENT),
                               (lambda r:setattr(r,'expected_revision',2**63),grpc.StatusCode.INVALID_ARGUMENT)):
            r = request()
            mutate(r)
            with self.assertRaises(ServiceError) as caught:
                self.chat(r)
            self.assertEqual(caught.exception.status,status)
        disabled = ChatWorkflow(self.store,None,Settings())
        with self.assertRaises(ServiceError) as caught:
            list(disabled.stream(self.req,self.allow,lambda:None))
        self.assertEqual(caught.exception.status,grpc.StatusCode.FAILED_PRECONDITION)

    def test_health_probe_checks_schema_and_connection_uses_own_credentials(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from services.ai.store import connect_ai
        self.store.check()
        with TemporaryDirectory() as tmp:
            secret = Path(tmp)/'password'
            secret.write_text(os.environ['AI_TEST_PASSWORD']+'\n')
            def mapped_connection(**kwargs):
                return connect(**(kwargs|{'port':int(os.environ['AI_TEST_PORT'])}))
            with patch('database.Path',return_value=secret), \
                 patch('database.connect',side_effect=mapped_connection), \
                 patch.dict(os.environ,{'PGHOST':'127.0.0.1'}):
                with closing(connect_ai()) as db:
                    cursor = db.cursor()
                    cursor.execute('SELECT current_user,current_database()')
                    self.assertEqual(cursor.fetchone(),['mis_ai_app','mis_ai'])

    def test_oversized_snapshot_and_incomplete_graph_do_not_save_turn(self):
        req = request()
        req.snapshot.result.update({'disclaimer':'x'*100000})
        with self.assertRaises(ServiceError) as caught:
            self.chat(req)
        self.assertEqual(caught.exception.status,grpc.StatusCode.RESOURCE_EXHAUSTED)
        class Incomplete:
            provider = self.model
            def stream(self,*_):
                yield {'state':'preparing'}
        self.workflow.graph = Incomplete()
        with self.assertRaises(ServiceError) as caught:
            self.chat()
        self.assertEqual(caught.exception.status,grpc.StatusCode.UNAVAILABLE)
        with self.assertRaises(ServiceError):
            self.get()

    def test_same_version_cannot_change_boolean_to_number(self):
        self.req.snapshot.questionnaire.update({'flag':True})
        self.chat()
        other = self.followup()
        other.snapshot.CopyFrom(self.req.snapshot)
        other.snapshot.questionnaire.update({'flag':1})
        with self.assertRaises(ServiceError) as caught:
            self.chat(other)
        self.assertEqual(caught.exception.status,grpc.StatusCode.ABORTED)
        self.assertEqual(self.get().revision,1)

    def test_retry_can_wait_for_long_generation_and_cancel_while_waiting(self):
        from threading import Event
        from time import monotonic
        from services.ai.domain import identifier
        locked,release = Event(),Event()
        def holder():
            with self.store.transaction(self.req.conversation_id):
                locked.set()
                release.wait(7)
        with ThreadPoolExecutor(max_workers=2) as pool:
            blocking = pool.submit(holder)
            self.assertTrue(locked.wait(1))
            # Keep the transaction occupied longer than the old fixed 5s timeout.
            waiting = pool.submit(self.chat)
            self.assertFalse(release.wait(5.2))
            release.set()
            blocking.result(1)
            result = waiting.result(2)
        self.assertEqual(result[-1]['completed'].revision,1)

    def test_history_is_denied_if_first_version_decision_expires_during_next_check(self):
        from datetime import UTC,datetime,timedelta
        from time import sleep
        self.chat()
        req = self.followup()
        req.snapshot.CopyFrom(self.req.snapshot)
        req.snapshot.version = 2
        self.chat(req)
        calls = 0
        def lease(snapshot,action):
            nonlocal calls
            calls += 1
            if calls==1:
                return datetime.now(UTC)+timedelta(seconds=.01)
            sleep(.02)
            return datetime.now(UTC)+timedelta(seconds=5)
        with self.assertRaises(ServiceError) as caught:
            self.workflow.get(api.GetConversationRequest(context=req.context,conversation_id=req.conversation_id),
                              lease,lambda:None)
        self.assertEqual(caught.exception.status,grpc.StatusCode.UNAVAILABLE)

    def test_history_wire_limit_retains_latest_complete_pairs_and_authorizes_only_them(self):
        from services.ai.domain import Turn
        snapshot = Snapshot.from_proto(self.req.snapshot)
        snapshot = replace(snapshot,version=2)
        self.store.history_limit = 100
        with self.store.transaction(self.req.conversation_id) as tx:
            for i in range(1,101):
                tx.save(snapshot,Turn(str(uuid7()),i,1 if i<=20 else 2,'я'*8000,'я'*14000,False,b'x'*32))
        result = self.get()
        self.assertLessEqual(result.ByteSize(),3*1024*1024)
        self.assertEqual(result.turns[-1].revision,100)
        self.assertLess(len(result.turns),100)
        self.assertTrue(all(len(t.question)==8000 and len(t.answer)==14000 for t in result.turns))
        self.assertEqual(self.auth,[(2,'getExplanation')])

    def test_oversized_persisted_snapshot_never_exceeds_history_rpc_limit(self):
        from services.ai.domain import Turn
        snapshot = Snapshot.from_proto(self.req.snapshot)
        snapshot.result['legacy_large_field'] = 'x'*(3*1024*1024)
        with self.store.transaction(self.req.conversation_id) as tx:
            tx.save(snapshot,Turn(str(uuid7()),1,1,'question','answer',False,b'x'*32))
        with self.assertRaises(ServiceError) as caught:
            self.get()
        self.assertEqual(caught.exception.status,grpc.StatusCode.RESOURCE_EXHAUSTED)

    def test_waiting_for_lock_is_cancellable(self):
        from threading import Event
        locked,release = Event(),Event()
        def holder():
            with self.store.transaction(self.req.conversation_id):
                locked.set()
                release.wait(2)
        checks = 0
        def cancelled():
            nonlocal checks
            checks += 1
            if checks>=4:
                raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(holder)
            self.assertTrue(locked.wait(1))
            try:
                with self.assertRaises(ServiceError) as caught:
                    self.chat(check=cancelled)
                self.assertEqual(caught.exception.status,grpc.StatusCode.CANCELLED)
            finally:
                release.set()
            future.result(1)
