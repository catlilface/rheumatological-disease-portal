from uuid import uuid7
from contracts.grpc.v1 import ai_pb2 as api
from services.ai.settings import Settings


def request(**overrides):
    req = api.ChatRequest(conversation_id=str(uuid7()), message='Что означает термин?')
    req.context.request_id = str(uuid7())
    req.context.actor.subject_id = str(uuid7())
    req.context.actor.session_id = str(uuid7())
    req.snapshot.result_id = str(uuid7())
    req.snapshot.version = 1
    req.snapshot.owner_subject_id = req.context.actor.subject_id
    req.snapshot.questionnaire.update({'weights_version':'initial-weights'})
    req.snapshot.result.update({'score':0,'risk_level':'low'})
    for key, value in overrides.items():
        setattr(req,key,value)
    return req


class Model:
    settings = Settings()
    def __init__(self):
        self.messages = []
        self.relevance_messages = []
        self.on_topic = True
        self.answer = 'Термин поясняет длительность ощущения скованности.'
        self.chunks = []
        self.allowed = True
        self.fail = None
    def generate(self, messages, check, on_chunk):
        check()
        self.messages.append(messages)
        if self.fail:
            raise self.fail
        for kind,text in self.chunks or [('delta',self.answer)]:
            on_chunk(kind,text)
    def relevant(self, messages, check):
        check()
        self.relevance_messages.append(messages)
        return self.on_topic
    def validate(self, question, answer, check):
        check()
        return self.allowed
