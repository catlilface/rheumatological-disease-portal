"""Atomic dialogue turns; authorizer and cancellation policy are injected by RPC."""
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
import grpc
from google.protobuf.json_format import MessageToDict
from contracts.grpc.v1 import ai_pb2 as api
from .domain import Snapshot, Turn, identifier
from .errors import ServiceError
from .relevance import OFF_TOPIC_REPLY, is_relevant


def validate_context(request):
    identifier(request.conversation_id)
    identifier(request.context.request_id)
    identifier(request.context.actor.subject_id)
    identifier(request.context.actor.session_id)


def response(cid,turn):
    return api.ChatResponse(conversation_id=cid,revision=turn.revision,
                            answer=turn.answer,safety_refusal=turn.safety_refusal)


class ChatWorkflow:
    def __init__(self, store, graph, settings):
        self.store,self.graph,self.settings = store,graph,settings

    def stream(self, request, authorize, check):
        if not self.settings.enabled:
            raise ServiceError(grpc.StatusCode.FAILED_PRECONDITION,'AI_DISABLED')
        validate_context(request)
        if not request.message.strip() or len(request.message)>8000 or request.expected_revision>=2**63-1:
            raise ServiceError(grpc.StatusCode.INVALID_ARGUMENT,'INVALID_REQUEST')
        if request.ByteSize()>self.settings.max_context_chars*4:
            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'CONTEXT_LIMIT')
        supplied = Snapshot.from_proto(request.snapshot) if request.HasField('snapshot') else None
        if supplied and supplied.owner_subject_id!=request.context.actor.subject_id:
            raise ServiceError(grpc.StatusCode.PERMISSION_DENIED,'ACCESS_DENIED')
        # On reconnect BFF reloads the cabinet. Only the user's original intent
        # and immutable snapshot identify a retry, not the newly fetched facts.
        intent = api.ChatRequest()
        intent.CopyFrom(request)
        intent.ClearField('patient_facts')
        fingerprint = sha256(intent.SerializeToString(deterministic=True)).digest()
        check()
        with self.store.transaction(request.conversation_id,check) as tx:
            saved = tx.read()
            if saved and saved.snapshot.owner_subject_id!=request.context.actor.subject_id:
                raise ServiceError(grpc.StatusCode.NOT_FOUND,'CONVERSATION_NOT_FOUND')
            previous = tx.find_turn(request.context.request_id) if saved else None
            if previous:
                if previous.fingerprint!=fingerprint:
                    raise ServiceError(grpc.StatusCode.ABORTED,'REQUEST_ID_CONFLICT')
                snapshot = replace(saved.snapshot,version=previous.context_version)
                authorize(snapshot,'getExplanation')
                check()
                result = response(request.conversation_id,previous)
            else:
                revision = saved.revision if saved else 0
                if request.expected_revision!=revision:
                    raise ServiceError(grpc.StatusCode.ABORTED,'REVISION_CONFLICT')
                snapshot = supplied or (saved.snapshot if saved else None)
                if snapshot is None:
                    raise ServiceError(grpc.StatusCode.FAILED_PRECONDITION,'SNAPSHOT_REQUIRED')
                if saved and (snapshot.result_id!=saved.snapshot.result_id
                        or snapshot.version<saved.snapshot.version
                        or (snapshot.version==saved.snapshot.version and snapshot.canonical()!=saved.snapshot.canonical())):
                    raise ServiceError(grpc.StatusCode.ABORTED,'CONTEXT_VERSION_CONFLICT')
                authorize(snapshot,'requestExplanation')
                facts = MessageToDict(request.patient_facts)
                relevant = is_relevant(self.graph.provider,snapshot,tx.history(snapshot.version),request.message,check,facts)
                if relevant:
                    candidate = yield from self.generate(snapshot,saved.turns if saved else (),request.message,check,facts)
                check()
                authorize(snapshot,'getExplanation')
                check()
                if relevant:
                    turn = Turn(request.context.request_id,revision+1,snapshot.version,request.message,
                                candidate['answer'],candidate['safety_refusal'],fingerprint)
                    tx.save(snapshot,turn)
                    check()
                    result = response(request.conversation_id,turn)
                else:
                    result = api.ChatResponse(conversation_id=request.conversation_id,revision=revision,
                                              answer=OFF_TOPIC_REPLY,off_topic=True)
        # Previews are provisional. Only announce completion after commit.
        yield {'completed':result,'snapshot':snapshot}

    def generate(self,snapshot,turns,message,check,facts):
        candidate = None
        for event in self.graph.stream(snapshot,turns,message,check,facts):
            check()
            if 'answer' in event:
                candidate = event
            else:
                yield {**event,'snapshot':snapshot}
        if candidate is None:
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'GENERATION_INCOMPLETE')
        return candidate

    def get(self, request, authorize, check):
        validate_context(request)
        check()
        with self.store.transaction(request.conversation_id,check) as tx:
            saved = tx.read()
            if not saved or saved.snapshot.owner_subject_id!=request.context.actor.subject_id:
                raise ServiceError(grpc.StatusCode.NOT_FOUND,'CONVERSATION_NOT_FOUND')
            # Keep complete recent pairs within the default gRPC client limit.
            result = replace(saved,turns=()).to_proto()
            if result.ByteSize()>3*1024*1024:
                raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'HISTORY_LIMIT')
            for turn in reversed(saved.turns):
                encoded = turn.to_proto()
                if result.ByteSize()+encoded.ByteSize()+16>3*1024*1024:
                    break
                result.turns.insert(0,encoded)
            versions = {saved.snapshot.version,*[t.context_version for t in result.turns]}
            expirations = [authorize(replace(saved.snapshot,version=v),'getExplanation') for v in sorted(versions)]
            check()
        check()
        if min(expirations)<=datetime.now(UTC):
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'AUTHORIZATION_UNAVAILABLE')
        return result
