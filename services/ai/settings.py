"""Validated environment settings; credentials never appear in repr/errors."""
from dataclasses import dataclass, field
import math
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    hostname: str = ''
    model: str = ''
    api_key: str = field(default='', repr=False)
    timeout: float = 45
    max_output_tokens: int = 1024
    max_history_pairs: int = 10
    max_context_chars: int = 24000

    @classmethod
    def from_environ(cls, env):
        try:
            enabled = env.get('AI_ENABLED', 'false').lower()
            if enabled not in ('true', 'false'):
                raise ValueError
            host = env.get('AI_API_HOSTNAME', '').strip().rstrip('/')
            model = env.get('AI_MODEL', '').strip()
            key = env.get('AI_API_KEY', '').strip()
            parsed = urlsplit(host)
            if enabled == 'true' and (not model or not key or parsed.scheme not in ('http', 'https')
                    or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError
            timeout = float(env.get('AI_REQUEST_TIMEOUT_SECONDS', '45'))
            tokens = int(env.get('AI_MAX_OUTPUT_TOKENS', '1024'))
            history = int(env.get('AI_MAX_HISTORY_PAIRS', '10'))
            chars = int(env.get('AI_MAX_CONTEXT_CHARS', '24000'))
            if (not math.isfinite(timeout) or not .1 <= timeout <= 300 or not 1 <= tokens <= 8192
                    or not 1 <= history <= 100 or not 2048 <= chars <= 200000):
                raise ValueError
            return cls(enabled == 'true', host, model, key, timeout, tokens, history, chars)
        except (ValueError, TypeError):
            raise ValueError('Invalid AI configuration') from None
