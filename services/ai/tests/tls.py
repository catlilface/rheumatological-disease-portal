"""Disposable mutual-TLS identities for transport tests."""
from pathlib import Path
import secrets
import subprocess


def certificates(root):
    root = Path(root)
    (root/'req.cnf').write_text('[req]\ndistinguished_name=dn\n[dn]\n')
    def openssl(*args):
        subprocess.run(['openssl',*args],cwd=root,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    openssl('req','-x509','-newkey','rsa:2048','-nodes','-sha256','-days','1','-config','req.cnf',
            '-subj','/CN=AI test CA','-keyout','ca.key','-out','ca.crt',
            '-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign')
    for name in ('ai','iam','bff','untrusted'):
        folder = root/name
        folder.mkdir()
        openssl('req','-new','-newkey','rsa:2048','-nodes','-config','req.cnf','-subj','/CN='+name,
                '-keyout',name+'/tls.key','-out',name+'.csr')
        (root/'leaf.cnf').write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n'
            f'extendedKeyUsage=serverAuth,clientAuth\nsubjectAltName=DNS:localhost,DNS:{name}\n')
        openssl('x509','-req','-in',name+'.csr','-CA','ca.crt','-CAkey','ca.key',
                '-set_serial','0x'+secrets.token_hex(16),'-days','1','-sha256','-extfile','leaf.cnf',
                '-out',name+'/tls.crt')
        (folder/'ca.crt').write_bytes((root/'ca.crt').read_bytes())

        folder.chmod(0o755)
        for filename in ('tls.key','tls.crt','ca.crt'):
            (folder/filename).chmod(0o444)
    (root/'ca.key').chmod(0o600)
