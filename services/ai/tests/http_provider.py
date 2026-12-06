"""Local OpenAI-compatible test endpoint; no external model or credentials."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from time import sleep, monotonic


@contextmanager
def provider_server(address=('127.0.0.1', 0)):
    calls, replies = [], []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, self.headers.get('Authorization'), body))
            reply = replies.pop(0) if replies else {}
            sleep(reply.get('delay', 0))
            status = reply.get('status', 200)
            self.send_response(status)
            streaming = body.get('stream', False)
            self.send_header('Content-Type', 'text/event-stream' if streaming else 'application/json')
            self.end_headers()
            if 'started' in reply:
                reply['started'].set()
            try:
                if status != 200:
                    self.wfile.write(b'{"error":{"message":"secret provider detail","type":"test"}}')
                elif streaming:
                    until = monotonic()+reply.get('heartbeat_seconds',0)
                    while monotonic()<until:
                        self.wfile.write(b': keepalive\n\n')
                        self.wfile.flush()
                        sleep(.02)
                    for token in reply.get('tokens', ['Нейтральное ', 'пояснение.']):
                        delta = token if isinstance(token,dict) else {'content':token}
                        item = {'id':'test', 'object':'chat.completion.chunk', 'created':0,
                                'model':body['model'], 'choices':[{'index':0,'delta':delta,'finish_reason':None}]}
                        self.wfile.write(('data: '+json.dumps(item)+'\n\n').encode())
                        self.wfile.flush()
                    if 'before_finish' in reply and not reply['before_finish'].wait(4):
                        return  # Test client never received the expected preview.
                    if 'raw' in reply:
                        self.wfile.write(reply['raw'])
                    if reply.get('finish', True):
                        item = {'id':'test', 'object':'chat.completion.chunk', 'created':0,
                                'model':body['model'], 'choices':[{'index':0,'delta':{},
                                'finish_reason':reply.get('reason','stop')}]}
                        self.wfile.write(('data: '+json.dumps(item)+'\n\ndata: [DONE]\n\n').encode())
                else:
                    schema = body.get('response_format', {}).get('json_schema', {})
                    default = '{"relevant":true}' if schema.get('name') == 'relevance' else '{"verdict":"ALLOW"}'
                    payload = json.dumps({'id':'test', 'object':'chat.completion', 'created':0,
                        'model':body['model'], 'choices':[{'index':0,'finish_reason':reply.get('reason','stop'),
                        'message':{'role':'assistant','refusal':reply.get('refusal'),'content':reply.get('verdict',default)}}]}).encode()
                    if reply.get('slow_json'):
                        for byte in payload:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            sleep(.003)
                    else:
                        self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                if 'closed' in reply:
                    reply['closed'].set()
    server = ThreadingHTTPServer(address, Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1', calls, replies
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
