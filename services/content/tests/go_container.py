"""Shared Docker workspace for Go processes invoked by the Python test runner."""
import os
from pathlib import Path
import platform
import sys


def go_container_args(root: Path) -> list[str]:
    # Create writable paths on the host before Docker can create root-owned ones.
    workspace = root / '.superpowers/mis34-go'
    for directory in ('home', 'mod', 'build'):
        (workspace / directory).mkdir(parents=True, exist_ok=True)
    args = ['--mount', f'type=bind,source={root},target=/src', '-w', '/src/services/bff',
            '-e', 'HOME=/src/.superpowers/mis34-go/home',
            '-e', 'GOMODCACHE=/src/.superpowers/mis34-go/mod',
            '-e', 'GOCACHE=/src/.superpowers/mis34-go/build']
    # Linux bind mounts retain numeric ownership. Docker Desktop on Windows has
    # different ownership semantics and Python there has no getuid/getgid.
    if sys.platform.startswith('linux'):
        args += ['--user', f'{os.getuid()}:{os.getgid()}']
    return args


def host_go_build_env() -> dict[str, str]:
    """Cross-compile in Docker for the Python runner that executes the binary."""
    operating_system = {'darwin': 'darwin', 'linux': 'linux', 'win32': 'windows'}.get(sys.platform)
    architecture = {'arm64': 'arm64', 'aarch64': 'arm64', 'x86_64': 'amd64',
                    'amd64': 'amd64'}.get(platform.machine().lower())
    if operating_system is None or architecture is None:
        raise ValueError(f'Unsupported Go integration host: {sys.platform}/{platform.machine()}')
    return {'GOOS': operating_system, 'GOARCH': architecture, 'CGO_ENABLED': '0'}
