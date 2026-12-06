"""Exercise the real BFF/IAM/Kafka/Documents against an isolated stack on loopback.

Usage: uv run --project packages/service-runtime --locked --group test python services/documents/tests/report_flow.py <ephemeral-port>
Creates only fresh synthetic subjects; never accepts credentials or a remote host.
"""
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from io import BytesIO
import json
import secrets
import sys
import time
from uuid import uuid4

from pypdf import PdfReader


class Browser:
    def __init__(self, port):
        self.port = port
        self.cookies = SimpleCookie()
        self.session = ''

    def call(self, method, path, body=None, key=None, expected=200):
        conn = HTTPConnection('127.0.0.1', self.port, timeout=8)
        try:
            headers = {'Host': 'localhost', 'Origin': 'http://localhost', 'X-Portal-Request': '1',
                       'Idempotency-Key': key or str(uuid4()), 'Content-Type': 'application/json',
                       'Cookie': '; '.join(x.OutputString(attrs=[]) for x in self.cookies.values())}
            if self.session:
                headers['X-Portal-Session'] = self.session
            conn.request(method, '/api/v1' + path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            raw = response.read()
            for k, v in response.getheaders():
                if k.lower() == 'set-cookie':
                    self.cookies.load(v)
            assert response.status == expected, (method, path.split('/')[1], response.status, expected)
            assert response.getheader('Cache-Control') == 'no-store'
            if response.getheader('Content-Type') == 'application/pdf':
                return raw
            return json.loads(raw) if raw else None
        finally:
            conn.close()

    def command(self, path, body=None, method='POST', key=None):
        receipt = self.call(method, path, body, key, expected=202)
        for _ in range(60):
            try:
                op = self.call('GET', receipt['status_url'].removeprefix('/api/v1'))
            except AssertionError as e:
                if len(e.args) != 1 or not isinstance(e.args[0], tuple) or e.args[0][2] != 404:
                    raise
                time.sleep(.25)
                continue
            assert op['state'] == 'succeeded', op['state']
            return {r['resource_type']: r['resource_id'] for r in op['resources']}
        raise AssertionError('operation did not complete')

    def register(self):
        user = self.call('POST', '/auth/registrations', {'email': f'{uuid4()}@example.test',
            'password': secrets.token_urlsafe(24), 'medical_data_consent': {
                'version': 'demo-medical-v1', 'accepted': True}}, expected=201)
        self.session = user['session_id']


def main(port, after_issue=lambda: None):
    owner, other, doctor = [Browser(port) for _ in range(3)]
    owner.register()
    other.register()
    note = 'Синтетическая запись'
    owner.command('/me/diary-entries', {'entry_date': '2026-03-20', 'pain_vas': 1,
        'stiffness_minutes': 2, 'swollen_joint_count': 0, 'tender_joint_count': 0, 'fatigue': 0,
        'flare': False, 'notes': note})
    survey = owner.call('GET', '/surveys/example')
    start = {k: survey[k] for k in ('survey_id', 'weights_version', 'disclaimer_version')}
    screening = '/screenings/' + owner.command('/screenings', {**start, 'disclaimer_accepted': True})['screening']
    owner.command(screening + '/answers', {'expected_session_version': 1, 'question_code': 'В1', 'value': True})
    result = owner.call('GET', screening + '/results')
    ref = {k: result[k] for k in ('result_id', 'version')}
    rid = owner.command('/reports', {'kind': 'screening', 'result': ref})['report']
    exact = owner.call('GET', '/reports/' + rid + '/pdf')
    text = ''.join(p.extract_text() for p in PdfReader(BytesIO(exact)).pages)
    assert ref['result_id'] in text and f"Версия результата: {ref['version']}" in text
    spec = {'kind': 'doctor', 'sections': ['diary'], 'from_date': '2026-03-01', 'to_date': '2026-03-31'}
    key = str(uuid4())
    rid = owner.command('/reports', spec, key=key)['report']
    assert owner.command('/reports', spec, key=key)['report'] == rid
    path = '/reports/' + rid
    assert owner.call('GET', path)['specification'] == spec
    pdf = owner.call('GET', path + '/pdf')
    assert note in ''.join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
    other.call('GET', path + '/pdf', expected=404)
    for withdraw in (False, True):
        shares = path + '/shares'
        share = shares + '/' + owner.command(shares)['share']
        other.call('GET', share, expected=404)
        link = owner.call('GET', share)
        token = {'token': link['url'].split('#')[1]}
        if not withdraw:
            restarted_port = after_issue()
            if restarted_port:
                owner.port = other.port = doctor.port = restarted_port
        assert doctor.call('POST', '/shared-reports/download', token) == pdf
        if withdraw:
            owner.call('DELETE', '/me/medical-data-consent', expected=204)
            owner.call('GET', path + '/pdf', expected=403)
        else:
            owner.command(share, method='DELETE')
        doctor.call('POST', '/shared-reports/download', token, expected=410)
    print('PASS: exact screening PDF, Cyrillic cabinet PDF, replay, ownership, redemption, revoke and live consent withdrawal')


if __name__ == '__main__':
    main(int(sys.argv[1]))
