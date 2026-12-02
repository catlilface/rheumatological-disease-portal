"""Loopback-only acceptance test for run_vertical.sh; all form data is synthetic."""
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
import subprocess
from secrets import token_urlsafe
import sys
import time
from uuid import uuid4


def run(port, empty=False, pdf_probe=None):
    token = ''

    def http(method, path, body=None, key=None):
        client = HTTPConnection('127.0.0.1', port, timeout=8)
        try:
            client.request(method, '/api/v1' + path, json.dumps(body) if body is not None else None, {
                'Origin': f'http://127.0.0.1:{port}', 'X-Portal-Request': '1', 'Content-Type': 'application/json',
                'Idempotency-Key': key or str(uuid4()), 'Cookie': 'portal_session=' + token})
            response = client.getresponse()
            data = response.read()
            cookies = SimpleCookie()
            for v in response.headers.get_all('Set-Cookie', []):
                cookies.load(v)
            return response.status, json.loads(data) if data else None, cookies
        finally:
            client.close()

    def get(path):
        status, data, _ = http('GET', path)
        assert status == 200, (path, status, data.get('code'))
        return data

    def command(path, body, expected='succeeded', key=None):
        status, receipt, _ = http('POST', path, body, key)
        assert status == 202, (path, status, receipt.get('code'))
        uri = receipt['status_url'].removeprefix('/api/v1')
        for _ in range(120):
            status, op, _ = http('GET', uri)
            if status == 200:
                assert op['state'] == expected, op.get('error', {}).get('code')
                return op
            assert status == 404, (status, op.get('code'))
            time.sleep(.25)
        raise AssertionError('Operation not committed')

    if empty:
        status, problem, _ = http('GET', '/surveys/current')
        assert (status, problem['code']) == (404, 'NOT_FOUND')
        return
    survey = get('/surveys/current')
    assert (survey['survey_id'], survey['thresholds_status']) == ('example', 'draft')
    status, _, cookies = http('POST', '/auth/registrations', {'email': f'{uuid4()}@example.test',
        'password': token_urlsafe(24), 'medical_data_consent': {'version': 'demo-medical-v1', 'accepted': True}})
    assert status == 201
    token = cookies['portal_session'].value
    body = {k: survey[k] for k in ('survey_id', 'weights_version', 'disclaimer_version')}
    body['disclaimer_accepted'] = True
    key = str(uuid4())
    op = command('/screenings', body, key=key)
    assert command('/screenings', body, key=key) == op
    session = '/screenings/' + op['resources'][0]['resource_id']
    cmd = {'expected_session_version': 1, 'question_code': 'В1', 'value': True}
    command(session + '/answers', cmd)
    snap = get(session + '/results')
    assert snap['risk_level'] == 'red_flag' and snap['score'] is None
    assert command(session + '/answers', cmd, 'rejected')['error']['code'] == 'SESSION_VERSION_CONFLICT'
    command(session + '/continuations', {'expected_session_version': 2})
    command(session + '/completions', {'expected_session_version': 3})
    assert get(session)['status'] == 'completed'
    exact = '/results/' + snap['result_id'] + '/versions/1'
    assert get(exact) == snap
    if pdf_probe:
        project, leaf = pdf_probe
        root = Path(leaf).parent.parent
        subprocess.run(['docker', 'run', '--rm', '-i', '--network', project + '_rpc',
                        '-v', f'{root}/portal-tls-v3/bff:/test-tls/bff:ro',
                        '-v', f'{leaf}:/test-tls/documents:ro', project + '-screening',
                        'python', '-m', 'service.tests.pdf_probe'], text=True, check=True,
                       input=json.dumps([token, {'result_id': snap['result_id'], 'version': 1}]))
    assert http('GET', exact[:-1] + '3')[0] == 404
    history = get('/me/screening-results?limit=1&offset=1')
    assert history['total'] == 2 and history['items'] == [snap]
    other = command('/screenings', body)['resources'][0]['resource_id']
    command(f'/screenings/{other}/abandonments', {'expected_session_version': 1})
    assert get(f'/screenings/{other}')['status'] == 'abandoned'
    status, _, cookies = http('POST', '/auth/guest-sessions')
    assert status == 201
    token = cookies['portal_session'].value
    assert http('GET', exact)[0] in (403, 404)
    assert http('GET', '/me/screening-results')[0] == 403
    print('PASS: durable signed command journey, revision conflict, exact history and owner isolation')


if __name__ == '__main__':
    run(int(sys.argv[1]), '--empty' in sys.argv[2:], sys.argv[3:] if '--pdf-probe' in sys.argv else None)
