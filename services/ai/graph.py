"""Explicit generation stages. Only validated content reaches the custom stream."""
import json
from typing import TypedDict
import grpc
from langgraph.config import get_stream_writer
from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context
from .errors import ServiceError
from .prompts import SYSTEM_PROMPT, SAFE_REFUSAL


class State(TypedDict, total=False):
    snapshot: object
    turns: tuple
    question: str
    check: object
    messages: list
    candidate: str
    answer: str
    safety_refusal: bool


class ExplanationGraph:
    def __init__(self, provider, settings):
        self.provider, self.settings = provider, settings
        graph = StateGraph(State)
        graph.add_node('prepare_context',self.prepare)
        graph.add_node('generate',self.generate)
        graph.add_node('validate_output',self.validate)
        graph.add_edge(START,'prepare_context')
        graph.add_edge('prepare_context','generate')
        graph.add_edge('generate','validate_output')
        graph.add_edge('validate_output',END)
        self.graph = graph.compile()

    def prepare(self, state):
        state['check']()
        get_stream_writer()({'state':'preparing'})
        snap = state['snapshot']
        # Do not send owner/result IDs or session credentials to the model.
        context = json.dumps({'questionnaire':snap.questionnaire,'result':snap.result},
                             ensure_ascii=False,sort_keys=True,allow_nan=False)
        messages = [{'role':'system','content':SYSTEM_PROMPT},{'role':'user','content':context}]
        question = {'role':'user','content':state['question']}
        size = sum(len(m['content']) for m in [*messages,question])
        if size > self.settings.max_context_chars:
            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED,'CONTEXT_LIMIT')
        history = []
        turns = [t for t in state['turns'] if t.context_version == snap.version]
        for turn in reversed(turns[-self.settings.max_history_pairs:]):
            pair = [{'role':'user','content':turn.question},{'role':'assistant','content':turn.answer}]
            pair_size = sum(len(m['content']) for m in pair)
            if size + pair_size > self.settings.max_context_chars:
                break
            history = pair + history
            size += pair_size
        return {'messages':messages+history+[question]}

    def generate(self, state):
        state['check']()
        get_stream_writer()({'state':'generating'})
        return {'candidate':self.provider.generate(state['messages'],state['check'])}

    def validate(self, state):
        state['check']()
        get_stream_writer()({'state':'validating'})
        allowed = self.provider.validate(state['question'],state['candidate'],state['check'])
        result = {'answer':state['candidate'] if allowed else SAFE_REFUSAL,'safety_refusal':not allowed}
        get_stream_writer()(result)
        return result

    def stream(self, snapshot, turns, question, check):
        # Medical context must not escape through environment-enabled tracing.
        with tracing_context(enabled=False):
            yield from self.graph.stream({'snapshot':snapshot,'turns':tuple(turns),'question':question,'check':check},
                                         stream_mode='custom')
