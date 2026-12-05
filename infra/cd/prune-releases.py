"""Prune receiver-owned attempts while the caller still holds deploy.lock."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


def prune(root, attempt):
    releases = root / "releases"
    if releases.is_symlink():
        raise ValueError("Release directory must not be a symlink")
    releases = releases.resolve(strict=True)
    candidates = sorted(
        (path for path in releases.iterdir()
         if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+\.[A-Za-z0-9]+", path.name)
         and not path.is_symlink() and path.is_dir()),
        key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True,
    )
    protected = set(candidates[:5])

    def protect(reference, subtree=False):
        path = Path(reference)
        if not path.is_absolute():
            raise ValueError("Container release reference must be absolute")
        # Protect the release ancestor of a config file or a bind mount source.
        for resolved in (path.absolute(), path.resolve()):
            if subtree and (resolved == releases or resolved in releases.parents):
                protected.update(candidates)
            if releases in resolved.parents:
                protected.add(releases / resolved.relative_to(releases).parts[0])

    protect(str(attempt))
    current = root / "current"
    if current.is_symlink():
        protect(str(current.resolve()))

    def docker(*arguments):
        return subprocess.run(
            ["docker", *arguments], check=True, capture_output=True,
            text=True, timeout=15,
        ).stdout

    # Include stopped containers and other projects: they can still hold bind
    # mounts into a release or be restarted later. Never prune on partial data.
    container_ids = docker("ps", "--all", "--quiet", "--no-trunc").split()
    if container_ids:
        containers = json.loads(docker("inspect", *container_ids))
        if {item["Id"] for item in containers} != set(container_ids):
            raise ValueError("Incomplete container inventory")
        for container in containers:
            labels = container["Config"].get("Labels") or {}
            directory = labels.get("com.docker.compose.project.working_dir")
            if directory:
                protect(directory)
            for config in labels.get("com.docker.compose.project.config_files", "").split(","):
                if config:
                    protect(config)
            for mount in container["Mounts"]:
                if mount["Type"] == "bind":
                    protect(mount["Source"], subtree=True)

    for path in candidates:
        if path not in protected:
            shutil.rmtree(path)


if __name__ == "__main__":
    try:
        prune(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # The receiver emits a generic warning; Docker errors may contain private
        # deployment details and must not be copied into Actions logs.
        sys.exit(1)
