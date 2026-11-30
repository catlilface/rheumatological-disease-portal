"""The host runner must own private artifacts written by Linux Go containers."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class GoContainerArguments(unittest.TestCase):
    def test_linux_uses_the_host_uid_and_gid(self):
        from .go_container import go_container_args
        with TemporaryDirectory() as temporary, patch('sys.platform', 'linux'), \
                patch.object(os, 'getuid', return_value=1001, create=True), \
                patch.object(os, 'getgid', return_value=121, create=True):
            args = go_container_args(Path(temporary))
        self.assertEqual(args[args.index('--user') + 1], '1001:121')

    def test_windows_does_not_require_posix_identity_functions(self):
        from .go_container import go_container_args
        with TemporaryDirectory() as temporary, patch('sys.platform', 'win32'), \
                patch.object(os, 'getuid', side_effect=AssertionError('POSIX only'), create=True), \
                patch.object(os, 'getgid', side_effect=AssertionError('POSIX only'), create=True):
            args = go_container_args(Path(temporary))
        self.assertNotIn('--user', args)

    def test_home_and_go_caches_exist_before_docker_starts(self):
        from .go_container import go_container_args
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = go_container_args(root)
            for directory in ('home', 'mod', 'build'):
                folder = root / '.superpowers/mis34-go' / directory
                self.assertTrue(folder.is_dir())
                marker = folder / 'host-can-write'
                marker.write_bytes(b'probe')
                self.assertEqual(marker.read_bytes(), b'probe')
            self.assertIn('HOME=/src/.superpowers/mis34-go/home', args)
            self.assertIn('GOMODCACHE=/src/.superpowers/mis34-go/mod', args)
            self.assertIn('GOCACHE=/src/.superpowers/mis34-go/build', args)
