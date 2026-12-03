"""Private gRPC facade. Statuses stream immediately; text only after validation."""
from time import monotonic
import grpc
import logging
from .domain import identifier
from contracts.grpc.v1 import ai_pb2 as api, ai_pb2_grpc as rpc
from .errors import ServiceError


logger = logging.getLogger(__name__)


def audit(request,stage,status):
    try:
        request_id = identifier(request.context.request_id)
    except ServiceError:
        request_id = 'invalid'
    logger.info('ai.rpc request_id=%s stage=%s status=%s',request_id,stage,status)


def cancellation_check(context,timeout):
    until = monotonic()+timeout
    def check():
        remaining = context.time_remaining()
        if monotonic()>=until or (remaining is not None and remaining<=0):
            raise ServiceError(grpc.StatusCode.DEADLINE_EXCEEDED,'DEADLINE_EXCEEDED')
        if not context.is_active():
            raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
    return check


class AiService(rpc.AiServiceServicer):
    def __init__(self,workflow,authorizer,settings):
        self.workflow,self.authorizer,self.settings = workflow,authorizer,settings

    def boundary(self,request,context):
        check = cancellation_check(context,self.settings.timeout)
        check()
        token = self.authorizer.authenticate(request,context)
        def authorize(snapshot,action):
            check()
            return self.authorizer.authorize(request,context,token,snapshot,action)
        return check,authorize

    def Chat(self,request,context):
        try:
            check,authorize = self.boundary(request,context)
            result = None
            for event in self.workflow.stream(request,authorize,check):
                audit(request,'generating','IN_PROGRESS')
                if 'completed' in event:
                    authorize(event['snapshot'],'getExplanation')
                    check()
                    result = event['completed']
            if result is None:
                raise ServiceError(grpc.StatusCode.UNAVAILABLE,'GENERATION_INCOMPLETE')
            audit(request,'completed','OK')
            return result
        except ServiceError as error:
            audit(request,'failed',error.status.name)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')

    def StreamChat(self,request,context):
        try:
            check,authorize = self.boundary(request,context)
            sequence = 0
            for event in self.workflow.stream(request,authorize,check):
                check()
                if 'state' in event:
                    audit(request,event['state'] if event['state'] in ('preparing','generating','validating') else 'processing','IN_PROGRESS')
                    sequence += 1
                    yield api.ChatEvent(sequence=sequence,state=event['state'])
                else:
                    result = event['completed']
                    for start in range(0,len(result.answer),256):
                        authorize(event['snapshot'],'getExplanation')
                        check()
                        sequence += 1
                        yield api.ChatEvent(sequence=sequence,delta=result.answer[start:start+256])
                    authorize(event['snapshot'],'getExplanation')
                    check()
                    sequence += 1
                    audit(request,'completed','OK')
                    yield api.ChatEvent(sequence=sequence,completed=result)
        except ServiceError as error:
            audit(request,'failed',error.status.name)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')

    def GetConversation(self,request,context):
        try:
            check,authorize = self.boundary(request,context)
            result = self.workflow.get(request,authorize,check)
            audit(request,'history','OK')
            return result
        except ServiceError as error:
            audit(request,'failed',error.status.name)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')
