import unittest
from contracts.grpc.v1 import ai_pb2 as api


class ContractTests(unittest.TestCase):
    def test_snapshot_and_revision_survive_wire(self):
        req = api.ChatRequest(conversation_id='conversation', expected_revision=3,
                              message='Поясните термин')
        req.snapshot.version = 2
        req.snapshot.questionnaire.update({'morning_stiffness': True})
        other = api.ChatRequest.FromString(req.SerializeToString())
        self.assertEqual(other.expected_revision, 3)
        self.assertEqual(other.snapshot.questionnaire['morning_stiffness'], True)
        self.assertEqual(other.snapshot.version, 2)
        self.assertFalse(api.ChatRequest().HasField('snapshot'))

    def test_stream_payload_is_exclusive(self):
        event = api.ChatEvent(sequence=1, state='generating')
        event.delta = 'пояснение'
        self.assertEqual(event.WhichOneof('payload'), 'delta')
        self.assertEqual(event.state, '')
        event.completed.answer = 'готово'
        self.assertEqual(event.WhichOneof('payload'), 'completed')
