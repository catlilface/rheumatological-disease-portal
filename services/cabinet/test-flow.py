"""Synthetic patient paths on the disposable localhost fixture, never a deployment."""
import http.client
from concurrent.futures import ThreadPoolExecutor
import json
from datetime import datetime, timezone
from http.cookies import SimpleCookie
import sys
from pathlib import Path
from time import monotonic, sleep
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
        self.registration_key = str(uuid4())
        self.registration = {
            **self.account,
            'medical_data_consent': {'accepted': True, 'version': policy['version']},
        }
        self.session = self.send('POST', '/auth/registrations', self.registration,
                                 expected=201, key=self.registration_key)['session_id']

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
        deadline = monotonic() + 10
        while True:
            operation = self.send('GET', '/operations/cabinet/' + receipt['operation_id'])
            if operation['state'] not in ('pending', 'processing'):
                break
            assert monotonic() < deadline, 'Cabinet operation remained pending'
            sleep(.05)
        if state is not None:
            assert operation['state'] == state, operation
        return operation


fixture = Path(sys.argv[2])
if len(sys.argv) == 4 and sys.argv[3] == 'resume':
    saved = json.loads(fixture.read_text())
    b = Patient(saved['account'])
    assert b.send('GET', '/me/diary-entries')['total'] == 1
    assert b.cmd('POST', '/me/diary-entries', saved['entry'], saved['key']) == saved['op']
    profile = b.send('GET','/me/onboarding')
    assert profile['snils']=='004-005-006 07' and profile['first_name']=='Пётр' and profile['last_name']=='Петров' and profile['email']==b.account['email']
    b.cmd('PUT','/me/personal-information/edit',{'snils':None})
    assert b.send('GET','/me/onboarding')['snils'] is None
    print('PASS: optional unique SNILS survives restart and can be cleared')
    print('PASS: diary state and original command receipt survive BFF and cabinet restart')
    sys.exit(0)

a, b = Patient(), Patient()
today = datetime.now(timezone.utc).date().isoformat()
assert a.send('GET','/me/onboarding')['snils'] is None
assert b.send('GET','/me/onboarding')['snils'] is None
snils_key=str(uuid4())
first_snils=a.cmd('PUT','/me/personal-information/edit',{'snils':'00100200304'},snils_key)
assert a.cmd('PUT','/me/personal-information/edit',{'snils':'00100200304'},snils_key)==first_snils
assert a.send('GET','/me/onboarding')['snils']=='001-002-003 04'
a.cmd('PUT','/me/onboarding',{'name':'Patient A','diagnosis':None,'medications':[],
                           'reminders':{'enabled':False,'timezone':'UTC','channels':[]}})
assert a.send('GET','/me/onboarding')['snils']=='001-002-003 04'
a.cmd('PUT','/me/personal-information/edit',{'snils':'00200300405'})
profile=a.send('GET','/me/onboarding')
assert profile['completed'] and profile['name']=='Patient A' and profile['snils']=='002-003-004 05'
conflict_key=str(uuid4())
refused=b.cmd('PUT','/me/personal-information/edit',{'snils':'002-003-004 05'},conflict_key,state='rejected')
assert refused['error']['code']=='SNILS_ALREADY_EXISTS'
assert b.cmd('PUT','/me/personal-information/edit',{'snils':'002-003-004 05'},conflict_key,state='rejected')==refused
assert b.send('GET','/me/onboarding')['snils'] is None
for invalid in ({},{'snils':'123'},{'snils':'123-456-789-01'},{'snils':12345678901}):
    a.send('PUT','/me/personal-information/edit',invalid,expected=422)
a.cmd('PUT','/me/personal-information/edit',{'snils':''})
assert a.send('GET','/me/onboarding')['snils'] is None
b.cmd('PUT','/me/personal-information/edit',{'snils':'00200300405'})
assert b.send('GET','/me/onboarding')['snils']=='002-003-004 05'
# Two independent patients race for the same normalized integration identifier.
c,d=Patient(),Patient()
with ThreadPoolExecutor(max_workers=2) as pool:
    claimed=list(pool.map(lambda p:p.cmd('PUT','/me/personal-information/edit',{'snils':'00900800706'},state=None),(c,d)))
