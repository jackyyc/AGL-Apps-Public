"""Check catalog completeness and shared package publishing without remote writes."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("plugin_release", Path(__file__).with_name("plugin-release.py"))
release = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release
SPEC.loader.exec_module(release)


class SharedReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / "plugins/http-gateway-patch"
        self.directory.mkdir(parents=True)
        self.manifest = {"id": "http-gateway-patch", "version": "1.0.4", "supported_system_versions": ["2995"]}
        self.package = release.Package(
            ["http-gateway-patch", "HTTP网关补丁", "网络工具", "1.0.3", "box", "实验性插件，谨慎使用", "实验性插件，谨慎使用"],
            self.directory / "plugin.json", {"version": "1.0.3"}, self.manifest,
        )
        (self.directory / "catalog-entry.json").write_text('{"prerelease":true}')
        self.archive = self.root / self.package.filename
        with tarfile.open(self.archive, "w:gz") as archive:
            raw = json.dumps(self.manifest).encode()
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(raw)
            archive.addfile(entry, io.BytesIO(raw))
        self.digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.archive.with_name(self.archive.name + ".sha256").write_bytes(release.checksum(self.digest, self.archive.name))

    def release_fixture(self, draft=False):
        return {
            "id": 123, "tag_name": self.package.tag, "draft": draft, "target_commitish": "a" * 40,
            "assets": [
                {"id": 456, "name": self.archive.name, "state": "uploaded", "digest": "sha256:" + self.digest},
                {"id": 457, "name": self.archive.name + ".sha256", "state": "uploaded",
                 "digest": "sha256:" + hashlib.sha256(release.checksum(self.digest, self.archive.name)).hexdigest()},
            ],
        }

    def test_first_release_has_experimental_notice_and_prerelease_flag(self):
        with patch.object(release, "github_json", return_value=self.release_fixture(draft=True)) as api, \
                patch.object(release, "git_has", return_value=False), patch.object(release, "run"), \
                contextlib.redirect_stdout(io.StringIO()):
            asset = release.publish_release("test/fixture", self.package, None, self.archive, self.digest, "a" * 40)
        args = api.call_args.args
        self.assertIn("prerelease=true", args)
        self.assertIn("body=实验性插件，谨慎使用\n\nBetterMEB package for Linux ARM64.\n\nSHA-256: `" + self.digest + "`", args)
        self.assertEqual(asset, 456)
        (self.directory / "catalog-entry.json").unlink()
        self.assertFalse(self.package.prerelease)

    def test_pending_version_prepares_build_and_checksum_on_hosted_runner(self):
        output = self.root / "output"
        with patch.object(release, "releases", return_value={}), \
                patch.object(release, "catalog", return_value=([], [self.package])), \
                patch.object(release, "git_has", return_value=False), \
                patch.object(release, "build", return_value=self.archive) as build, \
                contextlib.redirect_stdout(io.StringIO()):
            release.prepare("test/fixture", output, "hosted")
        build.assert_called_once()
        self.assertEqual((output / self.archive.name).read_bytes(), self.archive.read_bytes())
        self.assertEqual((output / (self.archive.name + ".sha256")).read_bytes(), release.checksum(self.digest, self.archive.name))

    def test_published_version_is_reused_and_different_bytes_are_rejected(self):
        self.package.descriptor.update(
            id=self.package.id, version="1.0.4", sha256=self.digest,
            downloadUrl="https://api.github.com/repos/test/fixture/contents/packages/http-gateway-patch-1.0.4.tar.gz?ref=" + "a" * 40,
        )
        with patch.object(release, "releases", return_value={self.package.tag: self.release_fixture()}), \
                patch.object(release, "catalog", return_value=([], [self.package])), \
                patch.object(release, "build") as build:
            release.prepare("test/fixture", self.root / "output", "hosted")
        build.assert_not_called()
        self.package.descriptor["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "differs from the published catalog"):
            self.package.validate_archive(self.archive.read_bytes())

    def test_stale_source_does_not_publish(self):
        with patch.object(release, "git_text", side_effect=["a" * 40, "b" * 40 + "\trefs/heads/main"]), \
                patch.object(release, "releases") as releases, \
                patch.object(release, "store_packages") as store, \
                contextlib.redirect_stdout(io.StringIO()):
            release.publish("test/fixture", self.root, "main")
        releases.assert_not_called()
        store.assert_not_called()


class CatalogCompletenessTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "plugins/ble-tpms").mkdir(parents=True)
        self.manifest = {"id": "ble-tpms", "version": "0.1.4", "supported_system_versions": ["2995"]}
        self.directory = self.root / "plugins/ble-tpms"
        (self.directory / "manifest.json").write_text(json.dumps(self.manifest))

    def test_manifest_without_catalog_entry_is_rejected(self):
        (self.root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n")
        with patch.object(release, "ROOT", self.root), self.assertRaisesRegex(ValueError, "missing from catalog.tsv"):
            release.catalog()

    def test_descriptor_without_catalog_entry_is_rejected(self):
        (self.directory / "manifest.json").unlink()
        (self.directory / "plugin.json").write_text(json.dumps({"id": "ble-tpms"}))
        (self.root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n")
        with patch.object(release, "ROOT", self.root), self.assertRaisesRegex(ValueError, "missing from catalog.tsv"):
            release.catalog()

    def register(self):
        row = ["ble-tpms", "蓝牙胎压", "车辆功能", "0.1.4", "trip", "四轮显示", "支持2995"]
        (self.root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(row) + "\n")
        (self.directory / "plugin.json").write_text(json.dumps({
            "id": "ble-tpms", "version": "0.1.4", "type": "bettermeb", "supportedSystemVersions": ["2995"],
        }))

    def test_registered_package_is_accepted(self):
        self.register()
        with patch.object(release, "ROOT", self.root):
            rows, packages = release.catalog()
        self.assertEqual(len(rows), 1)
        self.assertEqual([(p.id, p.version) for p in packages], [("ble-tpms", "0.1.4")])

    def test_catalog_without_download_descriptor_is_rejected(self):
        self.register()
        (self.directory / "plugin.json").unlink()
        with patch.object(release, "ROOT", self.root), self.assertRaises(FileNotFoundError):
            release.catalog()

    def test_version_mismatch_is_rejected(self):
        self.register()
        descriptor = self.directory / "plugin.json"
        value = json.loads(descriptor.read_text())
        value["version"] = "0.1.3"
        descriptor.write_text(json.dumps(value))
        with patch.object(release, "ROOT", self.root), self.assertRaisesRegex(ValueError, "identity differs"):
            release.catalog()

    def test_tpms_uses_pinned_hosted_inputs_and_verifies_built_archive(self):
        self.register()
        with patch.object(release, "ROOT", self.root):
            _, packages = release.catalog()
        inputs = self.root / "inputs"
        jdk = self.root / "jdk"
        inputs.mkdir()
        jdk.mkdir()
        output = self.root / "output"
        with patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": str(inputs), "JAVA_HOME": str(jdk)}), \
                patch.object(release, "run") as run:
            archive = release.build(packages[0], output)
        commands = [call.args for call in run.call_args_list]
        self.assertEqual(commands[0][1:5], ("-B", "-m", "unittest", "discover"))
        self.assertEqual(commands[1][0:2], ("sh", "-n"))
        build = commands[2]
        self.assertEqual(build[1], self.directory / "build.py")
        self.assertEqual(build[build.index("--hmi-jar") + 1], inputs.resolve() / "2995/MIBHMI-STD-HCN1.1.134-bin.jar")
        self.assertEqual(build[build.index("--osgi-jar") + 1], inputs.resolve() / "2995/osgi.jar")
        self.assertEqual(build[build.index("--jdk") + 1], jdk.resolve())
        self.assertEqual(commands[3][1:3], (self.directory / "tools/verify_package.py", archive))
        self.assertIn("ble-tpms", release.HOSTED_FIRMWARE_PLUGINS)
        self.assertNotIn("ble-tpms", release.SELF_HOSTED_PLUGINS)

    def test_new_tpms_version_requests_hosted_java(self):
        self.register()
        self.manifest["version"] = "0.1.5"
        (self.directory / "manifest.json").write_text(json.dumps(self.manifest))
        with patch.object(release, "ROOT", self.root), patch.object(release, "git_has", return_value=False):
            self.assertTrue(release.needs_hosted_firmware())


class ConsoleReleaseTest(unittest.TestCase):
    def test_console_build_uses_hosted_firmware_and_verifies_the_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/bench-console"
            directory.mkdir(parents=True)
            inputs, jdk = root / "inputs", root / "jdk"
            inputs.mkdir()
            jdk.mkdir()
            manifest = {"id": "bench-console", "version": "1.0.3", "supported_system_versions": ["3001"]}
            descriptor = {"id": "bench-console", "version": "1.0.2", "type": "bettermeb"}
            row = ["bench-console", "控制台", "界面增强", "1.0.2", "box", "终端", "支持3001"]
            package = release.Package(row, directory / "plugin.json", descriptor, manifest)
            with patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": str(inputs), "JAVA_HOME": str(jdk)}), \
                    patch.object(release, "run") as run:
                archive = release.build(package, root / "output")
            commands = [call.args for call in run.call_args_list]
            self.assertEqual(commands[0][1:5], ("-B", "-m", "unittest", "discover"))
            self.assertEqual(commands[1], ("sh", "-n", directory / "run.sh", directory / "cleanup.sh", directory / "hmi/load.sh"))
            self.assertEqual(commands[2][1], directory / "build.py")
            self.assertEqual(commands[2][commands[2].index("--inputs") + 1], inputs.resolve())
            self.assertEqual(commands[2][commands[2].index("--jdk") + 1], jdk.resolve())
            self.assertEqual(commands[3][1:], ("-B", directory / "verify_package.py", archive))
            self.assertEqual(archive.name, "bench-console-1.0.3.tar.gz")
            self.assertIn("bench-console", release.HOSTED_FIRMWARE_PLUGINS)
            with patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "git_has", return_value=False):
                self.assertTrue(release.needs_hosted_firmware())


class NSportStudioReleaseTest(unittest.TestCase):
    def test_source_manifest_and_multifirmware_inputs_build_on_hosted_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/nsport-studio"
            directory.mkdir(parents=True)
            manifest = {"id": "nsport-studio", "name": "N-SPORT 电子声浪", "version": "1.0.6", "supported_system_versions": ["2961", "2995", "3001"]}
            (directory / "manifest.json").write_text(json.dumps(manifest))
            descriptor = {"id": "nsport-studio", "version": "1.0.4", "type": "bettermeb", "supportedSystemVersions": ["2995"]}
            (directory / "plugin.json").write_text(json.dumps(descriptor))
            row = ["nsport-studio", "N-SPORT电子声浪", "声音效果", "1.0.4", "trip", "发动机音色", "实验性插件"]
            (root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(row) + "\n")
            with patch.object(release, "ROOT", root):
                _, packages = release.catalog()
            package = packages[0]
            self.assertTrue(package.pending)
            self.assertEqual(package.version, "1.0.6")
            inputs, jdk = root / "inputs", root / "jdk"
            inputs.mkdir()
            jdk.mkdir()
            with patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": str(inputs), "JAVA_HOME": str(jdk)}), \
                    patch.object(release, "run") as run:
                archive = release.build(package, root / "output")
            self.assertEqual(archive.name, "nsport-studio-1.0.6-bettermeb.tar.gz")
            self.assertEqual(run.call_args_list[1].args[1], directory / "build.py")
            self.assertEqual(run.call_args_list[2].args[2], directory / "verify_package.py")
            args = run.call_args_list[1].args
            self.assertEqual(args[args.index("--inputs") + 1], inputs.resolve())
            self.assertEqual(run.call_args_list[0].args[2], directory / "check.py")
            self.assertIn("nsport-studio", release.HOSTED_FIRMWARE_PLUGINS)
            self.assertNotIn("nsport-studio", release.SELF_HOSTED_PLUGINS)
            with patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "git_has", return_value=False):
                self.assertTrue(release.needs_hosted_firmware())
            with tarfile.open(root / archive.name, "w:gz") as tar:
                raw = json.dumps(manifest).encode()
                member = tarfile.TarInfo("manifest.json")
                member.size = len(raw)
                tar.addfile(member, io.BytesIO(raw))
            with patch.object(release, "releases", return_value={}), \
                    patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "git_has", return_value=False), \
                    patch.object(release, "build", return_value=root / archive.name), \
                    contextlib.redirect_stdout(io.StringIO()):
                release.prepare("test/fixture", root / "artifacts", "hosted")
            prepared = root / "artifacts/nsport-studio-1.0.6.tar.gz"
            self.assertEqual(prepared.read_bytes(), (root / archive.name).read_bytes())
            digest = hashlib.sha256(prepared.read_bytes()).hexdigest()
            self.assertEqual(prepared.with_name(prepared.name + ".sha256").read_bytes(), release.checksum(digest, prepared.name))


class CarLifeReleaseTest(unittest.TestCase):
    def test_new_version_uses_hosted_firmware_build_and_validates_the_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/carlife-fullscreen"
            directory.mkdir(parents=True)
            row = ["carlife-fullscreen", "CarLife 全屏", "界面增强", "0.1.0", "box", "投屏全屏", "支持2995"]
            manifest = {"id": row[0], "version": "0.1.1", "supported_system_versions": ["2995"]}
            descriptor = {"id": row[0], "version": "0.1.0", "type": "bettermeb", "supportedSystemVersions": ["2995"]}
            (directory / "manifest.json").write_text(json.dumps(manifest))
            (directory / "plugin.json").write_text(json.dumps(descriptor))
            (root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(row) + "\n")
            with patch.object(release, "ROOT", root):
                _, packages = release.catalog()
            package = packages[0]
            inputs, jdk = root / "inputs", root / "jdk"
            inputs.mkdir()
            jdk.mkdir()
            with patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": str(inputs), "JAVA_HOME": str(jdk)}), \
                    patch.object(release, "run") as run:
                archive = release.build(package, root / "output")
            commands = [call.args for call in run.call_args_list]
            self.assertIn("unittest", commands[0])
            self.assertEqual(commands[1][:2], ("sh", "-n"))
            self.assertEqual(commands[2][1], directory / "build.py")
            self.assertEqual(commands[2][commands[2].index("--inputs") + 1], inputs.resolve())
            self.assertEqual(commands[2][commands[2].index("--jdk") + 1], jdk.resolve())
            self.assertEqual(commands[3][2:], (directory / "verify_package.py", archive))
            self.assertEqual(archive.name, "carlife-fullscreen-0.1.1.tar.gz")
            self.assertIn(package.id, release.HOSTED_FIRMWARE_PLUGINS)
            self.assertNotIn(package.id, release.SELF_HOSTED_PLUGINS)
            with patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "git_has", return_value=False):
                self.assertTrue(release.needs_hosted_firmware())
            archive = root / archive.name
            with tarfile.open(archive, "w:gz") as tar:
                raw = json.dumps(manifest).encode()
                member = tarfile.TarInfo("manifest.json")
                member.size = len(raw)
                tar.addfile(member, io.BytesIO(raw))
            with patch.object(release, "releases", return_value={}), \
                    patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "git_has", return_value=False), \
                    patch.object(release, "build", return_value=archive) as build, \
                    contextlib.redirect_stdout(io.StringIO()):
                release.prepare("test/fixture", root / "artifacts", "hosted")
            build.assert_called_once_with(package, unittest.mock.ANY)
            prepared = root / "artifacts" / archive.name
            self.assertEqual(prepared.read_bytes(), archive.read_bytes())
            self.assertEqual(prepared.with_name(prepared.name + ".sha256").read_bytes(),
                             release.checksum(hashlib.sha256(archive.read_bytes()).hexdigest(), archive.name))


class SteeringKeyReleaseTest(unittest.TestCase):
    def test_bumped_version_builds_without_firmware_and_publishes_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/steering-key-enhance"
            directory.mkdir(parents=True)
            row = ["steering-key-enhance", "方向盘按键增强", "操作增强", "1.0.0", "box", "方向盘按键", "支持2995"]
            manifest = {"id": row[0], "version": "1.0.1", "supported_system_versions": ["2995"]}
            descriptor = {"id": row[0], "version": "1.0.0", "type": "bettermeb", "supportedSystemVersions": ["2995"]}
            (directory / "manifest.json").write_text(json.dumps(manifest))
            (directory / "plugin.json").write_text(json.dumps(descriptor))
            (root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(row) + "\n")
            with patch.object(release, "ROOT", root):
                _, packages = release.catalog()
            package, = packages
            descriptor = package.descriptor
            row = package.row
            with patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": "", "JAVA_HOME": ""}), \
                    patch.object(release, "run") as run:
                built = release.build(package, root / "output")
            commands = [call.args for call in run.call_args_list]
            self.assertEqual(commands[0][1:5], ("-B", "-m", "unittest", "discover"))
            scripts = ("run.sh", "cleanup.sh", "manager/manager.sh",
                       "daemon/ptt-phone-daemon.sh", "daemon/ok-media-daemon.sh")
            self.assertEqual(commands[1:6], [("sh", "-n", directory / name) for name in scripts])
            self.assertEqual(commands[6][1], directory / "build.py")
            self.assertEqual(commands[7][1:], ("-B", directory / "verify_package.py", built))
            self.assertEqual(built.name, "steering-key-enhance-1.0.1.tar.gz")
            self.assertNotIn(package.id, release.HOSTED_FIRMWARE_PLUGINS | release.SELF_HOSTED_PLUGINS)
            with patch.object(release, "catalog", return_value=([row], packages)):
                self.assertFalse(release.needs_hosted_firmware())
            archive = root / package.filename
            with tarfile.open(archive, "w:gz") as tar:
                raw = json.dumps(manifest).encode()
                member = tarfile.TarInfo("manifest.json")
                member.size = len(raw)
                tar.addfile(member, io.BytesIO(raw))
            output = root / "artifacts"
            with patch.object(release, "catalog", return_value=([row], packages)), \
                    patch.object(release, "releases", return_value={}), \
                    patch.object(release, "git_has", return_value=False), \
                    patch.object(release, "build", return_value=archive) as build, \
                    contextlib.redirect_stdout(io.StringIO()):
                release.prepare("test/fixture", output, "hosted")
            build.assert_called_once()
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with patch.object(release, "ROOT", root), \
                    patch.object(release, "catalog", return_value=([row], packages)), \
                    patch.object(release, "releases", return_value={}), \
                    patch.object(release, "git_has", return_value=False), \
                    patch.object(release, "git_text", side_effect=["a" * 40, "a" * 40, "a" * 40, "c" * 40]), \
                    patch.object(release, "git", return_value=archive.read_bytes()), \
                    patch.object(release, "store_packages", return_value="c" * 40) as store, \
                    patch.object(release, "publish_release", return_value=456) as publish, \
                    patch.object(release, "run"), contextlib.redirect_stdout(io.StringIO()):
                release.publish("test/fixture", output, "main")
            store.assert_called_once()
            publish.assert_called_once()
            self.assertEqual(descriptor["version"], "1.0.1")
            self.assertEqual(row[3], "1.0.1")
            self.assertEqual(descriptor["supportedSystemVersions"], ["2995"])
            self.assertEqual(descriptor["releaseAssetId"], 456)
            self.assertEqual(descriptor["sha256"], digest)
            self.assertEqual(descriptor["downloadUrl"],
                             "https://api.github.com/repos/test/fixture/contents/packages/" + archive.name + "?ref=" + "c" * 40)


class TencentMyCarReleaseTest(unittest.TestCase):
    def test_version_bump_builds_and_verifies_without_firmware(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "plugins/favw-tencent-mycar-fix"
            shutil.copytree(release.ROOT / "plugins/favw-tencent-mycar-fix", directory)
            manifest_path = directory / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["version"] = "0.1.1"
            manifest_path.write_text(json.dumps(manifest))
            row = [manifest["id"], "腾讯我的车定位弹窗修复", "导航联动", "0.1.0", "box", "微信地点弹窗", "支持3001.01"]
            descriptor = {"id": manifest["id"], "version": "0.1.0", "type": "bettermeb"}
            package = release.Package(row, directory / "plugin.json", descriptor, manifest)
            output = root / "artifacts"
            with patch.object(release, "ROOT", root), \
                    patch.object(release, "catalog", return_value=([row], [package])), \
                    patch.object(release, "releases", return_value={}), \
                    patch.object(release, "git_has", return_value=False), \
                    patch.dict(os.environ, {"AGL_FIRMWARE_ROOT": "", "JAVA_HOME": ""}), \
                    contextlib.redirect_stdout(io.StringIO()):
                release.prepare("test/fixture", output, "hosted")
                self.assertFalse(release.needs_hosted_firmware())
            archive = output / "favw-tencent-mycar-fix-0.1.1.tar.gz"
            digest = package.validate_archive(archive.read_bytes())
            self.assertEqual(archive.with_name(archive.name + ".sha256").read_bytes(),
                             release.checksum(digest, archive.name))
            self.assertNotIn(package.id, release.HOSTED_FIRMWARE_PLUGINS | release.SELF_HOSTED_PLUGINS)


class ReferencedReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / "plugins/auto-day-night"
        self.directory.mkdir(parents=True)
        self.descriptor = {
            "id": "auto-day-night", "version": "0.2.3", "type": "bettermeb",
            "supportedSystemVersions": ["2995", "3001"],
            "downloadUrl": "https://api.github.com/repos/test/upstream/contents/packages/auto-day-night-0.2.3.tar.gz?ref=" + "a" * 40,
            "sha256": "b" * 64, "releaseAssetId": 123,
        }
        (self.directory / "plugin.json").write_text(json.dumps(self.descriptor))
        (self.directory / "catalog-entry.json").write_text('{"external": true}')
        row = ["auto-day-night", "日夜自动模式", "界面增强", "0.2.3", "theme", "原厂信号", "历史版本"]
        (self.root / "catalog.tsv").write_text("hmi-plugin-catalog-v1\n" + "\t".join(row) + "\n")
        self.manifest = {"id": "auto-day-night", "version": "0.2.3", "supported_system_versions": ["2995", "3001"]}
        self.package = release.Package(row, self.directory / "plugin.json", self.descriptor, self.manifest)

    def test_explicit_reference_keeps_catalog_without_building_external_source(self):
        with patch.object(release, "ROOT", self.root):
            rows, packages = release.catalog()
        self.assertEqual(len(rows), 1)
        self.assertEqual(packages, [])

    def test_reference_cannot_hide_local_source_or_floating_download(self):
        (self.directory / "manifest.json").write_text(json.dumps(self.manifest))
        with patch.object(release, "ROOT", self.root), self.assertRaisesRegex(ValueError, "must not contain a local manifest"):
            release.catalog()
        (self.directory / "manifest.json").unlink()
        self.descriptor["downloadUrl"] = self.descriptor["downloadUrl"].split("?ref=")[0] + "?ref=main"
        (self.directory / "plugin.json").write_text(json.dumps(self.descriptor))
        with patch.object(release, "ROOT", self.root), self.assertRaisesRegex(ValueError, "invalid pinned"):
            release.catalog()

    def test_imported_version_builds_and_publishes_in_fork_without_changing_version(self):
        self.manifest.update(min_bettermeb_version="3.2.6", update_activation="hmi_restart",
                             update_restart_reason="Reload the Java agent")
        archive = self.root / self.package.filename
        with tarfile.open(archive, "w:gz") as tar:
            data = json.dumps(self.manifest).encode()
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        with patch.object(release, "releases", return_value={}), \
                patch.object(release, "catalog", return_value=([], [self.package])), \
                patch.object(release, "git_has", return_value=False), \
                patch.object(release, "build", return_value=archive) as build, contextlib.redirect_stdout(io.StringIO()):
            release.prepare("test/fork", self.root / "artifacts", "hosted")
        build.assert_called_once()
        self.assertEqual((self.root / "artifacts" / archive.name).read_bytes(), archive.read_bytes())
        with patch.object(release, "ROOT", self.root), \
                patch.object(release, "git_text", side_effect=["a" * 40, "a" * 40 + "\trefs/heads/main", "a" * 40, "c" * 40]), \
                patch.object(release, "git_has", return_value=False), \
                patch.object(release, "git", return_value=archive.read_bytes()), \
                patch.object(release, "catalog", return_value=([], [self.package])), \
                patch.object(release, "releases", return_value={}), \
                patch.object(release, "store_packages", return_value="c" * 40) as store, \
                patch.object(release, "publish_release", return_value=456) as publish, \
                patch.object(release, "run"), contextlib.redirect_stdout(io.StringIO()):
            release.publish("test/fork", self.root / "artifacts", "main")
        store.assert_called_once()
        publish.assert_called_once()
        self.assertEqual(self.descriptor["version"], "0.2.3")
        self.assertEqual(self.descriptor["sha256"], digest)
        self.assertEqual(self.descriptor["releaseAssetId"], 456)
        self.assertEqual(self.descriptor["min_bettermeb_version"], "3.2.6")
        self.assertEqual(self.descriptor["update_activation"], "hmi_restart")
        self.assertEqual(self.descriptor["update_restart_reason"], "Reload the Java agent")
        self.assertEqual(self.descriptor["downloadUrl"],
                         "https://api.github.com/repos/test/fork/contents/packages/auto-day-night-0.2.3.tar.gz?ref=" + "c" * 40)

    def test_bumped_local_version_enters_existing_build_and_release_pipeline(self):
        self.manifest["version"] = "0.2.4"
        self.assertFalse(release.uses_upstream_release(self.package, "test/fork"))
        archive = self.root / self.package.filename
        with tarfile.open(archive, "w:gz") as tar:
            data = json.dumps(self.manifest).encode()
            entry = tarfile.TarInfo("manifest.json")
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
        with patch.object(release, "releases", return_value={}), \
                patch.object(release, "catalog", return_value=([], [self.package])), \
                patch.object(release, "git_has", return_value=False), \
                patch.object(release, "build", return_value=archive) as build, contextlib.redirect_stdout(io.StringIO()):
            release.prepare("test/fork", self.root / "artifacts", "hosted")
        build.assert_called_once()
        self.assertEqual((self.root / "artifacts" / archive.name).read_bytes(), archive.read_bytes())


if __name__ == "__main__":
    unittest.main()
