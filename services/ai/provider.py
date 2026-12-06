"""OpenAI-compatible adapter with absolute deadlines and active HTTP cancellation."""
import asyncio
import json
import logging
import grpc
from openai import AsyncOpenAI, OpenAIError, APITimeoutError
from .errors import ServiceError
from .prompts import CHECK_PROMPT


class OpenAIProvider:
    def __init__(self,settings):
        self.settings = settings
        # SDK debug logging includes request bodies, even when headers are redacted.
        for name in ('openai',*tuple(logging.Logger.manager.loggerDict)):
            if name=='openai' or name.startswith('openai.'):
                logger = logging.getLogger(name)
                logger.disabled = True
                logger.setLevel(logging.CRITICAL+1)

    def __enter__(self):
        return self

    def __exit__(self,*_):
        return None

    def execute(self,operation,check,error_code):
        check()
        async def bounded():
            async def monitor():
                while True:
                    check()
                    await asyncio.sleep(.025)
            async def request():
                # A client belongs to this loop and is always closed on cancellation.
                async with AsyncOpenAI(base_url=self.settings.hostname,api_key=self.settings.api_key,
                                       timeout=self.settings.timeout,max_retries=0) as client:
                    return await operation(client)
            async with asyncio.timeout(self.settings.timeout):
                task = asyncio.create_task(request())
                watcher = asyncio.create_task(monitor())
                try:
                    done,_ = await asyncio.wait((task,watcher),return_when=asyncio.FIRST_COMPLETED)
                    if watcher in done:
                        watcher.result()
                    result = task.result()
                    check()
                    return result
                finally:
                    task.cancel()
                    watcher.cancel()
                    await asyncio.gather(task,watcher,return_exceptions=True)
        try:
            return asyncio.run(bounded())
        except (APITimeoutError,TimeoutError):
            raise ServiceError(grpc.StatusCode.DEADLINE_EXCEEDED,'PROVIDER_TIMEOUT') from None
        except (OpenAIError,OSError,ValueError,TypeError,AttributeError,IndexError):
            raise ServiceError(grpc.StatusCode.UNAVAILABLE,error_code) from None

    def generate(self,messages,check,on_chunk):
        async def generate(client):
            size,has_answer,finished = 0,False,False
            stream = await client.chat.completions.create(model=self.settings.model,messages=messages,
                                    max_tokens=self.settings.max_output_tokens,stream=True)
            async with stream:
                async for chunk in stream:
                    check()
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    if choice.finish_reason=='length':
                        raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'OUTPUT_LIMIT')
                    if choice.finish_reason:
                        if choice.finish_reason!='stop':
                            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_UNAVAILABLE')
                        finished = True
                    delta = choice.delta
                    reasoning = getattr(delta,'reasoning_content',None) or getattr(delta,'reasoning',None)
                    for kind,text in (('thinking',reasoning),('delta',delta.content)):
                        if not text:
                            continue
                        if not isinstance(text,str):
                            raise ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_UNAVAILABLE')
                        size += len(text)
                        if size>self.settings.max_output_tokens*16:
                            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'OUTPUT_LIMIT')
                        if kind=='delta' and text.strip():
                            has_answer = True
                        # Validation may open another HTTP request. Keep the generation
                        # deadline/cancellation watcher running and propagate graph context.
                        await asyncio.to_thread(on_chunk,kind,text)
            if not finished or not has_answer:
                raise ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_INCOMPLETE')
        return self.execute(generate,check,'PROVIDER_UNAVAILABLE')

    def validate(self,question,answer,check):
        async def validate(client):
            schema = {'type':'object','properties':{'verdict':{'type':'string','enum':['ALLOW','BLOCK']}},
                      'required':['verdict'],'additionalProperties':False}
            response = await client.chat.completions.create(model=self.settings.model,stream=False,max_tokens=64,temperature=0,
                response_format={'type':'json_schema','json_schema':{'name':'safety','strict':True,'schema':schema}},
                messages=[{'role':'system','content':CHECK_PROMPT},{'role':'user','content':json.dumps(
                    {'question':question,'answer':answer},ensure_ascii=False) +
                    '\nВерни только JSON: {"verdict":"ALLOW"} или {"verdict":"BLOCK"}. Без Markdown.'}])
            choice, = response.choices
            if choice.finish_reason!='stop' or choice.message.refusal:
                raise ValueError
            fields = json.loads(choice.message.content, object_pairs_hook=tuple)
            if fields not in ((('verdict','ALLOW'),), (('verdict','BLOCK'),)):
                raise ValueError
            return fields == (('verdict','ALLOW'),)
        return self.execute(validate,check,'SAFETY_CHECK_UNAVAILABLE')

    def relevant(self, messages, check):
        async def classify(client):
            schema = {'type': 'object', 'properties': {'relevant': {'type': 'boolean'}},
                      'required': ['relevant'], 'additionalProperties': False}
            response = await client.chat.completions.create(
                model=self.settings.model, messages=messages, stream=False, max_tokens=32, temperature=0,
                response_format={'type': 'json_schema', 'json_schema': {'name': 'relevance', 'strict': True, 'schema': schema}})
            choice, = response.choices
            if choice.finish_reason != 'stop' or choice.message.refusal or not isinstance(choice.message.content, str):
                raise ValueError
            # Preserve object pairs so duplicate keys cannot hide a conflicting verdict.
            fields = json.loads(choice.message.content, object_pairs_hook=tuple)
            if not isinstance(fields, tuple) or len(fields) != 1:
                raise ValueError
            key, value = fields[0]
            if key != 'relevant' or type(value) is not bool:
                raise ValueError
            return value
        return self.execute(classify, check, 'RELEVANCE_CHECK_UNAVAILABLE')