assert sorted(op['state'] for op in claimed)==['rejected','succeeded']
assert next(op for op in claimed if op['state']=='rejected')['error']['code']=='SNILS_ALREADY_EXISTS'
print('PASS: optional SNILS normalization, uniqueness, concurrent claims, clear and completed-profile editing')

old_account = dict(a.account)
new_email = f'{uuid4()}@example.test'
personal_key = str(uuid4())
personal_body = {'first_name': 'Анна', 'last_name': 'Иванова', 'email': new_email, 'snils': '00100200304'}
personal_op = a.cmd('PUT', '/me/personal-information/edit', personal_body, personal_key)
a.account['email'] = new_email
profile = a.send('GET', '/me/onboarding')
assert profile['first_name'] == 'Анна' and profile['last_name'] == 'Иванова' and profile['email'] == new_email
assert profile['completed'] and profile['name'] == 'Иванова Анна'
replayed = a.send('POST', '/auth/registrations', a.registration, expected=201, key=a.registration_key)
assert replayed['session_id'] == a.session
assert a.send('POST', '/auth/registrations', dict(a.registration, email=new_email),
              expected=409, key=a.registration_key)['code'] == 'IDEMPOTENCY_KEY_REUSED'
a.send('POST', '/auth/session', old_account, expected=401)
new_session = Patient(a.account)
assert new_session.send('GET', '/me/onboarding')['snils'] == '001-002-003 04'
# Busy login email rejects the whole edit, including names and a reserved SNILS.
conflict_body = {'email': b.account['email'], 'first_name': 'Must not be saved', 'snils': '00800700605'}
conflict = a.cmd('PUT', '/me/personal-information/edit', conflict_body, state='rejected')
assert conflict['error']['code'] == 'EMAIL_ALREADY_EXISTS'
assert a.send('GET', '/me/onboarding') == profile
c.cmd('PUT', '/me/personal-information/edit', {'snils': '00800700605'})
# Later changes must not be undone by replaying the original idempotency key.
newer_email = f'{uuid4()}@example.test'
a.cmd('PUT', '/me/personal-information/edit', {'email': newer_email})
a.account['email'] = newer_email
assert a.cmd('PUT', '/me/personal-information/edit', personal_body, personal_key) == personal_op
assert a.send('GET', '/me/onboarding')['email'] == newer_email
assert a.send('POST', '/auth/registrations', a.registration, expected=201,
              key=a.registration_key)['session_id'] == a.session
Patient(a.account)
print('PASS: unified personal information, changed login, unchanged password/session, atomic conflict and idempotent email replay')
print('PASS: original registration HTTP replay survives login-email changes and changed registration data stays rejected')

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
for stale_read in ('/me/onboarding',path, '/me/diary-entries', '/me/medications', '/me/doses', '/me/reminder-settings', '/me/notifications'):
    assert b.send('GET', stale_read, expected=409)['code'] == 'SESSION_CHANGED'
b.send('PUT','/me/personal-information/edit',{'snils':'00800700605'},expected=409)
b.session = fresh
assert b.send('GET','/me/onboarding')['snils']=='002-003-004 05'
assert b.cmd('DELETE', path, state='rejected')['error']['code'] == 'NOT_FOUND'
assert not b.send('GET', '/me/notifications')['items']
b.send('GET', '/operations/cabinet/' + added['operation_id'], expected=404)
a.cmd('DELETE', path)
a.send('GET', path, expected=404)
a.send('DELETE', '/me/medical-data-consent', expected=204)
a.send('GET', '/me/doses', expected=403)
a.send('PUT','/me/personal-information/edit',{'snils':'00800700605'},expected=403)
a.send('GET', '/operations/cabinet/' + added['operation_id'], expected=403)
b.account['email'] = f'{uuid4()}@example.test'
b.cmd('PUT','/me/personal-information/edit',{'first_name':'Пётр','last_name':'Петров','email':b.account['email'],'snils':'00400500607'})
durable_key = str(uuid4())
durable_op = b.cmd('POST', '/me/diary-entries', entry, durable_key)
fixture.write_text(json.dumps(dict(account=b.account, entry=entry, key=durable_key, op=durable_op)))
print('PASS: real Kafka commands, private gRPC reads, PostgreSQL, idempotency, due notices, history, diary CRUD, consent and owner isolation')
