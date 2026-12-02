"""Exercise the v1 browser contract over loopback (stdlib only)."""
import argparse
import json
import sys
import time
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
from uuid import uuid4

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('origin')
parser.add_argument('--via-frontend', action='store_true', help='Test only routes exposed by the frontend proxy')
args = parser.parse_args()
origin = args.origin.rstrip('/')
url = urlsplit(origin)
# The cluster port-forward uses HTTP. Only replay this probe's own synthetic
# guest cookie over loopback; real browsers still require Secure cookies and TLS.
if url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost'):
    sys.exit('Expected an HTTP port-forward on loopback')
conn = HTTPConnection(url.hostname, url.port, timeout=10)
base = '/api/v1'
session = SimpleCookie()


def request(path, *, method='GET', data=None, status=200, extra=None):
    headers = {}
    if method in ('POST', 'DELETE'):
        headers.update({'Origin': origin, 'X-Portal-Request': '1', 'Idempotency-Key': str(uuid4())})
    if session:
        headers['Cookie'] = 'portal_session=' + session['portal_session'].value
    if path.startswith(base + '/auth/session') and 'portal_refresh' in session:
        headers['Cookie'] += '; portal_refresh=' + session['portal_refresh'].value
    headers.update(extra or {})
    if data is not None:
        headers['Content-Type'] = 'application/json'
    conn.request(method, path, body=json.dumps(data).encode() if data is not None else None, headers=headers)
    response = conn.getresponse()
    body = response.read()
    if isinstance(status, tuple):
        assert response.status in status, (method, path, response.status)
        return response.status, body
    assert response.status == status, (method, path, response.status)
    return response.headers, body


def get(path):
    return json.loads(request(path)[1])


def command(path, data):
    headers, body = request(path, method='POST', data=data, status=202)
    location = json.loads(body)['status_url']
    assert location == headers['Location'] and location.startswith(base + '/operations/')
    # An ack from Kafka is not yet a committed domain operation. Poll the
    # same receipt, never retry the command with a new key.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        code, raw = request(location, status=(200, 404))
        if code == 200:
            op = json.loads(raw)
            if op['state'] == 'succeeded':
                return {r['resource_type']: r['resource_id'] for r in op['resources']}
            assert op['state'] in ('accepted', 'pending', 'processing'), (op['state'], op.get('error', {}).get('code'))
        time.sleep(.15)
    raise TimeoutError('Owner did not commit operation')


# /health is private to the BFF; Compose checks it before the frontend probe runs.
if not args.via_frontend:
    assert get('/health') == {'status': 'ok'}
survey = get(base + '/surveys/example')
assert any(q['code'] == 'В1' for b in survey['blocks'] for q in b['questions'])
headers, _ = request(base + '/auth/guest-sessions', method='POST', status=201)
for cookie in headers.get_all('Set-Cookie'):
    session.load(cookie)
assert session['portal_session']['secure'] and session['portal_session']['httponly']

start = {key: survey[key] for key in ('survey_id', 'weights_version', 'disclaimer_version')}
sid = command(base + '/screenings', dict(start, disclaimer_accepted=True))['screening']
path = base + '/screenings/' + sid
command(path + '/answers', {'expected_session_version': get(path)['version'], 'question_code': 'В1', 'value': True})
result = get(path + '/results')
assert result['red_flag'] and result['score'] is None
ref = {key: result[key] for key in ('result_id', 'version')}
rid = command(base + '/reports', {'kind': 'screening', 'result': ref})['report']
report = get(base + '/reports/' + rid)
assert report['download_url'] == base + '/reports/' + rid + '/pdf'
headers, pdf = request(report['download_url'])
assert headers['Content-Type'] == 'application/pdf' and pdf.startswith(b'%PDF-')
articles = base + '/knowledge-base/articles'
slug = get(articles)['items'][0]['slug']
assert get(articles + '/' + slug)['body_markdown']
# Identity lives in the cookie, not in a URL, JSON, or an arbitrary header.
auth = base + '/auth/session'
victim = session['portal_session'].value
session.clear()
request(auth, status=401, extra={'X-User-ID': sid})
headers, body = request(base + '/auth/guest-sessions', method='POST', data={'ownerSubjectId': sid}, status=201)
assert json.loads(body)['kind'] == 'guest' and b'token' not in body
for item in headers.get_all('Set-Cookie'):
    session.load(item)
request(report['download_url'], status=404, extra={'X-User-ID': sid})
old_refresh = session['portal_refresh'].value
key = {'Idempotency-Key': str(uuid4())}
headers, _ = request(auth + '/refresh', method='POST', extra=key)
for item in headers.get_all('Set-Cookie'):
    session.load(item)
assert session['portal_refresh'].value != old_refresh
assert get(auth)['roles'] == []
request(auth + '/refresh', method='POST', status=401, extra={**key, 'Cookie': 'portal_refresh=' + old_refresh})
request(auth, status=401)  # replay also invalidated the winner's access and refresh
request(auth + '/refresh', method='POST', status=401)
request(report['download_url'], extra={'Cookie': 'portal_session=' + victim})
headers, _ = request(auth, method='DELETE', status=204, extra={'Cookie': 'portal_session=' + victim})
assert len(headers.get_all('Set-Cookie')) == 2
request(report['download_url'], status=401, extra={'Cookie': 'portal_session=' + victim})
conn.close()
print('OK: guest screening/PDF, owner isolation, refresh replay and immediate logout')
