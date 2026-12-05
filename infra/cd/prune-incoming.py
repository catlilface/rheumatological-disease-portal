"""Reap uploads abandoned before receiver startup; caller holds deploy.lock."""
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time


def inactive(path, cutoff):
    info = path.lstat()
    if info.st_uid != os.geteuid() or info.st_mtime >= cutoff:
        return False
    # Check every file: an archive still being uploaded can have an old parent
    # directory mtime. Inspect symlinks themselves, never their targets.
    if stat.S_ISDIR(info.st_mode):
        return all(inactive(child, cutoff) for child in path.iterdir())
    return True


def prune(root, current):
    incoming = root / "incoming"
    if incoming.is_symlink():
        raise ValueError("Incoming directory must not be a symlink")
    cutoff = time.time() - 24 * 60 * 60
    failed = False
    for path in incoming.iterdir():
        if (not re.fullmatch(r"cd\.[A-Za-z0-9]+", path.name) or path.is_symlink()
                or not path.is_dir() or path == current):
            continue
        try:
            if inactive(path, cutoff):
                shutil.rmtree(path)
        except OSError:
            failed = True
    return not failed


if __name__ == "__main__":
    try:
        sys.exit(0 if prune(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()) else 1)
    except (OSError, ValueError, RecursionError):
        # The receiver emits a generic warning, without paths or private data.
        sys.exit(1)
