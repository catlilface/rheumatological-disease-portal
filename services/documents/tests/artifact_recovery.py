"""Run only on the unique disposable Compose project created by artifact-integration.sh."""
import hashlib
import os
import subprocess
import time
from uuid import UUID

from report_flow import Browser, main


def compose(*args):
    return subprocess.check_output(['docker', 'compose', *args], timeout=90)


def query(db, sql):
    return compose('exec', '-T', 'postgres', 'psql', '-XAtq', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db, '-c', sql).decode().strip()


def eventually(check):
    for _ in range(90):
        if check():
            return
        time.sleep(.5)
    raise AssertionError('job did not reach expected state')


def verify():
    assert os.environ['COMPOSE_PROJECT_NAME'].startswith('rdp-artifact-it-')
    host, port = compose('port', 'bff', '8000').decode().strip().split(':')
    assert host == '127.0.0.1'
    main(int(port))
    owner = Browser(int(port))
    owner.register()
    spec = {'kind': 'doctor', 'sections': ['diary'], 'from_date': '2026-03-01', 'to_date': '2026-03-31'}
    compose('stop', 'seaweedfs')
    receipt = owner.call('POST', '/reports', spec, expected=202)
    op = str(UUID(receipt['status_url'].split('/')[-1]))
    where = f"operation_id='{op}'"
    eventually(lambda: query('mis_reporting', f"select attempts>0 and handoff is null from report_jobs where {where}") == 't')
    assert query('mis_files', f"select count(*) from report_operations where id='{op}'") == '0'
    compose('stop', 'reporting')
    withdrawn = Browser(int(port))
    withdrawn.register()
    stale = withdrawn.call('POST', '/reports', spec, expected=202)
    stale_op = str(UUID(stale['status_url'].split('/')[-1]))
    withdrawn.call('DELETE', '/me/medical-data-consent', expected=204)
    compose('up', '-d', '--wait', 'seaweedfs', 'reporting')
    eventually(lambda: query('mis_files', f"select failure_code from report_operations where id='{stale_op}'") == 'ACCESS_DENIED')
    assert query('mis_reporting', f"select status from report_jobs where operation_id='{stale_op}'") == 'failed'
    eventually(lambda: query('mis_files', f"select count(*) from report_operations where id='{op}' and failure_code is null") == '1')
    assert query('mis_reporting', f"select status='ready' and delivered_at is not null and attempts>=2 from report_jobs where {where}") == 't'
    rid = str(UUID(query('mis_files', f"select resource_id from report_operations where id='{op}'")))
    pdf = owner.call('GET', f'/reports/{rid}/pdf')
    obj = compose('exec', '-T', 'documents', 'wget', '-qO-', f'http://seaweedfs:8888/report/{rid}')
    assert obj == pdf and obj.startswith(b'%PDF-')
    assert query('mis_files', f"select encode(sha256,'hex')||':'||size_bytes from stored_files where id='{rid}'") == f'{hashlib.sha256(obj).hexdigest()}:{len(obj)}'
    assert query('mis_files', "select count(*) from information_schema.columns where table_name='report_exports' and column_name='pdf'") == '0'
    assert query('mis_reporting', "select bool_and(position('%PDF-'::bytea in encrypted_inputs)=0 and position(convert_to('Синтетическая запись','UTF8') in encrypted_inputs)=0) from report_snapshots") == 't'
    assert query('mis_iam', "select count(distinct audience) from access_audit where action='requestPdf' and allowed and audience in ('reporting','documents')") == '2'
    share = owner.command(f'/reports/{rid}/shares')['share']
    link = owner.call('GET', f'/reports/{rid}/shares/{share}')
    # Even a same-length corrupt object must never be returned by either read path.
    corrupt = bytes([obj[0] ^ 1]) + obj[1:]
    subprocess.run(['docker', 'compose', 'exec', '-T', 'seaweedfs', 'curl', '-fsS', '--max-time', '5', '-T', '-', f'http://localhost:8888/report/{rid}'], input=corrupt, stdout=subprocess.DEVNULL, check=True)
    owner.call('GET', f'/reports/{rid}/pdf', expected=503)
    Browser(int(port)).call('POST', '/shared-reports/download', {'token': link['url'].split('#')[1]}, expected=503)
    print('PASS: durable retry, fresh IAM rejection, object size/hash, and fail-closed corrupted downloads')


if __name__ == '__main__':
    verify()
