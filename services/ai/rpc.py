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
    def __init__(self,workflow_factory,authorizer,store):
        self.workflow_factory,self.authorizer,self.store = workflow_factory,authorizer,store

    def boundary(self,request,context):
        token = self.authorizer.authenticate(request,context)
        settings = self.store.settings()
        check = cancellation_check(context,settings.timeout)
        check()
        def authorize(snapshot,action):
            check()
            return self.authorizer.authorize(request,context,token,snapshot,action)
        return check,authorize,self.workflow_factory(settings)

    def GetAISettings(self,request,context):
        return self._settings(request,context,False)

    def UpdateAISettings(self,request,context):
        return self._settings(request,context,True)

    def _settings(self,request,context,update):
        try:
            self.authorizer.authenticate(request,context,admin=True)
            if update:
                try:
                    settings = self.store.update_settings(request)
                except ValueError:
                    raise ServiceError(grpc.StatusCode.INVALID_ARGUMENT,'INVALID_AI_SETTINGS') from None
            else:
                settings = self.store.public_settings()
            audit(request,'update_settings' if update else 'get_settings','OK')
            return settings
        except ServiceError as error:
            audit(request,'failed',error.status.name)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')

    def Chat(self,request,context):
        try:
            check,authorize,workflow = self.boundary(request,context)
            result = None
            for event in workflow.stream(request,authorize,check):
                if event.get('state')=='generating':
                    audit(request,'generating','IN_PROGRESS')
                elif 'completed' in event:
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
            check,authorize,workflow = self.boundary(request,context)
            sequence = 0
            for event in workflow.stream(request,authorize,check):
                check()
                sequence += 1
                if 'state' in event:
                    audit(request,event['state'] if event['state'] in ('preparing','generating','validating') else 'processing','IN_PROGRESS')
                    yield api.ChatEvent(sequence=sequence,state=event['state'])
                else:
                    authorize(event['snapshot'],'getExplanation')
                    check()
                    if 'completed' in event:
                        audit(request,'completed','OK')
                        yield api.ChatEvent(sequence=sequence,completed=event['completed'])
                    elif 'thinking' in event:
                        yield api.ChatEvent(sequence=sequence,thinking=event['thinking'])
                    else:
                        yield api.ChatEvent(sequence=sequence,delta=event['delta'])
        except ServiceError as error:
            # Internal reason codes only; never log a provider response or patient text.
            audit(request,'failed',error.status.name + ' reason=' + error.code)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')

    def GetConversation(self,request,context):
        try:
            check,authorize,workflow = self.boundary(request,context)
            result = workflow.get(request,authorize,check)
            audit(request,'history','OK')
            return result
        except ServiceError as error:
            audit(request,'failed',error.status.name)
            context.abort(error.status,error.code)
        except Exception:
            audit(request,'failed','UNAVAILABLE')
            context.abort(grpc.StatusCode.UNAVAILABLE,'AI_UNAVAILABLE')
