"""Local operator smoke: lifecycle, exact events, durable restart and corpus reads."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid7

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from infra.content_setup import operators, SetupError
from services.content.corpus import load_corpus, fingerprint
from services.content.import_materials import HttpAPI, Importer, ImportFailure, ACTIONS


def run(arguments, *, data=None):
    result = subprocess.run(arguments, cwd=ROOT, input=None if data is None else json.dumps(data),
                            text=True, capture_output=True)
    if result.returncode: raise SetupError('SMOKE_SERVICE_COMMAND_FAILED')
    return result.stdout


class Smoke:
    def __init__(self, base_url, credentials, state):
        self.base_url, self.credentials, self.state = base_url, credentials, state
        self.expected = {}
        self.login()
        self.waiter = Importer(self.client, state, load_corpus())

    def login(self):
        self.client = HttpAPI(self.base_url)
        for role in ('editor', 'admin'): self.client.login(role, **self.credentials[role])

    def record(self, mid, operation, current=None):
        ref = operation['resources'][0]
        if ref['resource_id'] != mid: raise SetupError('SMOKE_RESOURCE_ID_MISMATCH')
        value = dict(operation_id=operation['operation_id'], entity_type=ref['resource_type'], status='deleted')
        if current is not None:
            value.update(status=current['status'], digest=fingerprint(current['content']), author_id=current['author_id'],
                         reviewer_id=(current.get('reviewer') or {}).get('subject_id'))
            if current['version'] != ref['version']: raise SetupError('SMOKE_VERSION_MISMATCH')
        self.expected.setdefault(mid, {})[str(ref['version'])] = value

    def execute(self, role, method, path, body, *, key=None, deleted=False):
        receipt = self.client.request(method, path, role=role, body=body, key=key or str(uuid7()))
        operation = self.waiter.wait(role, receipt['status_url'])
        if len(operation['resources']) != 1: raise SetupError('SMOKE_REFERENCE_MISSING')
        mid = operation['resources'][0]['resource_id']
        self.record(mid, operation, None if deleted else self.client.current(mid))
        return mid, receipt

    def hidden(self, slug):
        try: self.client.public_article(slug)
        except ImportFailure as error:
            if error.code == 'HTTP_404': return
            raise
        raise SetupError('SMOKE_DRAFT_EXPOSED')

    def lifecycle(self, kind):
        slug = 'mis34-check-' + uuid7().hex
        body = dict(kind=kind, slug=slug, editorial_code=slug, source_version='smoke-v1',
            section='diseases' if kind == 'article' else '', disease_tag='CHECK' if kind == 'article' else '',
            title='Проверка MIS-34: синтетический материал', summary='Проверка доставки и версий.',
            body_markdown='Initial smoke body', template_version='content-v1',
            sources=[{'title': 'Synthetic test source', 'url': 'https://example.org/mis34-smoke'}])
        mid, _ = self.execute('editor', 'POST', '/api/v1/content/materials', {'content': body})
        path = '/api/v1/content/materials/' + mid
        if kind == 'article': self.hidden(slug)
        try:
            self.client.request('POST', path + '/publications', role='editor', body={'expected_version': 1}, key=str(uuid7()))
        except ImportFailure as error:
            if error.code != 'HTTP_403': raise
        else: raise SetupError('SMOKE_EDITOR_PUBLISHED')
        def transition(action, version, role='admin'):
            return self.execute(role, 'POST', path + '/' + action, {'expected_version': version})
        transition('submissions', 1, 'editor'); transition('approvals', 2); transition('publications', 3)
        if kind == 'article' and self.client.public_article(slug)['version'] != 4: raise SetupError('SMOKE_PUBLIC_VERSION')
        body['body_markdown'] = 'Updated smoke body'
        self.execute('editor', 'PUT', path, {'content': body, 'expected_version': 4})
        current = self.client.current(mid)
        if current['reviewer'] is not None or current['status'] != 'draft': raise SetupError('SMOKE_APPROVAL_NOT_RESET')
        if kind == 'article': self.hidden(slug)
        transition('submissions', 5, 'editor'); transition('approvals', 6); transition('publications', 7)
        if kind == 'article' and self.client.public_article(slug)['body_markdown'] != body['body_markdown']:
            raise SetupError('SMOKE_UPDATED_BODY_MISSING')
        transition('unpublications', 8)
        if kind == 'article': self.hidden(slug)
        delete_key = str(uuid7())
        _, receipt = self.execute('admin', 'DELETE', path, {'expected_version': 9}, key=delete_key, deleted=True)
        return dict(material_id=mid, key=delete_key, path=path, location=receipt['status_url'])

    def core(self):
        result = Importer(self.client, self.state, load_corpus()).run()
        with sqlite3.connect(self.state) as journal:
            for material, reference in zip(load_corpus(), result):
                current = self.client.current(reference['material_id'])
                for step, (_, _, status) in enumerate(ACTIONS):
                    location = journal.execute('SELECT location FROM commands WHERE code=? AND step=?', (material.code, step)).fetchone()[0]
                    self.expected.setdefault(reference['material_id'], {})[str(step + 1)] = dict(
                        status=status, digest=material.digest, author_id=current['author_id'],
                        reviewer_id=(current.get('reviewer') or {}).get('subject_id'), operation_id=location.rsplit('/', 1)[1],
                        entity_type='doctor_route' if material.content['kind'] == 'doctor_route' else 'knowledge_article')
        return result

    def restart(self, deleted):
        # Creating a draft can still be acknowledged while Content is stopped.
        # Replay after all four restarts must retain the BFF's original receipt.
        run(['docker', 'compose', 'stop', 'content'])
        key = str(uuid7())
        body = load_corpus()[0].content
        slug = 'mis34-recovery-' + uuid7().hex
        body.update(slug=slug, editorial_code=slug, title='Синтетическая проверка восстановления', disease_tag='CHECK')
        receipt = None
        try:
            receipt = self.client.request('POST', '/api/v1/content/materials', role='editor', body={'content': body}, key=key)
            run(['docker', 'compose', 'restart', 'bff', 'postgres', 'kafka'])
        finally:
            run(['docker', 'compose', 'up', '-d', '--no-build', '--wait', 'postgres', 'kafka', 'iam', 'content', 'bff', 'frontend'])
        self.login()
        self.waiter.api = self.client
        replay = self.client.request('POST', '/api/v1/content/materials', role='editor', body={'content': body}, key=key)
        if replay != receipt: raise SetupError('SMOKE_RESTART_CHANGED_RECEIPT')
        operation = self.waiter.wait('editor', receipt['status_url'])
        mid = operation['resources'][0]['resource_id']
        self.record(mid, operation, self.client.current(mid))
        self.execute('admin', 'DELETE', '/api/v1/content/materials/' + mid, {'expected_version': 1}, deleted=True)
        for item in deleted:
            replay = self.client.request('DELETE', item['path'], role='admin', body={'expected_version': 9}, key=item['key'])
            if replay['status_url'] != item['location']: raise SetupError('SMOKE_DELETE_RECEIPT_CHANGED')
            self.waiter.wait('admin', replay['status_url'])
        self.core()

    def verify_events(self):
        output = run(['docker', 'compose', 'exec', '-T', 'content', 'python', '-m', 'service.verify_events'], data=self.expected)
        return json.loads(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--credentials', type=Path, default=ROOT / '.secrets/content-operators.json')
    parser.add_argument('--state', type=Path, default=ROOT / '.secrets/content-import.sqlite3')
    parser.add_argument('--report', type=Path, default=ROOT / '.superpowers/mis34-final-smoke.json')
    args = parser.parse_args(argv)
    try:
        smoke = Smoke(args.base_url, operators(args.credentials), args.state)
        corpus = smoke.core()
        deleted = [smoke.lifecycle(kind) for kind in ('article', 'doctor_route')]
        smoke.restart(deleted)
        events = smoke.verify_events()
        report = {'corpus': corpus, **events, 'restart_preserved': ['content', 'postgres', 'kafka', 'bff']}
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except (SetupError, ImportFailure) as error:
        print('Content smoke failed: ' + str(error), file=sys.stderr)
    except (OSError, ValueError, KeyError):
        print('Content smoke failed: INVALID_RESPONSE_OR_CONFIGURATION', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
