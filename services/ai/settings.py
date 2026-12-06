"""Immutable provider configuration. The public RPC view never contains the key."""
from dataclasses import dataclass, field, replace
import math
from urllib.parse import urlsplit
from contracts.grpc.v1 import ai_pb2 as api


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

    def public(self,has_api_key=None):
        return api.AISettings(enabled=self.enabled,hostname=self.hostname,model=self.model,
            has_api_key=bool(self.api_key) if has_api_key is None else has_api_key,timeout_seconds=self.timeout,max_output_tokens=self.max_output_tokens,
            max_history_pairs=self.max_history_pairs,max_context_chars=self.max_context_chars)

    @classmethod
    def from_update(cls, request, previous):
        values = request.settings
        preserve = previous.has_api_key and not request.HasField('api_key')
        updated = cls(values.enabled,values.hostname,values.model,request.api_key,values.timeout_seconds,
            values.max_output_tokens,values.max_history_pairs,values.max_context_chars).validated(preserve_key=preserve)
        # Never forward an existing credential to a newly selected provider.
        if preserve and updated.hostname != previous.hostname:
            raise ValueError('Invalid AI configuration')
        return updated

    def validated(self,*,preserve_key=False):
        try:
            host = self.hostname.strip().rstrip('/')
            model = self.model.strip()
            key = self.api_key
            parsed = urlsplit(host)
            if (len(host)>2048 or len(model)>256 or len(key)>8192
                    or any(not c.isprintable() or c.isspace() for c in host+key)
                    or not key.isascii() or not all(c.isprintable() for c in model)
                    or (host and (parsed.scheme not in ('http','https') or not parsed.hostname
                        or parsed.username is not None or parsed.port == 0 or any(c in host for c in ('?','#','\\'))))
                    or (self.hostname.strip() and not host)
                    or (self.enabled and not (host and model and (key or preserve_key)))
                    or not math.isfinite(self.timeout) or not .1 <= self.timeout <= 300
                    or not 1 <= self.max_output_tokens <= 8192 or not 1 <= self.max_history_pairs <= 100
                    or not 2048 <= self.max_context_chars <= 200000):
                raise ValueError
            return replace(self,hostname=host,model=model)
        except ValueError:
            raise ValueError('Invalid AI configuration') from None
