"""AI-owned snapshots and completed turns; no transport credentials."""
from dataclasses import dataclass
import json
from uuid import UUID
import grpc
from google.protobuf.json_format import MessageToDict
from contracts.grpc.v1 import ai_pb2 as api
from .errors import ServiceError


def identifier(value):
    try:
        parsed = UUID(value)
        if parsed.version != 7 or str(parsed) != value:
            raise ValueError
        return str(parsed)
    except (ValueError, TypeError, AttributeError):
        raise ServiceError(grpc.StatusCode.INVALID_ARGUMENT, 'INVALID_IDENTIFIER') from None


@dataclass(frozen=True)
class Snapshot:
    result_id: str
    version: int
    owner_subject_id: str
    questionnaire: dict
    result: dict

    @classmethod
    def from_proto(cls, value):
        result_id, owner = identifier(value.result_id), identifier(value.owner_subject_id)
        if not 1 <= value.version < 2**63 or not value.HasField('questionnaire') or not value.HasField('result'):
            raise ServiceError(grpc.StatusCode.INVALID_ARGUMENT, 'INVALID_SNAPSHOT')
        try:
            questionnaire, result = MessageToDict(value.questionnaire), MessageToDict(value.result)
            json.dumps([questionnaire,result], allow_nan=False)
        except ValueError:
            raise ServiceError(grpc.StatusCode.INVALID_ARGUMENT, 'INVALID_SNAPSHOT') from None
        return cls(result_id, value.version, owner, questionnaire, result)

    def to_dict(self):
        return {'result_id':self.result_id,'version':self.version,'owner_subject_id':self.owner_subject_id,
                'questionnaire':self.questionnaire,'result':self.result}

    def canonical(self):
        return json.dumps(self.to_dict(),sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':'))

    def to_proto(self):
        p = api.Snapshot(result_id=self.result_id,version=self.version,owner_subject_id=self.owner_subject_id)
        p.questionnaire.update(self.questionnaire)
        p.result.update(self.result)
        return p


@dataclass(frozen=True)
class Turn:
    request_id: str
    revision: int
    context_version: int
    question: str
    answer: str
    safety_refusal: bool
    fingerprint: bytes

    def to_proto(self):
        return api.Turn(request_id=self.request_id,revision=self.revision,context_version=self.context_version,
                        question=self.question,answer=self.answer,safety_refusal=self.safety_refusal)


@dataclass(frozen=True)
class Conversation:
    conversation_id: str
    revision: int
    snapshot: Snapshot
    turns: tuple[Turn, ...] = ()

    def to_proto(self):
        return api.Conversation(conversation_id=self.conversation_id,revision=self.revision,
                                snapshot=self.snapshot.to_proto(),turns=[t.to_proto() for t in self.turns])
