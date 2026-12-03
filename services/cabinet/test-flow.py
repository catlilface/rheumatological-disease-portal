"""Synthetic patient paths on the disposable localhost fixture, never a deployment."""
import http.client
import json
from datetime import datetime, timezone
from http.cookies import SimpleCookie
import sys
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

url = urlparse(sys.argv[1])
assert url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port


class Patient:
    def __init__(self, account=None):
        self.cookies = SimpleCookie()
        self.session = ''
        self.account = account or {'email': f'{uuid4()}@example.test', 'password': str(uuid4())}
        if account:
            self.session = self.send('POST', '/auth/session', account)['session_id']
            return
        self.send('POST', '/auth/guest-sessions', expected=201)
        policy = self.send('GET', '/auth/medical-data-policy')
        self.session = self.send('POST', '/auth/registrations', {
            **self.account,
            'medical_data_consent': {'accepted': True, 'version': policy['version']},
        }, expected=201)['session_id']

    def send(self, method, path, body=None, expected=200, key=None):
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=7)
        headers = {'Origin': sys.argv[1], 'Content-Type': 'application/json', 'X-Portal-Request': '1',
                   'Idempotency-Key': key or str(uuid4()), 'Cookie': '; '.join(x.OutputString(attrs=[]) for x in self.cookies.values())}
        if self.session:
            headers['X-Portal-Session'] = self.session
        conn.request(method, '/api/v1' + path, json.dumps(body) if body is not None else None, headers)
        res = conn.getresponse()
        for name, value in res.getheaders():
            if name.lower() == 'set-cookie':
                self.cookies.load(value)
        raw = res.read()
        conn.close()
        assert res.status == expected, (method, path, res.status, raw[:200])
        return json.loads(raw) if raw else None

    def cmd(self, method, path, body=None, key=None, state='succeeded'):
        receipt = self.send(method, path, body, 202, key)
        operation = self.send('GET', '/operations/cabinet/' + receipt['operation_id'])
        assert operation['state'] == state, operation
        return operation


fixture = Path(sys.argv[2])
if len(sys.argv) == 4 and sys.argv[3] == 'resume':
    saved = json.loads(fixture.read_text())
    b = Patient(saved['account'])
    assert b.send('GET', '/me/diary-entries')['total'] == 1
    assert b.cmd('POST', '/me/diary-entries', saved['entry'], saved['key']) == saved['op']
    print('PASS: diary state and original command receipt survive BFF and cabinet restart')
    sys.exit(0)

a, b = Patient(), Patient()
today = datetime.now(timezone.utc).date().isoformat()
a.cmd('PUT', '/me/reminder-settings', {'enabled': True, 'timezone': 'UTC', 'channels': ['in_app']})
key = str(uuid4())
med = {'name': 'fixture', 'dose_text': 'fixture', 'local_times': ['00:00'], 'starts_on': today}
added = a.cmd('POST', '/me/medications', med, key)
assert a.cmd('POST', '/me/medications', med, key) == added
a.send('POST', '/me/medications', dict(med, name='changed'), 409, key)
mid = added['resources'][0]['resource_id']
dose, = a.send('GET', '/me/doses')['items']
notice, = a.send('GET', '/me/notifications')['items']
assert notice['dose_id'] == dose['dose_id']
a.cmd('PUT', '/me/notifications/' + notice['notification_id'] + '/read')
a.cmd('PUT', '/me/doses/' + dose['dose_id'] + '/intake', {'status': 'taken'})
a.cmd('PUT', '/me/medications/' + mid, dict(med, local_times=['23:59']))
a.cmd('DELETE', '/me/medications/' + mid)
assert a.send('GET', '/me/doses?status=taken')['items'][0]['dose_id'] == dose['dose_id']
assert not a.send('GET', '/me/notifications?unread=true')['items']
entry = dict(entry_date=today, pain_vas=0, stiffness_minutes=0, swollen_joint_count=0, tender_joint_count=0, fatigue=0, flare=False)
eid = a.cmd('POST', '/me/diary-entries', entry)['resources'][0]['resource_id']
path = '/me/diary-entries/' + eid
a.cmd('PUT', path, dict(entry, notes='fixture'))
assert a.send('GET', path)['data']['notes'] == 'fixture'
b.send('GET', path, expected=404)
# Old tab after the browser switched accounts: apply the same guard to reads.
fresh = b.session
b.session = a.session
for stale_read in (path, '/me/diary-entries', '/me/medications', '/me/doses', '/me/reminder-settings', '/me/notifications'):
    assert b.send('GET', stale_read, expected=409)['code'] == 'SESSION_CHANGED'
b.session = fresh
assert b.cmd('DELETE', path, state='rejected')['error']['code'] == 'NOT_FOUND'
assert not b.send('GET', '/me/notifications')['items']
b.send('GET', '/operations/cabinet/' + added['operation_id'], expected=404)
a.cmd('DELETE', path)
a.send('GET', path, expected=404)
a.send('DELETE', '/me/medical-data-consent', expected=204)
a.send('GET', '/me/doses', expected=403)
a.send('GET', '/operations/cabinet/' + added['operation_id'], expected=403)
durable_key = str(uuid4())
durable_op = b.cmd('POST', '/me/diary-entries', entry, durable_key)
fixture.write_text(json.dumps(dict(account=b.account, entry=entry, key=durable_key, op=durable_op)))
print('PASS: real Kafka commands, private gRPC reads, PostgreSQL, idempotency, due notices, history, diary CRUD, consent and owner isolation')
