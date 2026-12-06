"""Decide whether the new question belongs to this screening-result conversation."""
import grpc
from .errors import ServiceError
from .model_context import format_model_context
from .prompts import RELEVANCE_PROMPT

OFF_TOPIC_REPLY = 'Похоже ваш запрос не относится к результату прохождения анкеты. Я могу отвечать только по этой теме'


def is_relevant(provider, snapshot, history, question, check, patient_facts=None):
    context = format_model_context(snapshot, patient_facts)
    messages = [{'role': 'system', 'content': RELEVANCE_PROMPT}, {'role': 'user', 'content': context}]
    for turn in history:
        messages.extend([{'role': 'user', 'content': turn.question}, {'role': 'assistant', 'content': turn.answer}])
    messages.append({'role': 'user', 'content': question})
    # Relevance requires every completed pair; never silently drop one to fit.
    if sum(len(m['content']) for m in messages) > provider.settings.max_context_chars:
        raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED, 'CONTEXT_LIMIT')
    return provider.relevant(messages, check)
