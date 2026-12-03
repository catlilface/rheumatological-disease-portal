import json
import os
from pathlib import Path
import subprocess
import shutil
from tempfile import TemporaryDirectory
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]


class InfrastructureTests(unittest.TestCase):
    def test_ai_compose_has_private_rpc_and_outgoing_provider_network(self):
        for name in ('compose.yaml','deploy.yml'):
            output = subprocess.check_output(['docker','compose','--env-file','.env.example','-f',name,
                       'config','--format','json'],cwd=ROOT,env={**os.environ,'TAG_NAME':'test'},text=True)
            config = json.loads(output)
            ai = config['services']['ai']
            self.assertNotIn('ports',ai)
            self.assertNotEqual(ai.get('network_mode'),'host')
            self.assertIn('rpc',ai['networks'])
            self.assertTrue(config['networks']['rpc']['internal'])
            self.assertIn('ai_egress',ai['networks'])
            self.assertFalse(config['networks']['ai_egress'].get('internal',False))
            self.assertEqual(ai['environment']['AI_ENABLED'],'false')
            self.assertNotIn('ai_egress',config['services']['postgres']['networks'])
    def test_kubernetes_is_cluster_internal_and_bff_only(self):
        docs = list(yaml.safe_load_all((ROOT/'infra/k8s/ai.yaml').read_text()))
        service = next(d for d in docs if d['kind']=='Service')
        self.assertEqual(service['spec'].get('type','ClusterIP'),'ClusterIP')
        self.assertEqual(service['spec']['ports'][0]['port'],50051)
        policy = next(d for d in docs if d['kind']=='NetworkPolicy')
        self.assertEqual(policy['spec']['ingress'][0]['from'],[{'podSelector':{'matchLabels':{'app':'bff'}}}])
        deployment = next(d for d in docs if d['kind']=='Deployment')
        container = deployment['spec']['template']['spec']['containers'][0]
        self.assertNotIn('hostPort',container['ports'][0])
        env = {e['name']:e for e in container['env']}
        self.assertEqual(env['AI_API_KEY']['valueFrom']['secretKeyRef']['name'],'ai-provider')
    def test_tls_upgrade_preserves_keys_is_repeatable_and_refuses_corruption(self):
        with TemporaryDirectory(prefix='ai-bootstrap-') as tmp:
            env = {**os.environ,'MIS_SECRET_DIR':tmp}
            cmd = ['sh','infra/db/prepare-ai-tls.sh']
            subprocess.run(cmd,cwd=ROOT,env=env,check=True,capture_output=True)
            before = {str(p.relative_to(tmp)):p.read_bytes() for p in Path(tmp).rglob('*') if p.is_file()}
            subprocess.run(cmd,cwd=ROOT,env=env,check=True,capture_output=True)
            after = {str(p.relative_to(tmp)):p.read_bytes() for p in Path(tmp).rglob('*') if p.is_file()}
            self.assertEqual(before,after)
            bundle = Path(tmp)/'portal-tls-v6'
            for name in ('iam','bff','screening','content'):
                active = {'content':'portal-tls-v3','screening':'portal-tls-v5'}.get(name,'portal-tls-v6')
                for filename in ('tls.key','tls.crt'):
                    self.assertEqual((Path(tmp)/'portal-tls-v3'/name/filename).read_bytes(),
                                     (Path(tmp)/active/name/filename).read_bytes())
            for caller,target in (('bff','ai'),('ai','iam'),('iam','ai')):
                result = subprocess.run(['openssl','verify','-CAfile',str(bundle/caller/'ca.crt'),
                           str(bundle/target/'tls.crt')],capture_output=True)
                self.assertEqual(result.returncode,0)
            key = bundle/'ai/tls.key'
            key.chmod(0o600)
            key.write_text('broken')
            failed = subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True)
            self.assertNotEqual(failed.returncode,0)
            self.assertEqual(key.read_text(),'broken')

    def test_existing_v4_layouts_keep_identities_and_previous_bundles(self):
        from services.ai.tests.tls import certificates
        for layout in ('ai', 'cabinet'):
            with self.subTest(layout=layout), TemporaryDirectory() as tmp:
                root = Path(tmp)
                env = {**os.environ, 'MIS_SECRET_DIR': tmp}
                def prepare(*args):
                    subprocess.run(['sh', *args], cwd=ROOT, env=env, check=True, capture_output=True)
                legacy = root/'portal-tls-v4'
                if layout == 'cabinet':
                    prepare('infra/db/prepare-content-tls.sh', 'documents')
                    (root/'portal-tls-cabinet-v4').rename(legacy)  # previous feature release
                else:
                    prepare('infra/db/prepare-content-tls.sh')
                    shutil.copytree(root/'portal-tls-v3', legacy)
                    with TemporaryDirectory() as pki:
                        certificates(pki)
                        shutil.copytree(Path(pki)/'ai', legacy/'ai')
                        trust = (legacy/'iam/ca.crt').read_bytes() + (Path(pki)/'ca.crt').read_bytes()
                        for file in legacy.glob('*/ca.crt'):
                            file.chmod(0o644)
                            file.write_bytes(trust)
                            file.chmod(0o444)
                saved = {p: p.read_bytes() for p in root.glob('portal-tls-*/*/*') if p.is_file()}
                prepare('infra/db/prepare-ai-tls.sh')
                prepare('infra/db/prepare-ai-tls.sh')
                self.assertTrue(all(p.read_bytes() == value for p, value in saved.items()))
                active = {'ai':'portal-tls-v6','bff':'portal-tls-v6','iam':'portal-tls-v6',
                          'cabinet':'portal-tls-cabinet-v4','reporting':'portal-tls-cabinet-v4',
                          'content':'portal-tls-v3','screening':'portal-tls-v5','documents':'portal-tls-v5'}
                for path in legacy.glob('*/tls.*'):
                    current = root/active[path.parent.name]/path.parent.name/path.name
                    self.assertEqual(current.read_bytes(), saved[path])
                for service, directory in active.items():
                    subprocess.run(['openssl','verify','-CAfile', str(root/'portal-tls-v6/iam/ca.crt'),
                                    '-purpose','sslserver' if service == 'iam' else 'sslclient', str(root/directory/service/'tls.crt')],check=True,capture_output=True)

    def test_container_leaf_files_are_readable_by_service_uid(self):
        from services.ai.tests.tls import certificates
        with TemporaryDirectory() as tmp:
            certificates(Path(tmp))
            for name in ('iam','ai','bff'):
                for file in ('tls.key','tls.crt','ca.crt'):
                    self.assertTrue((Path(tmp)/name/file).stat().st_mode & 0o004)
            self.assertFalse((Path(tmp)/'ca.key').stat().st_mode & 0o077)
