"""Resumable MIS-25 import through BFF -> Kafka -> Content, never direct SQL.

Run from the repository root: python -m services.content.import_materials --help.
The SQLite file is an import journal only; Content owns all material revisions.
"""
import argparse
from contextlib import AbstractContextManager
from getpass import getpass
from http.client import IncompleteRead
from http.cookies import SimpleCookie
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler
from uuid import UUID, uuid7

from .corpus import CorpusError, canonical, fingerprint, load_corpus

ACTIONS = (('editor', 'create', 'draft'), ('editor', 'submit', 'under_review'),
           ('admin', 'approve', 'approved'), ('admin', 'publish', 'published'))
ROOT = Path(__file__).resolve().parents[2]


class ImportFailure(RuntimeError):
    def __init__(self, code, *, request=None):
        self.code = code
        detail = code
        if request is not None:
            method, path = request
            # Only the method and path, never query values, headers or bodies.
            path = path.split('?', 1)[0]
            if not re.fullmatch(r'/api/v1/[A-Za-z0-9/_-]{1,256}', path): path = '<redacted>'
            if method not in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD'): method = '<redacted>'
            detail += f' ({method} {path})'
        super().__init__(detail)


def is_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value and UUID(value).version == 7
    except (ValueError, TypeError):
        return False


def operation_path(location):
    prefix = '/api/v1/operations/content/'
    if not isinstance(location, str) or not location.startswith(prefix) or not is_id(location[len(prefix):]):
        raise ImportFailure('INVALID_OPERATION_RECEIPT')
    return location


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Credentials/cookies must never follow a server-selected location.
        return None


