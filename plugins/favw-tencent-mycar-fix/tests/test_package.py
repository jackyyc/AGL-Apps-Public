#!/usr/bin/env python3
"""Regression tests for the favw-tencent-mycar-fix package and its patch contract."""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL_SCRIPTS = (
    "run.sh",
    "cleanup.sh",
    "manager/common.sh",
    "manager/install.sh",
    "manager/restore.sh",
    "manager/manager.sh",
)
UPX_SHA256 = "d07ae3136e54eb25c5681e78a3bc206d7858570338dec8e741149f983663b7de"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class ManifestTest(unittest.TestCase):
    def test_manifest_identity_and_lifecycle(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 1)
        self.assertRegex(manifest["id"], r"^[a-z0-9][a-z0-9-]{0,31}$")
        self.assertEqual(manifest["id"], "favw-tencent-mycar-fix")
        self.assertRegex(manifest["version"], r"^[0-9]+(?:\.[0-9]+){1,3}$")
        self.assertEqual(manifest["supported_system_versions"], ["3001"])
        self.assertEqual(manifest["type"], "daemon")
        self.assertFalse(manifest["autostart"])
        self.assertEqual(manifest["entrypoint"], "run.sh")
        self.assertEqual(manifest["cleanup_entrypoint"], "cleanup.sh")
        self.assertEqual(manifest["ready"], {"type": "file", "stable_sec": 2})
        self.assertGreaterEqual(manifest["start_timeout_sec"], 90)
        self.assertGreaterEqual(manifest["stop_timeout_sec"], 90)

    def test_entrypoints_exec_the_manager(self):
        run = (ROOT / "run.sh").read_text(encoding="utf-8")
        cleanup = (ROOT / "cleanup.sh").read_text(encoding="utf-8")
        self.assertIn('exec /bin/sh "$PLUGIN_DIR/manager/manager.sh" serve', run)
        self.assertIn('exec /bin/sh "$PLUGIN_DIR/manager/manager.sh" cleanup', cleanup)


