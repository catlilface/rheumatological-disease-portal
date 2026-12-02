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


class HostGoBuildEnvironment(unittest.TestCase):
    def test_build_target_matches_the_host_operating_system_and_cpu(self):
        from . import go_container
        for operating_system, machine, target_os, target_arch in (
                ('darwin', 'arm64', 'darwin', 'arm64'),
                ('darwin', 'x86_64', 'darwin', 'amd64'),
                ('linux', 'aarch64', 'linux', 'arm64'),
                ('linux', 'x86_64', 'linux', 'amd64'),
                ('win32', 'AMD64', 'windows', 'amd64'),
                ('win32', 'ARM64', 'windows', 'arm64')):
            with self.subTest(os=operating_system, machine=machine), \
                    patch('sys.platform', operating_system), \
                    patch.object(go_container.platform, 'machine', return_value=machine):
                self.assertEqual(go_container.host_go_build_env(),
                                 {'GOOS': target_os, 'GOARCH': target_arch, 'CGO_ENABLED': '0'})

    def test_unknown_hosts_fail_explicitly_instead_of_building_an_unrunnable_binary(self):
        from . import go_container
        for operating_system, machine in (('unsupported', 'arm64'), ('darwin', 'unknown')):
            with self.subTest(os=operating_system, machine=machine), \
                    patch('sys.platform', operating_system), \
                    patch.object(go_container.platform, 'machine', return_value=machine), \
                    self.assertRaisesRegex(ValueError, 'Unsupported Go integration host'):
                go_container.host_go_build_env()
