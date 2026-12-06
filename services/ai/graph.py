"""Explicit generation stages. Only validated content reaches the custom stream."""
from collections import deque
import json
import re
from threading import Event
from typing import TypedDict
import grpc
from langgraph.config import get_stream_writer
from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context
from .errors import ServiceError
from .prompts import SYSTEM_PROMPT, SAFE_REFUSAL


# Flush at a provider chunk boundary (only inline channel markers split a chunk).
SEGMENT_CHARS = 256
THINK_TAGS = ('<think>', '</think>')
# Some Gemma-compatible servers include their end-of-turn marker in the final content delta.
END_TAGS = ('<end_of_turn>', '<turn|>')
MODEL_TAGS = THINK_TAGS + END_TAGS
TAG_PREFIXES = tuple(tag[:i] for tag in MODEL_TAGS for i in range(1,len(tag))) + ('< ', '<\t')
# Only literal numeric comparisons may start with '<' outside a tag. An
# unrecognized opener (e.g. '< think>') must not turn its contents into an answer.
TAG = re.compile('|'.join(map(re.escape,MODEL_TAGS)) + r'|<(?![ \t]?[=0-9])',re.IGNORECASE | re.ASCII)


class Blocked(Exception):
    """Malformed channel markup: the answer cannot be separated from reasoning."""


class UnsafeText(Exception):
    """The safety checker explicitly rejected a candidate prefix."""


def ends_sentence(text):
    tail = text.rstrip().rstrip('»”"’)]*_`')
    return tail.endswith(('.', '!', '?', '…')) and not re.search(r'(?:^|\n)[ \t]*[0-9]{1,9}\.$',tail)


class InlineThinking:
    """Demultiplex <think> tags without re-chunking the surrounding provider text."""
    def __init__(self):
        self.held = deque()
        self.inside = False
        self.ended = False

    def take(self,size):
        part = self.held.popleft()
        if len(part)>size:
            self.held.appendleft(part[size:])
            return part[:size]
        return part

    def feed(self,text,emit,flush):
        if self.ended:
            if text.strip():
                raise Blocked
            return
        self.held.append(text)
        window = ''.join(self.held)
        tail = window[-max(map(len,MODEL_TAGS)):].lower()
        partial = next((len(p) for p in TAG_PREFIXES if tail.endswith(p)),0)
        end = len(window)-partial
        pos = 0
        for match in TAG.finditer(window,0,end):
            expected = '</think>' if self.inside else '<think>'
            tag = match.group().lower()
            if tag in END_TAGS:
                if self.inside or window[match.end():].strip():
                    raise Blocked
            elif tag!=expected:
                raise Blocked
            while pos<match.start():
                part = self.take(match.start()-pos)
                emit('thinking' if self.inside else 'delta',part)
                pos += len(part)
            flush()
            if tag in END_TAGS:
                self.held.clear()
                self.ended = True
                return
            while pos<match.end():
                pos += len(self.take(match.end()-pos))
            self.inside = not self.inside

        # Hold only the original chunks touched by an ambiguous tag suffix (at
        # most one model marker of lookahead). A literal comparison keeps its boundaries.
        while self.held and pos+len(self.held[0])<=end:
            part = self.held.popleft()
            emit('thinking' if self.inside else 'delta',part)
            pos += len(part)


class State(TypedDict, total=False):
    snapshot: object
    turns: tuple
    question: str
    check: object
    messages: list
    answer: str
    safety_refusal: bool


class ExplanationGraph:
    def __init__(self, provider, settings):
        self.provider, self.settings = provider, settings
        graph = StateGraph(State)
        graph.add_node('prepare_context',self.prepare)
        graph.add_node('generate',self.generate)
        graph.add_edge(START,'prepare_context')
        graph.add_edge('prepare_context','generate')
        graph.add_edge('generate',END)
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
        check,write = state['check'],get_stream_writer()
        check()
        write({'state':'generating'})
        approved = {'thinking':'','delta':''}
        pending = []
        channel = None
        last_complete = ''

        def flush():
            nonlocal last_complete
            if not pending:
                return
            check()
            if not any(approved.values()):
                write({'state':'validating'})
            addition = ''.join(pending)
            prefix = approved[channel] + addition
            # Trailing layout is not a new candidate: don't reclassify the same text.
            if addition.strip() and not self.provider.validate(state['question'],prefix,check):
                raise UnsafeText
            approved[channel] = prefix
            if channel=='delta' and ends_sentence(prefix):
                last_complete = prefix.rstrip()
            for text in pending:
                check()
                write({channel:text})
            pending.clear()

        def buffer(kind,text):
            nonlocal channel
            if channel!=kind:
                flush()
                channel = kind
            pending.append(text)
            # Check a heading/list marker together with its body, not as a standalone
            # medical answer. Keep the size bound for long paragraphs without punctuation.
            segment = ''.join(pending)
            if ends_sentence(segment) or len(segment)>=SEGMENT_CHARS:
                flush()

        inline = InlineThinking()
        def on_chunk(kind,text):
            if kind=='delta' or inline.ended:
                inline.feed(text,buffer,flush)
            else:
                buffer(kind,text)

        try:
            self.provider.generate(state['messages'],check,on_chunk)
            if inline.inside or inline.held:
                raise Blocked
            flush()  # A clean finish also validates any suffix without punctuation.
            if not approved['delta'].strip():
                raise ServiceError(grpc.StatusCode.UNAVAILABLE,'PROVIDER_INCOMPLETE')
            result = {'answer':approved['delta'],'safety_refusal':False}
        except UnsafeText:
            # Never commit the blocked suffix, reasoning, or a mid-sentence preview.
            # Check the shorter answer on its own; errors still abort the transaction.
            keep = last_complete and self.provider.validate(state['question'],last_complete,check)
            result = {'answer':last_complete if keep else SAFE_REFUSAL,'safety_refusal':True}
        except Blocked:
            result = {'answer':SAFE_REFUSAL,'safety_refusal':True}
        write(result)
        return result

    def stream(self, snapshot, turns, question, check):
        stopped = Event()
        def active():
            if stopped.is_set():
                raise ServiceError(grpc.StatusCode.CANCELLED,'CANCELLED')
            check()

        # Medical context must not escape through environment-enabled tracing.
        with tracing_context(enabled=False):
            events = self.graph.stream({'snapshot':snapshot,'turns':tuple(turns),'question':question,'check':active},
                                       stream_mode='custom')
            try:
                for event in events:
                    yield event
            finally:
                # LangGraph runs the node in a worker. Cancel its HTTP requests
                # before joining it if the consumer stops (e.g. IAM revoked access).
                stopped.set()
                events.close()