class HttpAPI:
    def __init__(self, base_url, *, ca_file=None, timeout=10):
        try:
            target = urlsplit(base_url)
            port = target.port
        except ValueError:
            raise ImportFailure('INVALID_IMPORT_TARGET') from None
        try:
            local = target.hostname == 'localhost' or ipaddress.ip_address(target.hostname or '').is_loopback
        except ValueError:
            local = False
        if (target.scheme not in ('http', 'https') or not target.hostname or port == 0 or target.username or target.password
                or target.path not in ('', '/') or target.query or target.fragment
                or (target.scheme == 'http' and not local) or not math.isfinite(timeout) or timeout <= 0):
            raise ImportFailure('INVALID_IMPORT_TARGET')
        self.base_url, self.timeout = base_url.rstrip('/'), timeout
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=ca_file)))
        self._cookies, self.identities = {}, {}
        self._origin_confirmed = False

    def confirm_origin(self):
        # Detect accidental routing to another local service before a password
        # is sent. HTTPS still supplies cryptographic server authentication.
        if self._origin_confirmed: return
        request = Request(self.base_url + '/api/v1/auth/session', headers={'Accept': 'application/json'})
        try:
            with self.opener.open(request, timeout=self.timeout):
                pass
        except HTTPError as error:
            try:
                if error.code == 401 and json.loads(error.read(8192)).get('code') == 'SESSION_REQUIRED':
                    self._origin_confirmed = True
                    return
            except (ValueError, AttributeError, UnicodeError):
                pass
            finally:
                error.close()
        except (OSError, URLError):
            pass
        raise ImportFailure('PORTAL_ORIGIN_NOT_CONFIRMED')

    def request(self, method, path, *, role=None, body=None, key=None, login=False):
        if not path.startswith('/api/v1/') or urlsplit(path).netloc:
            raise ImportFailure('INVALID_HTTP_PATH')
        headers = {'Accept': 'application/json', 'Content-Type': 'application/json',
                   'Origin': self.base_url, 'X-Portal-Request': '1'}
        if role and role in self._cookies: headers['Cookie'] = 'portal_session=' + self._cookies[role]
        if key: headers['Idempotency-Key'] = key
        payload = None if body is None else canonical(body).encode('utf-8')
        request = Request(self.base_url + path, data=payload, headers=headers, method=method)
        # A lost response can follow a committed command. Reuse the exact key
        # and payload; login and writes without an idempotency key run once.
        attempts = 4 if not login and (method == 'GET' or (method == 'POST' and key)) else 1
        for attempt in range(attempts):
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    # Bounded input; error bodies and token pairs are never logged/persisted.
                    raw = response.read(2 * 1024 * 1024 + 1)
                    if len(raw) > 2 * 1024 * 1024: raise ImportFailure('INVALID_HTTP_RESPONSE')
                    # read(amount) may return early at EOF without raising for
                    # Content-Length responses. Check framing before JSON parsing.
                    expected = response.headers.get('Content-Length')
                    if expected is not None and len(raw) < int(expected):
                        raise IncompleteRead(raw, int(expected) - len(raw))
                    if response.status == 204 and not raw: return {}
                    data = json.loads(raw)
                    if not isinstance(data, dict): raise ImportFailure('INVALID_HTTP_RESPONSE')
                    if login:
                        cookies = SimpleCookie()
                        for header in response.headers.get_all('Set-Cookie', []): cookies.load(header)
                        if 'portal_session' not in cookies: raise ImportFailure('SESSION_REQUIRED')
                        self._cookies[role] = cookies['portal_session'].value
                    return data
            except HTTPError as error:
                code, transient = 'HTTP_' + str(error.code), error.code in (502, 503, 504)
                error.close()
            except (OSError, URLError, IncompleteRead):
                code, transient = 'HTTP_UNAVAILABLE', True
            except (ValueError, UnicodeError):
                raise ImportFailure('INVALID_HTTP_RESPONSE', request=(method, path)) from None
            if not transient or attempt + 1 == attempts:
                # Do not include response/exception text: it can contain credentials.
                raise ImportFailure(code, request=(method, path)) from None
            sleep(.25 * 2**attempt)

    def login(self, role, email, password):
        self.confirm_origin()
        result = self.request('POST', '/api/v1/auth/session', role=role,
                              body={'email': email, 'password': password}, login=True)
        if result.get('roles') != [role] or not is_id(result.get('session_id')):
            self._cookies.pop(role, None)
            raise ImportFailure('EDITORIAL_ROLE_REQUIRED')
        self.identities[role] = fingerprint(email.strip().lower())

    def send(self, role, action, key, mid, version, body):
        if action == 'create':
            path, payload = '/api/v1/content/materials', {'content': body}
        else:
            suffix = {'submit': 'submissions', 'approve': 'approvals', 'publish': 'publications'}[action]
            path, payload = f'/api/v1/content/materials/{mid}/{suffix}', {'expected_version': version}
        result = self.request('POST', path, role=role, body=payload, key=key)
        operation_path(result.get('status_url'))
        if result.get('operation_id') != result['status_url'].rsplit('/', 1)[1]:
            raise ImportFailure('INVALID_OPERATION_RECEIPT')
        return result

    def operation(self, role, location):
        try:
            return self.request('GET', operation_path(location), role=role)
        except ImportFailure as error:
            if error.code == 'HTTP_404': return None  # Owner has not committed the command yet.
            raise

    def current(self, mid):
        if not is_id(mid): raise ImportFailure('INVALID_MATERIAL_REFERENCE')
        try:
            return self.request('GET', '/api/v1/content/materials/' + mid, role='editor')
        except ImportFailure as error:
            if error.code == 'HTTP_404': raise ImportFailure('MATERIAL_MISSING') from None
            raise

    def public_article(self, slug):
        return self.request('GET', '/api/v1/knowledge-base/articles/' + slug)

    def public_route(self):
        return self.request('GET', '/api/v1/doctor-route')

    def public_list(self):
        return self.request('GET', '/api/v1/knowledge-base/articles?section=diseases&limit=100')


class Journal(AbstractContextManager):
    """Process lock is released by the OS after a crash; each checkpoint commits."""
    def __init__(self, path):
        self.path, self.db, self.lock, self.acquired = Path(path), None, None, False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = self.path.with_name(self.path.name + '.lock').open('a+b')
        self.lock.seek(0, 2)
        if self.lock.tell() == 0:
            self.lock.write(b'\0'); self.lock.flush()
        self.lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.acquired = True
        except OSError:
            self.lock.close()
            raise ImportFailure('IMPORT_ALREADY_RUNNING') from None
        try:
            self.db = sqlite3.connect(self.path)
            self.db.row_factory = sqlite3.Row
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.execute('PRAGMA foreign_keys=ON')
            with self.db:
                self.db.execute('CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT NOT NULL)')
                self.db.execute('''CREATE TABLE IF NOT EXISTS materials(code TEXT PRIMARY KEY,digest TEXT NOT NULL,
                    material_id TEXT,version INTEGER NOT NULL DEFAULT 0,snapshot TEXT)''')
                self.db.execute('''CREATE TABLE IF NOT EXISTS commands(code TEXT NOT NULL REFERENCES materials(code),
                    step INTEGER NOT NULL,key TEXT NOT NULL UNIQUE,location TEXT,done INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(code,step))''')
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        if self.db is not None: self.db.close()
        if self.acquired:
            self.lock.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_UN)
        if self.lock is not None: self.lock.close()
        return False

    def bind(self, context, materials):
        with self.db:
            existing = self.db.execute("SELECT value FROM settings WHERE name='context'").fetchone()
            if existing and existing['value'] != canonical(context): raise ImportFailure('IMPORT_CONTEXT_CHANGED')
            self.db.execute("INSERT OR IGNORE INTO settings(name,value) VALUES ('context',?)", (canonical(context),))
            for material in materials:
                self.db.execute('INSERT OR IGNORE INTO materials(code,digest) VALUES (?,?)', (material.code, material.digest))

    def pin(self, name, value):
        if not is_id(value): raise ImportFailure('INVALID_EDITORIAL_IDENTITY')
        existing = self.db.execute('SELECT value FROM settings WHERE name=?', (name,)).fetchone()
        if existing and existing['value'] != value: raise ImportFailure('EDITORIAL_IDENTITY_CHANGED')
        self.db.execute('INSERT OR IGNORE INTO settings(name,value) VALUES (?,?)', (name, value))

    def entry(self, code):
        return dict(self.db.execute('SELECT * FROM materials WHERE code=?', (code,)).fetchone())