class ScriptTest(unittest.TestCase):
    def test_shell_scripts_parse(self):
        for name in SHELL_SCRIPTS:
            with self.subTest(script=name):
                result = subprocess.run(
                    ["sh", "-n", str(ROOT / name)], capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_shell_scripts_are_posix_text(self):
        for name in SHELL_SCRIPTS:
            data = (ROOT / name).read_bytes()
            self.assertTrue(data.startswith(b"#!/bin/sh\n"), name)
            self.assertNotIn(b"\r", data, name)
            self.assertTrue(data.endswith(b"\n"), name)

    def test_installer_guards_the_firmware_and_the_factory_files(self):
        common = (ROOT / "manager/common.sh").read_text(encoding="utf-8")
        install = (ROOT / "manager/install.sh").read_text(encoding="utf-8")
        self.assertIn("PATCH_OFFSET=0x789fac", common)
        self.assertIn("EVENT_3001.01_251202/build_icas3cn/", common)
        self.assertIn("HASH_STOCK=51225cb0", common)
        self.assertIn("HASH_UNPACKED=c8131447", common)
        self.assertIn("HASH_REPAIR=5ca5566d", common)
        self.assertIn("HASH_PROTOCOL=d9865f80", common)
        self.assertIn("HASH_SDK=bbf26f38", common)
        self.assertIn("HASH_UPX=" + UPX_SHA256, common)
        self.assertIn("firmware_ok || die", install)
        self.assertIn('require_readonly_mount "$STOCK/MXNavi/$component"', install)
        self.assertIn('matches "$repair" "$HASH_REPAIR" || die', install)
        # The 95 second rollback timer must stay armed while the link is switched.
        self.assertIn("--on-active=95s", install)
        self.assertIn('systemctl is-active --quiet "$TIMER.timer" || die', install)

    def test_restore_is_idempotent_and_bounded(self):
        restore = (ROOT / "manager/restore.sh").read_text(encoding="utf-8")
        self.assertIn('case "$current" in', restore)
        self.assertIn('*) die "导航链接指向其他目录 $current" ;;', restore)
        self.assertIn('owned_directory "$directory" || die', restore)

    def test_runtime_paths_are_the_tencentmycar_fix_ones(self):
        common = (ROOT / "manager/common.sh").read_text(encoding="utf-8")
        install = (ROOT / "manager/install.sh").read_text(encoding="utf-8")
        restore = (ROOT / "manager/restore.sh").read_text(encoding="utf-8")
        self.assertIn('DEPLOYED="$NAVI_ROOT/favw-3001-tencentmycar-fix"', common)
        self.assertIn("MARKER=favw-3001-tencentmycar-fix-direct-stock", common)
        # The rollback timer is a separate shell process and repeats the path.
        self.assertIn("/data/lge/navi/favw-3001-tencentmycar-fix", install)
        self.assertNotIn("favw-3001-faw-popup-r1", install + common + restore)
        self.assertNotIn("TRIAL", common + restore)

    def test_manager_supervises_and_restores_on_stop(self):
        manager = (ROOT / "manager/manager.sh").read_text(encoding="utf-8")
        self.assertIn("patched_running", manager)
        self.assertIn('printf \'READY\\n\' > "$TMP/ready"', manager)
        self.assertIn('printf \'CLEAN\\n\' > "$TMP/cleanup.status"', manager)
        self.assertIn('printf \'FAILED: 原厂导航未确认恢复\\n\'', manager)


class UpstreamBinaryTest(unittest.TestCase):
    def test_bundled_upx_is_the_pinned_aarch64_build(self):
        data = (ROOT / "bin/upx").read_bytes()
        self.assertEqual(sha256(data), UPX_SHA256)
        self.assertEqual(data[:4], b"\x7fELF")
        self.assertEqual(data[4], 2)  # ELFCLASS64
        self.assertEqual(data[5], 1)  # little endian
        machine = struct.unpack_from("<H", data, 18)[0]
        self.assertEqual(machine, 183)  # EM_AARCH64

    def test_upx_licence_is_shipped(self):
        for name in ("bin/UPX-LICENSE", "bin/UPX-COPYING"):
            self.assertGreater((ROOT / name).stat().st_size, 0, name)


class BuildTest(unittest.TestCase):
    def setUp(self):
        # Keep build output next to the plugin: some sandboxes deny deletes in
        # the system temporary directory, and mkdtemp() directories are private
        # enough that child processes cannot create files in them.
        self.temporary = ROOT / f".build-test-{os.getpid()}"
        shutil.rmtree(self.temporary, ignore_errors=True)
        self.temporary.mkdir()
        os.chmod(self.temporary, 0o777)

    def tearDown(self):
        shutil.rmtree(self.temporary, ignore_errors=True)

    def build(self, target):
        target.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [sys.executable, "-B", str(ROOT / "build.py"), "--output", str(target)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            self.fail(f"build.py failed: {result.stderr.strip()}")
        return next(target.glob("*.tar.gz"))

    def test_package_is_deterministic_and_verifies(self):
        archive = self.build(self.temporary / "first")
        again = self.build(self.temporary / "second")
        self.assertEqual(archive.read_bytes(), again.read_bytes())
        subprocess.run(
            [sys.executable, "-B", str(ROOT / "verify_package.py"), str(archive)],
            check=True, capture_output=True,
        )

    def test_package_contents_and_permissions(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        archive = self.build(self.temporary / "package")
        self.assertEqual(archive.name, f"{manifest['id']}-{manifest['version']}.tar.gz")
        with tarfile.open(archive) as package:
            names = {member.name: member for member in package.getmembers()}
            self.assertNotIn("tests/test_package.py", names)
            self.assertNotIn("build.py", names)
            self.assertEqual(names["bin/upx"].mode & 0o777, 0o755)
            self.assertEqual(names["manifest.json"].mode & 0o777, 0o644)
            installed = json.load(package.extractfile("manifest.json"))
            self.assertEqual(installed["id"], manifest["id"])
            self.assertEqual(installed["version"], manifest["version"])


if __name__ == "__main__":
    unittest.main()
