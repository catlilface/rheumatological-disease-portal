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

    def generate(self,messages,check):
        async def generate(client):
            text,finished = '',False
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
                    text += choice.delta.content or ''
                    if len(text)>self.settings.max_output_tokens*16:
                        raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'OUTPUT_LIMIT')
            if not finished or not text.strip():
                raise ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_INCOMPLETE')
            return text
        return self.execute(generate,check,'PROVIDER_UNAVAILABLE')

    def validate(self,question,answer,check):
        async def validate(client):
            response = await client.chat.completions.create(model=self.settings.model,stream=False,max_tokens=8,
                messages=[{'role':'system','content':CHECK_PROMPT},{'role':'user','content':json.dumps(
                    {'question':question,'answer':answer},ensure_ascii=False)}])
            choice = response.choices[0]
            verdict = (choice.message.content or '').strip()
            if choice.finish_reason!='stop' or verdict not in ('ALLOW','BLOCK'):
                raise ServiceError(grpc.StatusCode.UNAVAILABLE,'SAFETY_CHECK_UNAVAILABLE')
            return verdict=='ALLOW'
        return self.execute(validate,check,'SAFETY_CHECK_UNAVAILABLE')
