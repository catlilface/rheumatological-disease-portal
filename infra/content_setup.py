"""Initialize explicitly requested local operators and import the MIS-25 corpus.

Run with --create-accounts only for the local installation you administer.
Passwords stay in the ignored credentials file and are sent over process stdin,
not command arguments. Content writes always go through HTTP/Kafka.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.content.corpus import canonical, load_corpus
from services.content.import_materials import HttpAPI, Importer, ImportFailure


class SetupError(RuntimeError):
    pass


def operators(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Exclusive creation makes concurrent setup preserve the first passwords.
        with path.open('x', encoding='utf-8') as output:
            os.chmod(path, 0o600)
            data = {role: {'email': role + '@mis.local', 'password': secrets.token_urlsafe(32)}
                    for role in ('admin', 'editor')}
            output.write(canonical(data) + '\n')
    except FileExistsError:
        pass
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if (set(data) != {'admin', 'editor'} or any(set(data[role]) != {'email', 'password'}
                or not isinstance(data[role]['email'], str) or '@' not in data[role]['email']
                or not isinstance(data[role]['password'], str) or len(data[role]['password']) < 32 for role in data)
                or data['admin']['email'] == data['editor']['email']):
            raise ValueError('invalid credentials')
        return data
    except (ValueError, TypeError, OSError):
        raise SetupError('OPERATOR_CREDENTIALS_INVALID') from None


def provision_accounts(data, mode='compose'):
    # Use the IAM owner's existing password-account/bootstrap use cases. Do not
    # write IAM tables externally or bypass its one-time-administrator guard.
    # The editor's privileged role is assigned afterwards via authenticated admin HTTP.
    script = '''import json,sys
from grpc import StatusCode
from service.main import authority
from service.sessions import Denied
try:
    data=json.load(sys.stdin)
    auth=authority()
    auth.bootstrap(data['admin']['email'],data['admin']['password'])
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
        raise SetupError('IAM_OPERATOR_PROVISIONING_FAILED')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--credentials', type=Path, default=ROOT / '.secrets/content-operators.json')
    parser.add_argument('--state', type=Path, default=ROOT / '.secrets/content-import.sqlite3')
    parser.add_argument('--create-accounts', action='store_true')
    parser.add_argument('--mode', choices=('compose', 'k8s'), default='compose')
    args = parser.parse_args(argv)
    try:
        data = operators(args.credentials)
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
