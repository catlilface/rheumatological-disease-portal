"""Synthetic model for isolated container smoke test only."""
from threading import Event
from .http_provider import provider_server

if __name__ == '__main__':
    with provider_server(('0.0.0.0',9000)):
        Event().wait()
