"""Real POSIX ownership regression, including on Docker Desktop hosts."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid7


class GoContainerPermissions(unittest.TestCase):
    def test_private_receipt_is_readable_by_the_runner_identity(self):
        image = os.getenv('CONTENT_TEST_GO_IMAGE', 'rdp-content-go-tests:mis34')
        volume = 'mis34-go-permissions-' + uuid7().hex
        subprocess.run(['docker', 'volume', 'create', volume], check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(['docker', 'volume', 'rm', volume], check=True, capture_output=True))
        mount = ['--mount', f'type=volume,source={volume},target=/work']
        payload = json.dumps({'operation_id': 'permission-probe'})
        subprocess.run(['docker', 'run', '--rm', *mount, image, 'sh', '-eu', '-c',
            'umask 077; printf "%s" "$1" > /work/root-receipt.json; '
            'mkdir -p /work/services/bff /work/.superpowers/mis34-go; '
            'chmod 755 /work/.superpowers; '
            'chown 10001:10001 /work/.superpowers/mis34-go',
            'probe', payload], check=True, capture_output=True)
        denied = subprocess.run(['docker', 'run', '--rm', '--user', '10001:10001', *mount,
            image, 'cat', '/work/root-receipt.json'], capture_output=True, text=True)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('Permission denied', denied.stderr)

        from .go_container import go_container_args
        with TemporaryDirectory(prefix='mis34-go-owner-') as temporary:
            root = Path(temporary)
            root.chmod(0o755)
            (root / 'services/bff').mkdir(parents=True)
            with patch('sys.platform', 'linux'), \
                    patch.object(os, 'getuid', return_value=10001, create=True), \
                    patch.object(os, 'getgid', return_value=10001, create=True):
                args = go_container_args(root)
            # Exercise Linux numeric ownership in a named volume. Nesting it
            # inside a Desktop bind mount can change host mountpoint ownership.
            args[args.index('--mount') + 1] = f'type=volume,source={volume},target=/src'
            created = subprocess.run(['docker', 'run', '--rm', *args, image, 'sh', '-eu', '-c',
                'umask 077; printf "%s" "$1" > /src/.superpowers/mis34-go/wire-receipt.json; '
                'stat -c "%u:%g:%a" /src/.superpowers/mis34-go/wire-receipt.json',
                'probe', payload], check=True, capture_output=True, text=True)
            self.assertEqual(created.stdout.strip(), '10001:10001:600')
        read = subprocess.run(['docker', 'run', '--rm', '--user', '10001:10001', *mount,
            image, 'cat', '/work/.superpowers/mis34-go/wire-receipt.json'], check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(read.stdout), {'operation_id': 'permission-probe'})
