"""Smoke real AI/IAM processes in disposable private Docker networks."""
import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic,sleep
from uuid import uuid7

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from services.ai.tests.run import docker,prepare
from services.ai.tests.tls import certificates
from services.iam.tests.run_local import prepare as prepare_iam


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-build',action='store_true')
    args = parser.parse_args()
    if not args.no_build:
        for service in ('ai','iam'):
            subprocess.run(['docker','build','-f','packages/service-runtime/Dockerfile','--build-arg',
                f'SERVICE={service}','-t',f'rdp-{service}:local-test','.'],cwd=ROOT,check=True)
    suffix = uuid7().hex
    internal,egress = 'ai-rpc-'+suffix,'ai-egress-'+suffix
    containers,networks = [],[]
    with TemporaryDirectory(prefix='ai-container-') as tmp:
        root = Path(tmp)
        certificates(root)
        password,app_password,iam_password = secrets.token_hex(24),secrets.token_hex(24),secrets.token_hex(24)
        for name,value in [('db-ai',app_password),('db-iam',iam_password),('iam-key',secrets.token_hex(32)),
                           ('ai-settings-key',secrets.token_hex(32))]:
            (root/name).write_text(value)
            (root/name).chmod(0o444)
        try:
            docker('network','create','--internal',internal);networks.append(internal)
            docker('network','create',egress);networks.append(egress)
            def start(name,image,*options,command=(),env=None,network=internal):
                cid = docker('run','-d','--rm','--name',name+'-'+suffix,'--network',network,
                    '--network-alias',name,*options,image,*command,env=env)
                containers.append(cid)
                return cid
            db = start('postgres','postgres:19.0-alpine3.24','--tmpfs','/var/lib/postgresql',
                '-p','127.0.0.1::5432','-e','POSTGRES_PASSWORD',network=egress,
                env={**os.environ,'POSTGRES_PASSWORD':password})
            docker('network','connect','--alias','postgres',internal,db)
            port = int(docker('port',db,'5432/tcp').rsplit(':',1)[1])
            prepare(port,password,app_password)
            prepare_iam(port,password,iam_password)
            def mount(path,target):
                return ['-v',f'{root/path}:{target}:ro']
            admin_env = {**os.environ, 'IAM_ADMIN_EMAIL':'admin@example.test',
                         'IAM_ADMIN_PASSWORD':secrets.token_urlsafe(32)}
            iam = start('iam','rdp-iam:local-test','-e','PGHOST=postgres',
                '-e','IAM_ADMIN_EMAIL','-e','IAM_ADMIN_PASSWORD',env=admin_env,
                *mount('iam','/run/iam-tls'),*mount('db-iam','/run/secrets/db-password'),
                *mount('iam-key','/run/secrets/iam-key'))
            start('provider','rdp-ai:local-test',network=egress,
                  command=('python','-m','service.tests.container_provider'))
            ai = start('ai','rdp-ai:local-test','-e','PGHOST=postgres',
                *mount('ai','/run/iam-tls'),*mount('db-ai','/run/secrets/db-password'),
                *mount('ai-settings-key','/run/secrets/ai-settings-key'))
            docker('network','connect',egress,ai)
            until = monotonic()+45
            while True:
                result = subprocess.run(['docker','exec',ai,'python','private_health.py','ai'],capture_output=True)
                if result.returncode==0:
                    break
                if monotonic()>until:
                    raise RuntimeError('AI container readiness timeout')
                sleep(.25)
            assert docker('port',ai)=='', 'AI ports must not be published'
            subprocess.run(['docker','run','--rm','--network',internal,
                '-e','IAM_ADMIN_EMAIL','-e','IAM_ADMIN_PASSWORD',*mount('bff','/run/iam-tls'),
                'rdp-ai:local-test','python','-m','service.tests.container_client'],check=True,env=admin_env)
        finally:
            for cid in reversed(containers):
                subprocess.run(['docker','rm','-f',cid],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for network in reversed(networks):
                subprocess.run(['docker','network','rm',network],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    main()
