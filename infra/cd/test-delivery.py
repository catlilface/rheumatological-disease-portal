"""Exercise receiver state/locking and sender validation without real servers."""
import fcntl
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import unittest

CD = Path(__file__).resolve().parent


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "portal"
        self.incoming = self.root / "incoming" / "cd.test"
        self.incoming.mkdir(parents=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text('''#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path
if os.environ.get("CD_TEST_DOCKER_FAIL") == sys.argv[1]:
    sys.exit(1)
containers = json.loads(os.environ.get("CD_TEST_CONTAINERS", "[]"))
if sys.argv[1:] == ["ps", "--all", "--quiet", "--no-trunc"]:
    print("\\n".join(item["Id"] for item in containers))
elif sys.argv[1] == "inspect":
    assert sys.argv[2:] == [item["Id"] for item in containers]
    print(json.dumps(containers))
elif sys.argv[1] == "compose":
    config_dir = Path(os.environ["DOCKER_CONFIG"])
    config = json.loads((config_dir / "config.json").read_text())
    for directory in [*config.get("cliPluginsExtraDirs", []), config_dir / "cli-plugins"]:
        plugin = Path(directory) / "docker-compose"
        if plugin.is_file() and os.access(plugin, os.X_OK):
            os.execv(str(plugin), [str(plugin), *sys.argv[2:]])
    sys.exit(98)
elif sys.argv[1:] == ["context", "inspect"]:
    config_dir = Path(os.environ["DOCKER_CONFIG"])
    config = json.loads((config_dir / "config.json").read_text())
    name = os.environ.get("DOCKER_CONTEXT") or config.get("currentContext") or "default"
    if name == "default":
        context = {"Name": "default", "Endpoints": {"docker": {"Host": "unix:///var/run/docker.sock"}}}
    else:
        digest = hashlib.sha256(name.encode()).hexdigest()
        context = json.loads((config_dir / "contexts/meta" / digest / "meta.json").read_text())
        tls = config_dir / "contexts/tls" / digest / "docker"
        context["TLSMaterial"] = {"docker": sorted(path.name for path in tls.iterdir())}
    print(json.dumps([context]))
else:
    sys.exit(99)
''')
        docker.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"}
        self.env.pop("CD_TEST_FAIL_RESTART", None)
        self.secret = "PASSWORD='literal $(touch should-not-exist)'\n"
        self.bundle()

    def bundle(self, extra=None):
        files = {
            "infra/cd/restart.sh": r"""#!/usr/bin/env bash
set -euo pipefail
[[ ${CD_TEST_FAIL_RESTART:-0} == 0 ]] || exit 47
[[ $TAG_NAME =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
if [[ -n ${CD_TEST_PAUSE:-} ]]; then
    touch "$CD_TEST_PAUSE.ready"
    while [[ ! -f "$CD_TEST_PAUSE" ]]; do sleep 0.02; done
fi
if [[ -n ${CD_TEST_AUTH_CAPTURE:-} ]]; then
    cp "$DOCKER_CONFIG/config.json" "$CD_TEST_AUTH_CAPTURE"
fi
if [[ -n ${CD_TEST_COMPOSE_CAPTURE:-} ]]; then
    docker compose version > "$CD_TEST_COMPOSE_CAPTURE"
fi
if [[ -n ${CD_TEST_CONTEXT_CAPTURE:-} ]]; then
    docker context inspect > "$CD_TEST_CONTEXT_CAPTURE"
fi
mkdir -p "$MIS_SECRET_DIR"
[[ -f "$MIS_SECRET_DIR/key" ]] || printf stable-key > "$MIS_SECRET_DIR/key"
printf '%s' "$MIS_SECRET_DIR" > "$DEPLOY_DIR/secret-location"
""",
        }
        if extra:
            files.update(extra)
        with tarfile.open(self.incoming / "portal.tar.gz", "w:gz") as archive:
            for name, value in files.items():
                data = value.encode()
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o644
                archive.addfile(info, io.BytesIO(data))
        (self.incoming / ".env").write_text(self.secret)

    def apply(self, tag="v1.6.2", project="cd-test"):
        return subprocess.run(
            ["bash", str(CD / "apply.sh"), str(self.root), tag,
             project, str(self.incoming)],
            env=self.env, capture_output=True, text=True, timeout=15,
        )

    def abandoned_upload(self, name):
        directory = self.root / "incoming" / name
        directory.mkdir()
        for filename in (".env", "registry-token", "portal.tar.gz"):
            path = directory / filename
            path.write_text("synthetic-old-private-data")
            os.utime(path, (1, 1))
        os.utime(directory, (1, 1))
        return directory

    def test_locked_deployment_reaps_only_inactive_receiver_uploads(self):
        stale = self.abandoned_upload("cd.abandoned")
        recent = self.abandoned_upload("cd.recent")
        os.utime(recent, None)
        uploading = self.abandoned_upload("cd.uploading")
        os.utime(uploading / "portal.tar.gz", None)
        unknown = self.abandoned_upload("manual-backup")
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep").write_text("unrelated")
        link = self.root / "incoming/cd.link"
        link.symlink_to(outside, target_is_directory=True)
        # An old current attempt still has to execute successfully.
        for path in [*self.incoming.iterdir(), self.incoming]: os.utime(path, (1, 1))
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(stale.exists())
        self.assertTrue(recent.is_dir())
        self.assertTrue(uploading.is_dir())
        self.assertTrue(unknown.is_dir())
        self.assertTrue(link.is_symlink())
        self.assertTrue((outside / "keep").is_file())
        self.assertFalse(self.incoming.exists())
        self.assertNotIn("synthetic-old-private-data", result.stdout + result.stderr)

    def old_releases(self):
        releases = []
        for index in range(12):
            path = self.root / "releases" / f"v1.6.2.old{index}"
            path.mkdir(parents=True)
            (path / ".env").write_text("obsolete-secret")
            (path / "deploy.log").write_text("old diagnostics")
            os.utime(path, (100 + index, 100 + index))
            releases.append(path)
        return releases

    def test_release_retention_after_success_and_failure(self):
        # Removing pruning or running it only on success leaks old private files.
        for fail in (False, True):
            with self.subTest(failed_restart=fail):
                self.root = self.base / f"portal-{fail}"
                self.incoming = self.root / "incoming/cd.test"
                self.incoming.mkdir(parents=True)
                self.bundle()
                old = self.old_releases()
                outside = self.base / f"outside-{fail}"
                outside.mkdir()
                (outside / "keep").write_text("unrelated")
                link = self.root / "releases/v1.6.2.link"
                link.symlink_to(outside, target_is_directory=True)
                unknown = self.root / "releases/manual-backup"
                unknown.mkdir()
                self.env["CD_TEST_FAIL_RESTART"] = "1" if fail else "0"
                result = self.apply()
                self.assertEqual(result.returncode, 47 if fail else 0, result.stderr)
                retained = set((self.root / "releases").iterdir())
                self.assertEqual(retained.intersection(old), set(old[8:]))
                self.assertEqual(len(retained - {link, unknown}), 5)
                self.assertTrue(link.is_symlink())
                self.assertTrue((outside / "keep").is_file())
                self.assertTrue(unknown.is_dir())

    def test_retention_preserves_current_and_all_container_references(self):
        self.assertEqual(self.apply().returncode, 0)
        current = (self.root / "current").resolve()
        os.utime(current, (1, 1))
        old = self.old_releases()
        self.env["CD_TEST_CONTAINERS"] = json.dumps([
            {"Id": "working", "Config": {"Labels": {
                "com.docker.compose.project.working_dir": str(old[0])}}, "Mounts": []},
            {"Id": "config", "Config": {"Labels": {
                "com.docker.compose.project.config_files": f"{old[1]}/deploy.yml,/elsewhere/override.yml"}}, "Mounts": []},
            {"Id": "bind", "Config": {"Labels": {}},
             "Mounts": [{"Type": "bind", "Source": f"{old[2]}/config", "Destination": "/config"}]},
        ])
        self.incoming.mkdir()
        self.bundle()
        self.env["CD_TEST_FAIL_RESTART"] = "1"
        result = self.apply()
        self.assertEqual(result.returncode, 47, result.stderr)
        self.assertEqual((self.root / "current").resolve(), current)
        self.assertTrue((current / ".env").is_file())
        retained = set((self.root / "releases").iterdir())
        self.assertEqual(retained.intersection(old), set(old[:3] + old[8:]))

    def test_retention_skips_deletion_if_container_inventory_is_unavailable(self):
        old = self.old_releases()
        for failure, containers in (("ps", []), ("inspect", [{"Id": "unreadable"}])):
            with self.subTest(failure=failure):
                self.incoming.mkdir(exist_ok=True)
                self.bundle()
                self.env["CD_TEST_DOCKER_FAIL"] = failure
                self.env["CD_TEST_CONTAINERS"] = json.dumps(containers)
                result = self.apply()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Release cleanup skipped", result.stderr)
                self.assertTrue(all(path.is_dir() for path in old))

    def test_retention_preserves_releases_inside_a_container_bind_mount(self):
        old = self.old_releases()
        self.env["CD_TEST_CONTAINERS"] = json.dumps([
            {"Id": "parent-bind", "Config": {"Labels": {}},
             "Mounts": [{"Type": "bind", "Source": str(self.root), "Destination": "/portal"}]},
        ])
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all((path / ".env").is_file() for path in old))

    def test_success_and_retry_keep_secrets_and_private_env(self):
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        current = self.root / "current"
        first = current.resolve()
        self.assertEqual((current / ".env").read_text(), self.secret)
        self.assertEqual((current / ".env").stat().st_mode & 0o777, 0o600)
        key = self.root / "shared/secrets/key"
        inode = key.stat().st_ino
        self.assertFalse(self.incoming.exists())
        self.incoming.mkdir()
        self.bundle()
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(first, current.resolve())
        self.assertEqual(key.stat().st_ino, inode)
        self.assertEqual(key.read_text(), "stable-key")
        self.assertEqual((current / "secret-location").read_text(), str(key.parent))
        self.assertNotIn(self.secret.strip(), result.stdout + result.stderr)

    def test_failed_restart_keeps_current_pointer_and_cleans_credentials(self):
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        previous = (self.root / "current").resolve()
        self.incoming.mkdir()
        self.bundle()
        (self.incoming / "registry-token").write_text("synthetic-registry-token")
        (self.incoming / "registry-user").write_text("test-user")
        self.env["CD_TEST_FAIL_RESTART"] = "1"
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "current").resolve(), previous)
        self.assertFalse(self.incoming.exists())
        self.assertFalse(list(self.root.glob("registry.*")))
        self.assertNotIn("synthetic-registry-token", result.stdout + result.stderr)

    def test_active_lock_rejects_another_deployment(self):
        abandoned = self.abandoned_upload("cd.abandoned")
        with (self.root / "deploy.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already running", result.stderr)
        self.assertFalse((self.root / "current").exists())
        self.assertFalse(self.incoming.exists())
        self.assertTrue(abandoned.is_dir())

    def test_path_traversal_is_rejected(self):
        self.bundle({"../../escape": "unsafe"})
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "current").exists())
        self.assertFalse((self.root / "escape").exists())
        self.assertFalse(self.incoming.exists())

    def test_lock_is_held_until_the_running_restart_finishes(self):
        old = self.old_releases()
        pause = self.base / "resume"
        env = {**self.env, "CD_TEST_PAUSE": str(pause)}
        first = subprocess.Popen(
            ["bash", str(CD / "apply.sh"), str(self.root), "v1.6.2",
             "cd-test", str(self.incoming)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 5
            while not Path(str(pause) + ".ready").exists():
                self.assertIsNone(first.poll(), "First deployment exited before reaching restart")
                self.assertLess(time.monotonic(), deadline, "First deployment did not reach restart")
                time.sleep(0.02)
            self.incoming = self.root / "incoming/cd.second"
            self.incoming.mkdir()
            self.bundle()
            second = self.apply()
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("already running", second.stderr)
            self.assertTrue(all(path.is_dir() for path in old))
        finally:
            pause.touch()
            stdout, stderr = first.communicate(timeout=10)
        self.assertEqual(first.returncode, 0, stdout + stderr)

    def test_invalid_tag_cannot_execute_commands(self):
        result = self.apply("v1.6.2;touch injected")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid release tag", result.stderr)
        self.assertFalse((self.root / "current").exists())

    def test_project_identity_cannot_change_after_deployment(self):
        self.assertEqual(self.apply().returncode, 0)
        previous = (self.root / "current").resolve()
        self.incoming.mkdir()
        self.bundle()
        result = self.apply(project="another-project")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("project", result.stderr.lower())
        self.assertEqual((self.root / "current").resolve(), previous)
        self.assertEqual(len(list((self.root / "releases").iterdir())), 1)

    def test_older_release_cannot_replace_newer_successful_release(self):
        self.assertEqual(self.apply().returncode, 0)
        previous = (self.root / "current").resolve()
        self.incoming.mkdir()
        self.bundle()
        result = self.apply(tag="v1.6.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("older", result.stderr.lower())
        self.assertEqual((self.root / "current").resolve(), previous)

    def test_missing_persistent_keys_cannot_be_regenerated_on_update(self):
        self.assertEqual(self.apply().returncode, 0)
        key = self.root / "shared/secrets/key"
        key.unlink()
        self.incoming.mkdir()
        self.bundle()
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("secrets", result.stderr.lower())
        self.assertFalse(key.exists())

    def test_registry_auth_never_invokes_persistent_credential_helpers(self):
        docker = self.bin / "docker"
        docker.write_text("#!/bin/sh\n[ \"$1\" != login ] || exit 99\n")
        (self.incoming / "registry-token").write_text("synthetic-registry-token")
        (self.incoming / "registry-user").write_text("test-user")
        capture = self.base / "captured-auth.json"
        self.env["CD_TEST_AUTH_CAPTURE"] = str(capture)
        result = self.apply()
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(capture.read_text())
        auth = base64.b64decode(config["auths"]["ghcr.io"]["auth"]).decode()
        self.assertEqual(auth, "test-user:synthetic-registry-token")
        self.assertEqual(capture.stat().st_mode & 0o777, 0o600)
        self.assertFalse(list(self.root.glob("registry.*")))
        self.assertNotIn("synthetic-registry-token", result.stdout + result.stderr)

    def test_registry_auth_preserves_user_compose_plugin_discovery(self):
        metadata = ('if [ "$1" = docker-cli-plugin-metadata ]; then\n'
                    '  printf \'%s\\n\' \'{"SchemaVersion":"0.1.0","Vendor":"CD test",'
                    '"Version":"v2.24.0","ShortDescription":"Compose discovery fixture"}\'\n'
                    '  exit 0\nfi\n')
        for extra in (False, True, None):
            with self.subTest(configured_extra_directory=extra):
                self.root = self.base / f"portal-{extra}"
                self.incoming = self.root / "incoming/cd.test"
                self.incoming.mkdir(parents=True)
                self.bundle()
                original = self.base / f"docker config {extra}"
                local = original / "cli-plugins"
                local.mkdir(parents=True)
                plugin = local / "docker-compose"
                plugin.write_text("#!/bin/sh\n" + metadata + "printf 'per-user-compose\\n'\n")
                plugin.chmod(0o755)
                config = {"auths": {"other.example": {"auth": "private-original-auth"}},
                          "credsStore": "persistent-helper", "credHelpers": {"ghcr.io": "persistent-helper"}}
                if extra:
                    custom = self.base / "extra plugins"
                    custom.mkdir()
                    custom_plugin = custom / "docker-compose"
                    custom_plugin.write_text("#!/bin/sh\n" + metadata + "printf 'extra-compose\\n'\n")
                    custom_plugin.chmod(0o755)
                    config["cliPluginsExtraDirs"] = [str(custom)]
                original_config = json.dumps(config)
                if extra is not None:
                    (original / "config.json").write_text(original_config)
                (self.incoming / "registry-token").write_text("synthetic-registry-token")
                (self.incoming / "registry-user").write_text("test-user")
                capture = self.base / f"temporary-auth-{extra}.json"
                version = self.base / f"compose-version-{extra}"
                self.env.update(DOCKER_CONFIG=str(original), CD_TEST_AUTH_CAPTURE=str(capture),
                                CD_TEST_COMPOSE_CAPTURE=str(version))
                result = self.apply()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(version.read_text(), "extra-compose\n" if extra else "per-user-compose\n")
                temporary_config = json.loads(capture.read_text())
                self.assertNotIn("credsStore", temporary_config)
                self.assertNotIn("credHelpers", temporary_config)
                self.assertEqual(set(temporary_config["auths"]), {"ghcr.io"})
                if extra is None:
                    self.assertFalse((original / "config.json").exists())
                else:
                    self.assertEqual((original / "config.json").read_text(), original_config)
                self.assertTrue(plugin.is_file())
                self.assertFalse(list(self.root.glob("registry.*")))
                self.assertNotIn("synthetic-registry-token", result.stdout + result.stderr)

    def test_registry_auth_preserves_selected_context_and_tls_metadata(self):
        for override in (False, True):
            with self.subTest(environment_override=override):
                self.root = self.base / f"portal-context-{override}"
                self.incoming = self.root / "incoming/cd.test"
                self.incoming.mkdir(parents=True)
                self.bundle()
                original = self.base / f"docker context config {override}"
                for name in ("selected", "overridden"):
                    digest = hashlib.sha256(name.encode()).hexdigest()
                    metadata = original / "contexts/meta" / digest / "meta.json"
                    metadata.parent.mkdir(parents=True)
                    metadata.write_text(json.dumps({"Name": name, "Metadata": {}, "Endpoints": {
                        "docker": {"Host": f"tcp://{name}.invalid:2376", "SkipTLSVerify": False}}}))
                    tls = original / "contexts/tls" / digest / "docker"
                    tls.mkdir(parents=True)
                    for filename in ("ca.pem", "cert.pem", "key.pem"):
                        (tls / filename).write_text("synthetic-context-tls")
                (original / "config.json").write_text(json.dumps({"currentContext": "selected",
                    "credsStore": "persistent-helper", "credHelpers": {"ghcr.io": "persistent-helper"}}))
                before = {path.relative_to(original): path.read_bytes()
                          for path in original.rglob("*") if path.is_file()}
                (self.incoming / "registry-token").write_text("synthetic-registry-token")
                (self.incoming / "registry-user").write_text("test-user")
                context_capture = self.base / f"context-{override}.json"
                auth_capture = self.base / f"auth-{override}.json"
                self.env.update(DOCKER_CONFIG=str(original), CD_TEST_CONTEXT_CAPTURE=str(context_capture),
                                CD_TEST_AUTH_CAPTURE=str(auth_capture))
                self.env.pop("DOCKER_CONTEXT", None)
                if override: self.env["DOCKER_CONTEXT"] = "overridden"
                result = self.apply()
                self.assertEqual(result.returncode, 0, result.stderr)
                context, = json.loads(context_capture.read_text())
                selected = "overridden" if override else "selected"
                self.assertEqual(context["Endpoints"]["docker"]["Host"], f"tcp://{selected}.invalid:2376")
                self.assertEqual(set(context["TLSMaterial"]["docker"]), {"ca.pem", "cert.pem", "key.pem"})
                config = json.loads(auth_capture.read_text())
                self.assertEqual(config["currentContext"], "selected")
                self.assertNotIn("credsStore", config)
                self.assertNotIn("credHelpers", config)
                self.assertEqual(set(config["auths"]), {"ghcr.io"})
                after = {path.relative_to(original): path.read_bytes()
                         for path in original.rglob("*") if path.is_file()}
                self.assertEqual(after, before)
                self.assertFalse(list(self.root.glob("registry.*")))
                self.assertNotIn("synthetic-registry-token", result.stdout + result.stderr)

    def test_sender_rejects_missing_or_injected_settings_before_network(self):
        for value in ("", "server\nProxyCommand touch injected", "-oProxyCommand=bad"):
            with self.subTest(host=value):
                env = {**self.env, "TAG_NAME": "v1.6.2", "DEPLOY_HOST": value,
                       "DEPLOY_PORT": "22", "DEPLOY_USER": "runner",
                       "DEPLOY_PATH": str(self.root), "DEPLOY_PROJECT_NAME": "cd-test",
                       "DEPLOY_SSH_KEY": "synthetic", "DEPLOY_KNOWN_HOSTS": "synthetic",
                       "DEPLOY_ENV_FILE": self.secret}
                result = subprocess.run(["bash", str(CD / "send.sh")], env=env,
                                        capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DEPLOY_HOST", result.stderr)
                self.assertNotIn(self.secret.strip(), result.stdout + result.stderr)

    def test_next_sender_reaps_upload_left_after_ssh_disconnected(self):
        # Execute send.sh and its uploaded receiver, replacing only SSH/SCP.
        ssh = self.bin / "ssh"
        ssh.write_text('''#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path
if Path(os.environ["CD_TEST_OFFLINE"]).exists():
    sys.exit(255)
command = sys.argv[sys.argv.index("cd-target") + 1]
sys.exit(subprocess.call(["bash", "-c", command]))
''')
        ssh.chmod(0o755)
        scp = self.bin / "scp"
        scp.write_text('''#!/usr/bin/env python3
import os, shutil, sys
from pathlib import Path
destination = Path(sys.argv[-1].removeprefix("cd-target:"))
for source in sys.argv[3:-1]:
    shutil.copy(source, destination / Path(source).name)
if os.environ.get("CD_TEST_DROP_AFTER_UPLOAD") == "1":
    Path(os.environ["CD_TEST_OFFLINE"]).touch()
''')
        scp.chmod(0o755)
        key = self.base / "client-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                       check=True, capture_output=True)
        offline = self.base / "offline"
        env = {**self.env, "TAG_NAME": "v1.6.2", "DEPLOY_HOST": "test-server", "DEPLOY_PORT": "22",
               "DEPLOY_USER": "runner", "DEPLOY_PATH": str(self.root), "DEPLOY_PROJECT_NAME": "cd-test",
               "DEPLOY_SSH_KEY": key.read_text(), "DEPLOY_KNOWN_HOSTS": "synthetic-known-host",
               "DEPLOY_ENV_FILE": self.secret, "DEPLOY_BUNDLE": str(self.incoming / "portal.tar.gz"),
               "GH_TOKEN": "synthetic-registry-token", "GHCR_USER": "test-user",
               "CD_TEST_OFFLINE": str(offline), "CD_TEST_DROP_AFTER_UPLOAD": "1"}
        failed = subprocess.run(["bash", str(CD / "send.sh")], env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(failed.returncode, 255, failed.stderr)
        abandoned = [path for path in self.incoming.parent.iterdir() if path != self.incoming]
        self.assertEqual(len(abandoned), 1)
        orphan = abandoned[0]
        self.assertEqual((orphan / ".env").read_text(), self.secret + "\n")
        self.assertTrue((orphan / "registry-token").is_file())
        for path in [*orphan.iterdir(), orphan]: os.utime(path, (1, 1))
        offline.unlink()
        env.pop("CD_TEST_DROP_AFTER_UPLOAD")
        recovered = subprocess.run(["bash", str(CD / "send.sh")], env=env,
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertFalse(orphan.exists())
        self.assertTrue((self.root / "current/.env").is_file())
        for result in (failed, recovered):
            self.assertNotIn("synthetic-registry-token", result.stdout + result.stderr)
            self.assertNotIn(self.secret.strip(), result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
