"""Best-effort binary GET/SET EX on Content's private Valkey network (RESP2)."""
import socket
from time import monotonic


MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = .25


class PublicCache:
    def __init__(self, host, port=6379):
        self.address = (host, port)

    def _command(self, *args):
        packet = [b'*%d\r\n' % len(args)]
        for arg in args:
            packet.extend((b'$%d\r\n' % len(arg), arg, b'\r\n'))
        deadline = monotonic() + TIMEOUT
        try:
            with socket.create_connection(self.address, timeout=TIMEOUT) as sock:
                def remaining():
                    left = deadline - monotonic()
                    if left <= 0:
                        raise TimeoutError
                    sock.settimeout(left)

                remaining()
                sock.sendall(b''.join(packet))
                reply = bytearray()
                while b'\r\n' not in reply:
                    remaining()
                    chunk = sock.recv(32)
                    if not chunk or len(reply) >= 32:
                        return None
                    reply.extend(chunk)
                header, _, body = reply.partition(b'\r\n')
                if not header.startswith(b'$') or not header[1:].isdigit():
                    return None  # Includes null bulk, SET acknowledgement and errors.
                size = int(header[1:])
                if size > MAX_BYTES:
                    return None
                while len(body) < size + 2:
                    remaining()
                    chunk = sock.recv(min(65536, size + 2 - len(body)))
                    if not chunk:
                        return None
                    body.extend(chunk)
                if len(body) == size + 2 and body.endswith(b'\r\n'):
                    return bytes(body[:-2])
        except OSError:
            pass  # The database is the only required dependency for a public read.
        return None

    def get(self, key):
        return self._command(b'GET', key.encode('ascii'))

    def put(self, key, body):
        if len(body) <= MAX_BYTES:
            self._command(b'SET', key.encode('ascii'), body, b'EX', b'300')