class Importer:
    def __init__(self, api, state, materials, *, wait_seconds=60):
        if not math.isfinite(wait_seconds) or wait_seconds <= 0: raise ImportFailure('INVALID_WAIT_TIMEOUT')
        self.api, self.state, self.materials, self.wait_seconds = api, state, tuple(materials), wait_seconds

    def check(self, entry, material):
        if entry['digest'] != material.digest: raise ImportFailure('IMPORT_CONTEXT_CHANGED')
        current = self.api.current(entry['material_id'])
        if (current.get('version') != entry['version'] or fingerprint(current) != entry['snapshot']
                or fingerprint(current.get('content')) != material.digest):
            raise ImportFailure('MATERIAL_CHANGED')
        return current

    def wait(self, role, location):
        deadline = monotonic() + self.wait_seconds
        while monotonic() < deadline:
            operation = self.api.operation(role, location)
            if operation is not None:
                if operation.get('operation_id') != location.rsplit('/', 1)[1]: raise ImportFailure('INVALID_OPERATION_OUTCOME')
                state = operation.get('state')
                if state == 'succeeded': return operation
                if state in ('rejected', 'failed'):
                    reason = operation.get('error', {}).get('code', '')
                    if not isinstance(reason, str) or not re.fullmatch('[A-Z0-9_]{1,100}', reason): reason = 'UNKNOWN'
                    raise ImportFailure('COMMAND_' + state.upper() + '_' + reason)
                if state not in ('pending', 'processing'): raise ImportFailure('INVALID_OPERATION_OUTCOME')
            sleep(min(.1, max(0, deadline - monotonic())))
        raise ImportFailure('OPERATION_TIMEOUT')

    def checkpoint(self, journal, material, step, operation):
        entry = journal.entry(material.code)
        resources = operation.get('resources', [])
        kind = 'doctor_route' if material.content['kind'] == 'doctor_route' else 'knowledge_article'
        if (len(resources) != 1 or resources[0].get('resource_type') != kind
                or not is_id(resources[0].get('resource_id')) or resources[0].get('version') != step + 1):
            raise ImportFailure('INVALID_OPERATION_OUTCOME')
        mid = resources[0]['resource_id']
        if entry['material_id'] and entry['material_id'] != mid: raise ImportFailure('INVALID_OPERATION_OUTCOME')
        current = self.api.current(mid)
        if (current.get('material_id') != mid or current.get('version') != step + 1
                or current.get('status') != ACTIONS[step][2] or fingerprint(current.get('content')) != material.digest):
            raise ImportFailure('MATERIAL_CHANGED')
        reviewer = current.get('reviewer')
        if step < 2:
            if reviewer is not None: raise ImportFailure('INVALID_REVIEW_STATE')
        elif (not isinstance(reviewer, dict) or reviewer.get('display_name') != 'Редакция портала'
              or not current.get('reviewed_at')):
            raise ImportFailure('INVALID_REVIEW_STATE')
        if step == 3 and not current.get('published_at'): raise ImportFailure('INVALID_REVIEW_STATE')
        with journal.db:
            journal.pin('author_id', current.get('author_id'))
            if step >= 2: journal.pin('reviewer_id', reviewer.get('subject_id'))
            journal.db.execute('UPDATE materials SET material_id=?,version=?,snapshot=? WHERE code=?',
                               (mid, step + 1, fingerprint(current), material.code))
            journal.db.execute('UPDATE commands SET done=1 WHERE code=? AND step=?', (material.code, step))

    def verify_public(self, result):
        listing = self.api.public_list()
        expected = {m.content['slug']: ref['version'] for m, ref in zip(self.materials, result) if m.content['kind'] == 'article'}
        visible = {item.get('slug'): item.get('version') for item in listing.get('items', [])}
        if type(listing.get('total')) is not int or listing['total'] < len(expected) or any(visible.get(k) != v for k, v in expected.items()):
            raise ImportFailure('PUBLIC_VERIFICATION_FAILED')
        for material, reference in zip(self.materials, result):
            body = material.content
            public = self.api.public_article(body['slug']) if body['kind'] == 'article' else self.api.public_route()
            keys = ('title', 'body_markdown', 'sources')
            if body['kind'] == 'article': keys += ('slug', 'section', 'summary', 'template_version')
            if (public.get('version') != reference['version'] or any(public.get(k) != body[k] for k in keys)
                    or public.get('reviewer', {}).get('display_name') != 'Редакция портала'):
                raise ImportFailure('PUBLIC_VERIFICATION_FAILED')

    def run(self):
        context = {'schema': 1, 'target': self.api.base_url, 'identities': self.api.identities,
                   'corpus': [[m.code, m.digest] for m in self.materials]}
        if set(self.api.identities) != {'editor', 'admin'}: raise ImportFailure('EDITORIAL_SESSIONS_REQUIRED')
        with Journal(self.state) as journal:
            journal.bind(context, self.materials)
            # Detect edits to any known material before sending another command.
            for material in self.materials:
                entry = journal.entry(material.code)
                pending = journal.db.execute('SELECT 1 FROM commands WHERE code=? AND done=0', (material.code,)).fetchone()
                if entry['version'] and not pending: self.check(entry, material)
            result = []
            for material in self.materials:
                for step, (role, action, _) in enumerate(ACTIONS):
                    command = journal.db.execute('SELECT * FROM commands WHERE code=? AND step=?', (material.code, step)).fetchone()
                    if command and command['done']: continue
                    entry = journal.entry(material.code)
                    if command is None:
                        if entry['version']: self.check(entry, material)
                        # Commit the stable key before HTTP, including before an uncertain ack.
                        with journal.db:
                            journal.db.execute('INSERT INTO commands(code,step,key) VALUES (?,?,?)', (material.code, step, str(uuid7())))
                        command = journal.db.execute('SELECT * FROM commands WHERE code=? AND step=?', (material.code, step)).fetchone()
                    location = command['location']
                    if location is None:
                        receipt = self.api.send(role, action, command['key'], entry['material_id'], entry['version'],
                                                material.content if step == 0 else None)
                        location = operation_path(receipt.get('status_url'))
                        if receipt.get('operation_id') != location.rsplit('/', 1)[1]: raise ImportFailure('INVALID_OPERATION_RECEIPT')
                        with journal.db:
                            journal.db.execute('UPDATE commands SET location=? WHERE code=? AND step=?', (location, material.code, step))
                    self.checkpoint(journal, material, step, self.wait(role, location))
                entry = journal.entry(material.code)
                self.check(entry, material)
                result.append({'code': material.code, 'material_id': entry['material_id'], 'version': entry['version']})
            self.verify_public(result)
            return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', required=True, help='HTTPS BFF origin (HTTP allowed only on loopback)')
    parser.add_argument('--state', type=Path, default=ROOT / '.superpowers/content-import.sqlite3')
    parser.add_argument('--ca-file', help='Optional trusted BFF CA; TLS verification stays enabled')
    parser.add_argument('--wait-seconds', type=float, default=60)
    parser.add_argument('--editor-email')
    parser.add_argument('--admin-email')
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus()
        api = HttpAPI(args.base_url, ca_file=args.ca_file)
        for role in ('editor', 'admin'):
            email = getattr(args, role + '_email') or os.getenv('CONTENT_IMPORT_' + role.upper() + '_EMAIL') or input(role + ' email: ')
            password = os.getenv('CONTENT_IMPORT_' + role.upper() + '_PASSWORD') or getpass(role + ' password: ')
            api.login(role, email, password)
        result = Importer(api, args.state, corpus, wait_seconds=args.wait_seconds).run()
        print(json.dumps({'published': result}, ensure_ascii=False))
        return 0
    except (ImportFailure, CorpusError) as error:
        print('Import stopped: ' + str(error), file=sys.stderr)
    except (OSError, sqlite3.Error):
        print('Import stopped: STATE_OR_CONFIGURATION_UNAVAILABLE', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
