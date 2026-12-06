import json
import os
import unittest
from uuid import uuid7

import grpc
from pg8000.dbapi import connect

from services.ai.domain import Snapshot, Turn
from services.ai.errors import ServiceError
from services.ai.provider import OpenAIProvider
from services.ai.relevance import OFF_TOPIC_REPLY, is_relevant
from services.ai.settings import Settings
from services.ai.store import PostgresStore
from services.ai.tests.fixtures import request
from services.ai.tests.http_provider import provider_server


class RelevanceTests(unittest.TestCase):
    def test_classifier_sends_only_snapshot_data_and_all_pairs_before_question(self):
        req = request()
        req.snapshot.questionnaire.update({'survey_id': 'survey-private', 'contributing_answers': [{'id': 'answer-private', 'label': 'Да'}]})
        req.snapshot.result.update({'source': {'resultId': 'result-private', 'label': 'Итог'}})
        snapshot = Snapshot.from_proto(req.snapshot)
        history = [Turn(str(uuid7()), i, snapshot.version, f'Вопрос {i}', f'Ответ {i}', False, b'')
                   for i in range(1, 14)]
        with provider_server() as (url, calls, replies):
            settings = Settings(hostname=url + '/custom', model='relevance-model', api_key='test-key',
                                max_history_pairs=1)
            provider = OpenAIProvider(settings)
            question = 'Поясните первый ответ подробнее'
            self.assertIs(is_relevant(provider, snapshot, history, question, lambda: None,
                                        patient_facts={'cabinet': {'diagnosis': 'артроз'}}), True)
            path, auth, body = calls[0]
            self.assertEqual((path, auth, body['model']), ('/v1/custom/chat/completions', 'Bearer test-key', 'relevance-model'))
            self.assertFalse(body['stream'])
            self.assertEqual(body['response_format']['type'], 'json_schema')
            schema = body['response_format']['json_schema']
            self.assertIs(schema['strict'], True)
            self.assertEqual(schema['schema'], {'type': 'object', 'properties': {'relevant': {'type': 'boolean'}},
                                                'required': ['relevant'], 'additionalProperties': False})
            instruction, context, *dialogue = body['messages']
            self.assertEqual(instruction['role'], 'system')
            self.assertTrue(instruction['content'])
            self.assertEqual(context['role'], 'user')
            self.assertIn('| Кабинет | Указанный диагноз | артроз |', context['content'])
            self.assertIn('| Результат | Балл | 0 |', context['content'])
            self.assertIn('| Ответ анкеты 1 | Формулировка | Да |', context['content'])
            self.assertNotIn('Итог', context['content'])
            self.assertNotIn('-private', context['content'])
            expected = []
            for turn in history:
                expected.extend([{'role': 'user', 'content': turn.question}, {'role': 'assistant', 'content': turn.answer}])
            self.assertEqual(dialogue[:-1], expected)
            self.assertEqual(dialogue[-1]['role'], 'user')
            data, instruction = dialogue[-1]['content'].split('\n', 1)
            self.assertEqual(json.loads(data), {'question': question})
            self.assertIn('{"relevant":false}', instruction)
            self.assertEqual(body['temperature'], 0)
            for private in [snapshot.result_id, snapshot.owner_subject_id, req.conversation_id,
                            req.context.actor.session_id, *(turn.request_id for turn in history)]:
                self.assertNotIn(private, str(body))

            replies.append({'verdict': '{"relevant":false}'})
            self.assertIs(is_relevant(provider, snapshot, (), 'Какая погода?', lambda: None), False)
            self.assertEqual(OFF_TOPIC_REPLY, 'Похоже ваш запрос не относится к результату прохождения анкеты. '
                                             'Я могу отвечать только по этой теме')

    def test_classifier_budget_refuses_instead_of_truncating_history(self):
        snapshot = Snapshot.from_proto(request().snapshot)
        turn = Turn(str(uuid7()), 1, 1, 'q' * 1800, 'a' * 1800, False, b'')
        with provider_server() as (url, calls, _):
            provider = OpenAIProvider(Settings(hostname=url, model='test', max_context_chars=3000))
            with self.assertRaises(ServiceError) as caught:
                is_relevant(provider, snapshot, [turn], 'Поясните', lambda: None)
            self.assertEqual(caught.exception.code, 'CONTEXT_LIMIT')
            self.assertFalse(calls)

    def test_classifier_errors_are_not_verdicts(self):
        invalid = ['ALLOW', '{', '{}', 'true', '[]', '[["relevant",true]]', '{"relevant":"false"}',
                   '{"relevant":1}', '{"relevant":null}', '{"extra":0,"relevant":true}',
                   '{"relevant":false,"relevant":true}', None, {'relevant': True}]
        with provider_server() as (url, _, replies):
            provider = OpenAIProvider(Settings(hostname=url, model='test', api_key='test'))
            cases = [{'verdict': value} for value in invalid] + [
                {'reason': 'length', 'verdict': '{"relevant":true}'}, {'status': 503}]
            for reply in cases:
                with self.subTest(reply=reply):
                    replies.append(reply)
                    with self.assertRaises(ServiceError) as caught:
                        provider.relevant([], lambda: None)
                    self.assertEqual(caught.exception.status, grpc.StatusCode.UNAVAILABLE)
                    self.assertEqual(caught.exception.code, 'RELEVANCE_CHECK_UNAVAILABLE')

    @unittest.skipUnless(os.getenv('AI_TEST_PORT'), 'requires isolated PostgreSQL (--postgres)')
    def test_store_returns_every_turn_for_only_this_conversation_and_version(self):
        store = PostgresStore(lambda: connect(host='127.0.0.1', port=int(os.environ['AI_TEST_PORT']),
                              database='mis_ai', user='mis_ai_app', password=os.environ['AI_TEST_PASSWORD']), history_limit=1)
        req = request()
        snapshot = Snapshot.from_proto(req.snapshot)
        turns = [Turn(str(uuid7()), i, version, f'q{i}', f'a{i}', False, b'x'*32)
                 for i, version in enumerate([1, 2, 2, 2], start=1)]
        with store.transaction(str(uuid7())) as other:
            other.save(snapshot, turns[-1])
        with store.transaction(req.conversation_id) as tx:
            for turn in turns:
                tx.save(snapshot, turn)
            self.assertEqual(tx.history(2), tuple(turns[1:]))
            self.assertEqual(tx.history(3), ())
            self.assertEqual(tx.read().turns, (turns[-1],))
