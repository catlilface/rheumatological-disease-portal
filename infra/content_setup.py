"""Initialize explicitly requested local operators and import the MIS-25 corpus.

Run with --create-accounts only for the local installation you administer.
Passwords stay in the ignored credentials file and are sent over process stdin,
not command arguments. Content writes always go through HTTP/Kafka.
"""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.content.corpus import canonical, load_corpus
from services.content.import_materials import HttpAPI, Importer, ImportFailure


class SetupError(RuntimeError):
    pass


def validate_operators(data):
    try:
        if (set(data) != {'admin', 'editor'} or any(set(data[role]) != {'email', 'password'}
                or not isinstance(data[role]['email'], str) or '@' not in data[role]['email']
                or not isinstance(data[role]['password'], str) or not 12 <= len(data[role]['password']) <= 256
                for role in data)
                or data['admin']['email'].strip().casefold() == data['editor']['email'].strip().casefold()):
            raise ValueError('invalid credentials')
    except (ValueError, TypeError):
        raise SetupError('OPERATOR_CREDENTIALS_INVALID') from None


def operators(path, *, admin=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not path.exists():
            data = {role: {'email': role + '@mis.local', 'password': secrets.token_urlsafe(32)}
                    for role in ('admin', 'editor')}
            if admin is not None: data['admin'] = admin
            validate_operators(data)
            try:
                # Exclusive creation preserves the first passwords on concurrent setup.
                with path.open('x', encoding='utf-8') as output:
                    os.chmod(path, 0o600)
                    output.write(canonical(data) + '\n')
            except FileExistsError:
                pass
        data = json.loads(path.read_text(encoding='utf-8'))
        validate_operators(data)
        if admin is not None and data['admin'] != admin:
            data['admin'] = admin
            validate_operators(data)
            # Replace atomically with a private file; preserve the editor password.
            temporary = None
            try:
                with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
                    temporary = Path(output.name)
                    output.write(canonical(data) + '\n')
                os.replace(temporary, path)
            finally:
                if temporary is not None: temporary.unlink(missing_ok=True)
        return data
    except (ValueError, TypeError, OSError):
        raise SetupError('OPERATOR_CREDENTIALS_INVALID') from None


def provision_accounts(data, mode='compose'):
    # Use the IAM owner's existing password-account/bootstrap use cases. Do not
    # write IAM tables externally or bypass its one-time-administrator guard.
    # The editor's privileged role is assigned afterwards via authenticated admin HTTP.
    script = '''import json,sys
from grpc import StatusCode
from contracts.grpc.v1 import iam_pb2 as api
from service.main import authority
from service.sessions import Denied
try:
    data=json.load(sys.stdin)
    auth=authority()
    try:
        admin=auth.sign_in(data['admin']['email'],data['admin']['password'])
    except Denied as error:
        if error.status != StatusCode.UNAUTHENTICATED: raise
        auth.bootstrap(data['admin']['email'],data['admin']['password'])
        try:
            admin=auth.sign_in(data['admin']['email'],data['admin']['password'])
        except Denied as error:
            if error.status != StatusCode.UNAUTHENTICATED: raise
            sys.exit('IAM_EXISTING_ADMIN_CREDENTIALS_REQUIRED')
    try:
        if list(admin.principal.roles) != [api.USER_ROLE_ADMIN]:
            sys.exit('IAM_ADMIN_ROLE_REQUIRED')
    finally:
        auth.end(admin.access_token)
    editor=data['editor']
    try:
        auth.sign_in(editor['email'],editor['password'])
    except Denied as error:
        if error.status != StatusCode.UNAUTHENTICATED: raise
        with auth.transaction() as cursor:
            auth.insert_account(cursor,editor['email'],editor['password'],'patient')
except Exception:
    sys.exit('IAM operator provisioning refused')
'''
    command = ['docker', 'compose', 'exec', '-T', 'iam', 'python', '-c', script]
    if mode == 'k8s':
        if not os.getenv('KUBECONFIG'): raise SetupError('EXPLICIT_LOCAL_KUBECONFIG_REQUIRED')
        context = subprocess.run(['kubectl', 'config', 'current-context'], capture_output=True, text=True, check=True).stdout.strip()
        if not context.startswith(('kind-', 'k3d-')): raise SetupError('REFUSING_NONLOCAL_CLUSTER')
        command = ['kubectl', '-n', 'rdp-mvp', 'exec', '-i', 'deploy/iam', '--', 'python', '-c', script]
    result = subprocess.run(command,
                            cwd=ROOT, input=canonical(data), text=True, capture_output=True)
    if result.returncode:
        code = result.stderr.strip()
        if code in ('IAM_EXISTING_ADMIN_CREDENTIALS_REQUIRED', 'IAM_ADMIN_ROLE_REQUIRED'):
            raise SetupError(code + ': rerun with --admin-email and the existing administrator password')
        raise SetupError('IAM_OPERATOR_PROVISIONING_FAILED')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--credentials', type=Path, default=ROOT / '.secrets/content-operators.json')
    parser.add_argument('--state', type=Path, default=ROOT / '.secrets/content-import.sqlite3')
    parser.add_argument('--create-accounts', action='store_true')
    parser.add_argument('--admin-email', default=os.getenv('CONTENT_IMPORT_ADMIN_EMAIL'),
                        help='Existing administrator email; password is prompted or read from CONTENT_IMPORT_ADMIN_PASSWORD')
    parser.add_argument('--mode', choices=('compose', 'k8s'), default='compose')
    args = parser.parse_args(argv)
    try:
        admin = None
        if args.admin_email:
            admin = {'email': args.admin_email,
                     'password': os.getenv('CONTENT_IMPORT_ADMIN_PASSWORD') or getpass('Existing administrator password: ')}
        elif os.getenv('CONTENT_IMPORT_ADMIN_PASSWORD'):
            raise SetupError('ADMIN_EMAIL_REQUIRED: use --admin-email or CONTENT_IMPORT_ADMIN_EMAIL')
        data = operators(args.credentials, admin=admin)
        if args.create_accounts: provision_accounts(data, args.mode)
        client = HttpAPI(args.base_url)
        client.login('admin', **data['admin'])
        if args.create_accounts:
            client.request('PUT', '/api/v1/admin/account-role', role='admin',
                           body={'email': data['editor']['email'], 'role': 'editor'})
        client.login('editor', **data['editor'])
        result = Importer(client, args.state, load_corpus()).run()
        print(json.dumps({'published': result}, ensure_ascii=False))
        return 0
    except (SetupError, ImportFailure) as error:
        print('Local Content setup stopped: ' + str(error), file=sys.stderr)
    except (OSError, ValueError):
        print('Local Content setup stopped: CONFIGURATION_UNAVAILABLE', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
