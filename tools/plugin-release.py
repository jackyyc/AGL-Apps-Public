#!/usr/bin/env python3
"""Build and publish versioned BetterMEB packages from the AGL-Apps catalog."""

import argparse
from dataclasses import dataclass
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
ASSETS_BRANCH = "package-assets"
ASSETS_REF = f"refs/remotes/origin/{ASSETS_BRANCH}"
HOSTED_FIRMWARE_PLUGINS = {"auto-day-night", "drive-mode-memory", "ble-tpms", "nsport-studio", "carlife-fullscreen", "bench-console"}
SELF_HOSTED_PLUGINS = {"carplay-fullscreen"}
COMMIT = re.compile(r"[a-f0-9]{40}")


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def git(*args, **kwargs):
    return subprocess.check_output(["git", *args], **kwargs)


def git_text(*args, **kwargs):
    return git(*args, **kwargs).decode().strip()


def git_has(object_name):
    return subprocess.run(
        ["git", "cat-file", "-e", object_name], stderr=subprocess.DEVNULL,
    ).returncode == 0


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def version_parts(value):
    if len(value) > 12 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}", value):
        raise ValueError(f"expected a numeric BetterMEB version, got {value!r}")
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (4 - len(parts))


@dataclass
class Package:
    row: list[str]
    path: Path
    descriptor: dict
    manifest: dict

    @property
    def id(self):
        return self.row[0]

    @property
    def version(self):
        return self.manifest["version"]

    @property
    def tag(self):
        return f"{self.id}-v{self.version}"

    @property
    def filename(self):
        return f"{self.id}-{self.version}.tar.gz"

    @property
    def pending(self):
        return self.version != self.descriptor["version"]

    @property
    def prerelease(self):
        metadata = self.path.parent / "catalog-entry.json"
        return metadata.exists() and read_json(metadata).get("prerelease") is True

    @property
    def store_path(self):
        return f"packages/{self.filename}"

    @property
    def stored_object(self):
        return f"{ASSETS_REF}:{self.store_path}"

    @property
    def source_path(self):
        return f"sources/{self.tag}"

    def validate_archive(self, data, *, allow_rebuild=False):
        if not 0 < len(data) <= 32 << 20:
            raise ValueError(f"{self.filename}: archive exceeds BetterMEB's download limit")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            files = {}
            total = 0
            for count, member in enumerate(archive, 1):
                path = PurePosixPath(member.name)
                total += member.size
                if count > 512 or total > 64 << 20:
                    raise ValueError(f"{self.filename}: archive exceeds BetterMEB's extraction limits")
                if (path.is_absolute() or ".." in path.parts or "\\" in member.name
                        or not (member.isfile() or member.isdir()) or path in files):
                    raise ValueError(f"{self.filename}: invalid archive entry {member.name!r}")
                if member.isfile():
                    files[path] = member
            manifest_path = PurePosixPath("manifest.json")
            roots = {path.parts[0] for path in files if path.parts}
            if manifest_path not in files and len(roots) == 1:
                manifest_path = PurePosixPath(next(iter(roots)), "manifest.json")
            member = files.get(manifest_path)
            if member is None or member.size > 1 << 20:
                raise ValueError(f"{self.filename}: missing or invalid package manifest.json")
            manifest = json.load(archive.extractfile(member))
        if self.identity(manifest) != self.identity(self.manifest):
            raise ValueError(f"{self.filename}: package manifest differs from the source manifest")
        digest = hashlib.sha256(data).hexdigest()
        if not self.pending and not allow_rebuild and digest != self.descriptor["sha256"]:
            raise ValueError(f"{self.filename}: SHA-256 differs from the published catalog")
        return digest

    @staticmethod
    def identity(manifest):
        return manifest["id"], manifest["version"], set(manifest["supported_system_versions"])


def catalog():
    rows = (ROOT / "catalog.tsv").read_text(encoding="utf-8").splitlines()
    if not rows or rows[0] != "hmi-plugin-catalog-v1":
        raise ValueError("invalid catalog header")
    fields = [line.split("\t") for line in rows[1:]]
    packages = []
    seen = set()
    for row in fields:
        plugin_id = row[0]
        if len(row) != 7 or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", plugin_id) or plugin_id in seen:
            raise ValueError(f"invalid catalog row: {row!r}")
        seen.add(plugin_id)
        directory = ROOT / "plugins" / plugin_id
        path = directory / "plugin.json"
        descriptor = read_json(path)
        if (descriptor["id"], descriptor["version"]) != (plugin_id, row[3]):
            raise ValueError(f"{path}: identity differs from catalog.tsv")
        if descriptor.get("type") != "bettermeb":
            continue
        metadata = directory / "catalog-entry.json"
        if metadata.exists() and read_json(metadata).get("external") is True:
            if (directory / "manifest.json").exists() or (directory / "deploy").exists():
                raise ValueError(f"{directory}: external catalog entries must not contain a local manifest")
            origin_repo(descriptor)
            if not re.fullmatch(r"[a-f0-9]{64}", descriptor.get("sha256", "")):
                raise ValueError(f"{path}: external package requires a SHA-256 digest")
            if type(descriptor.get("releaseAssetId")) is not int or descriptor["releaseAssetId"] <= 0:
                raise ValueError(f"{path}: external package requires a release asset ID")
            continue
        manifest_path = directory / "manifest.json"
        if plugin_id == "smartlight-agl":
            manifest_path = directory / "deploy/plugins/smartlight-agl/manifest.json"
        manifest = read_json(manifest_path)
        if manifest["id"] != plugin_id or (
            manifest["version"] != row[3] and version_parts(manifest["version"]) <= version_parts(row[3])
        ):
            raise ValueError(f"{manifest_path}: ID must match and a new version must increase")
        version_parts(manifest["version"])
        if manifest["version"] == row[3] and set(manifest["supported_system_versions"]) != set(
            descriptor["supportedSystemVersions"]
        ):
            raise ValueError(f"{manifest_path}: firmware support changed without a version bump")
        packages.append(Package(row, path, descriptor, manifest))
    for pattern in ("*/manifest.json", "*/plugin.json"):
        for path in sorted((ROOT / "plugins").glob(pattern)):
            if path.parent.name not in seen:
                raise ValueError(f"{path}: plugin is missing from catalog.tsv; add its catalog row and plugin.json together")
    return fields, packages


def github_json(*args):
    return json.loads(subprocess.check_output(["gh", "api", *args]))


def releases(repo):
    pages = github_json("--paginate", "--slurp", f"repos/{repo}/releases?per_page=100")
    return {release["tag_name"]: release for page in pages for release in page}


def origin_repo(descriptor):
    match = re.fullmatch(
        r"https://api\.github\.com/repos/([^/]+/[^/]+)/contents/packages/"
        + re.escape(f"{descriptor['id']}-{descriptor['version']}.tar.gz")
        + r"\?ref=[a-f0-9]{40}",
        descriptor.get("downloadUrl", ""),
    )
    if not match:
        raise ValueError(f"{descriptor['id']}: invalid pinned GitHub Contents URL")
    return match.group(1)


def uses_upstream_release(package, repo):
    return not package.pending and origin_repo(package.descriptor).lower() != repo.lower()


def pinned_commit(package, repo):
    url = re.fullmatch(
        rf"https://api\.github\.com/repos/{re.escape(repo)}/contents/"
        rf"{re.escape(package.store_path)}\?ref=([a-f0-9]{{40}})",
        package.descriptor["downloadUrl"], flags=re.IGNORECASE,
    )
    if not url:
        raise ValueError(f"{package.id}: invalid pinned GitHub Contents URL")
    return url.group(1).lower()


def checksum(digest, filename):
    return f"{digest}  {filename}\n".encode("ascii")


def build(package, output):
    directory = package.path.parent
    firmware = package.id in (HOSTED_FIRMWARE_PLUGINS | SELF_HOSTED_PLUGINS)
    if firmware:
        inputs = Path(os.environ["AGL_FIRMWARE_ROOT"]).resolve(strict=True)
        java = Path(os.environ["JAVA_HOME"]).resolve(strict=True)
        hmi_2995 = inputs / "2995/MIBHMI-STD-HCN1.1.134-bin.jar"
        hmi_3001 = inputs / "3001/MIBHMI-STD-HCN1.1.153-bin.jar"
    if package.id == "sshd":
        archive = output / package.filename
        with archive.open("wb") as raw, gzip.GzipFile(
            filename="", fileobj=raw, mode="wb", mtime=0,
        ) as compressed, tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name in ("manifest.json", "run.sh", "cleanup.sh"):
                data = (directory / name).read_bytes()
                member = tarfile.TarInfo(name)
                member.size = len(data)
                member.mode = 0o755 if name.endswith(".sh") else 0o644
                tar.addfile(member, io.BytesIO(data))
        return archive
    if package.id == "smartlight-agl":
        archive = output / package.filename
        run("go", "run", "./cmd/build-release", "--bettermeb", "--output", str(archive), cwd=directory)
        run(sys.executable, "-B", ROOT / "tools/verify-smartlight.py", archive)
        return archive

    args = {
        "http-gateway-patch": [],
        "steering-key-enhance": [],
        "ok-trip-reset": [],
        "carlife-autoconnect": [],
        "favw-tencent-mycar-fix": [],
    }
    if firmware:
        args.update({
            "bench-console": ["--inputs", inputs, "--jdk", java],
            "auto-day-night": ["--inputs", inputs, "--jdk", java],
            "drive-mode-memory": ["--hmi-jar", hmi_2995],
            "ble-tpms": ["--hmi-jar", hmi_2995, "--osgi-jar", inputs / "2995/osgi.jar", "--jdk", java],
            "nsport-studio": ["--inputs", inputs, "--jdk", java],
            "carlife-fullscreen": ["--inputs", inputs, "--jdk", java],
            "carplay-fullscreen": [
                "--hmi-api", hmi_2995, "--hmi-api-3001", hmi_3001, "--java-home", java,
                "--java8-home", os.environ.get("JAVA8_HOME", ""), "--native-input", inputs / "2995/carplay",
            ],
        })
        if package.id == "carplay-fullscreen" and not os.environ.get("JAVA8_HOME"):
            raise ValueError("set JAVA8_HOME on the firmware runner to build carplay-fullscreen")
    if package.id not in args:
        raise ValueError(f"{package.id}: no release build command configured")
    if package.id == "bench-console":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        run("sh", "-n", directory / "run.sh", directory / "cleanup.sh", directory / "hmi/load.sh")
    if package.id == "ble-tpms":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        run("sh", "-n", directory / "run.sh", directory / "cleanup.sh")
    if package.id == "nsport-studio":
        run(sys.executable, "-B", directory / "check.py", "--jdk", java)
    if package.id == "steering-key-enhance":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        for name in ("run.sh", "cleanup.sh", "manager/manager.sh", "daemon/ptt-phone-daemon.sh", "daemon/ok-media-daemon.sh"):
            run("sh", "-n", directory / name)
    if package.id == "carlife-fullscreen":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        run("sh", "-n", directory / "run.sh", directory / "cleanup.sh", directory / "lifecycle.sh")
    if package.id == "carlife-autoconnect":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        for name in ("run.sh", "cleanup.sh", "bin/manager", "bin/watcher", "bin/process"):
            run("sh", "-n", directory / name)
    if package.id == "ok-trip-reset":
        run("go", "test", "./...", cwd=directory)
        for name in ("run.sh", "cleanup.sh"):
            run("sh", "-n", directory / name)
    if package.id == "favw-tencent-mycar-fix":
        run(sys.executable, "-B", "-m", "unittest", "discover", "-s", directory / "tests", "-v")
        for name in ("run.sh", "cleanup.sh", "manager/common.sh", "manager/install.sh",
                     "manager/restore.sh", "manager/manager.sh"):
            run("sh", "-n", directory / name)
    work = output / "build"
    run(sys.executable, directory / "build.py", *args[package.id], "--output", work)
    if package.id == "auto-day-night":
        run(sys.executable, "-B", ROOT / "tools/verify-release-protection.py", work / package.filename)
    if package.id == "nsport-studio":
        archive = work / f"{package.id}-{package.version}-bettermeb.tar.gz"
        run(sys.executable, "-B", directory / "verify_package.py", archive)
        return archive
    if package.id == "ble-tpms":
        run(sys.executable, directory / "tools/verify_package.py", work / package.filename,
            "--report", work / "package-verification.json")
    if package.id in {"carlife-fullscreen", "steering-key-enhance", "ok-trip-reset", "carlife-autoconnect", "bench-console", "favw-tencent-mycar-fix"}:
        run(sys.executable, "-B", directory / "verify_package.py", work / package.filename)
    return work / package.filename


def needs_hosted_firmware():
    _, packages = catalog()
    return any(
        package.id in HOSTED_FIRMWARE_PLUGINS and package.pending and not git_has(package.stored_object)
        for package in packages
    )


def prepare(repo, output, runner):
    existing = releases(repo)
    output.mkdir(parents=True, exist_ok=True)
    firmware_needed = []
    _, packages = catalog()
    for package in packages:
        importing = uses_upstream_release(package, repo)
        release = existing.get(package.tag)
        if not package.pending and not importing:
            if runner != "hosted":
                continue
            if release and not release["draft"]:
                verify_release_assets(release, package.filename, package.descriptor["sha256"])
                continue
            data = git("show", f"{pinned_commit(package, repo)}:{package.store_path}")
        elif git_has(package.stored_object):
            if runner != "hosted":
                continue
            data = git("show", package.stored_object)
        else:
            self_hosted = package.id in SELF_HOSTED_PLUGINS
            if runner == "hosted" and self_hosted:
                firmware_needed.append(package.id)
                continue
            if self_hosted != (runner == "firmware"):
                continue
            if release and not release["draft"]:
                raise ValueError(f"{package.tag}: existing release has no matching stored package")
            with tempfile.TemporaryDirectory() as temporary:
                data = build(package, Path(temporary)).read_bytes()
        digest = package.validate_archive(data, allow_rebuild=importing)
        (output / package.filename).write_bytes(data)
        (output / (package.filename + ".sha256")).write_bytes(checksum(digest, package.filename))
        print(f"Prepared {package.filename} ({digest})", flush=True)
    if output_file := os.getenv("GITHUB_OUTPUT"):
        with open(output_file, "a", encoding="utf-8") as handle:
            print("firmware=" + ", ".join(firmware_needed), file=handle)
    if firmware_needed:
        print("Firmware builds pending: " + ", ".join(firmware_needed))


def store_packages(packages, source):
    current = git_text("rev-parse", ASSETS_REF) if git_has(ASSETS_REF) else None
    with tempfile.TemporaryDirectory() as temporary:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temporary) / "index"))
        git("read-tree", current or "--empty", env=env)
        for package, data in packages:
            for name, content in (
                (package.store_path, data),
                (package.source_path, (source + "\n").encode("ascii")),
            ):
                oid = git_text("hash-object", "-w", "--stdin", input=content)
                git("update-index", "--add", "--cacheinfo", f"100644,{oid},{name}", env=env)
        tree = git_text("write-tree", env=env)
    parents = ["-p", current] if current else []
    revision = git_text("commit-tree", tree, *parents, "-m", "Store BetterMEB release packages")
    run("git", "push", "origin", f"{revision}:refs/heads/{ASSETS_BRANCH}")
    return revision


def publish_release(repo, package, release, archive, digest, source):
    endpoint = f"repos/{repo}/releases"
    if release is None:
        release = github_json(
            "--method", "POST", endpoint, "-f", f"tag_name={package.tag}",
            "-f", f"target_commitish={source}", "-f", f"name={package.tag}", "-F", "draft=true",
            "-F", f"prerelease={str(package.prerelease).lower()}",
            "-f", f"body={package.row[6]}\n\nBetterMEB package for Linux ARM64.\n\nSHA-256: `{digest}`",
        )
    if release["draft"] and release["target_commitish"] != source:
        raise ValueError(f"{package.tag}: release draft targets a different commit")
    if git_has(f"refs/tags/{package.tag}") and git_text("rev-parse", f"refs/tags/{package.tag}^{{commit}}") != source:
        raise ValueError(f"{package.tag}: tag targets a different commit")

    release_id = release["id"]
    if release["draft"]:
        assets = {item["name"]: item for item in release["assets"]}
        for path in (archive, archive.with_name(archive.name + ".sha256")):
            asset = assets.get(path.name)
            if asset and asset.get("state") == "starter":
                run("gh", "api", "--method", "DELETE", f"{endpoint}/assets/{asset['id']}")
                release["assets"].remove(asset)
                asset = None
            if asset is None:
                # A newly created draft may take time to appear in the release listing.
                asset = github_json(
                    "--method", "POST", f"https://uploads.github.com/{endpoint}/{release_id}/assets?name={path.name}",
                    "--header", "Content-Type: application/octet-stream", "--input", str(path),
                )
                release["assets"].append(asset)
    asset_id = verify_release_assets(release, archive.name, digest)
    if release["draft"]:
        run("gh", "api", "--method", "PATCH", f"{endpoint}/{release_id}",
            "-F", "draft=false", "-f", "make_latest=false", "--silent")
    print(f"Published {package.tag}", flush=True)
    return asset_id


def verify_release_assets(release, filename, digest):
    assets = {item["name"]: item for item in release["assets"] if item["state"] == "uploaded"}
    sidecar_digest = hashlib.sha256(checksum(digest, filename)).hexdigest()
    for name, expected in ((filename, digest), (filename + ".sha256", sidecar_digest)):
        if assets.get(name, {}).get("digest") != f"sha256:{expected}":
            raise ValueError(f"{release['tag_name']}: missing or mismatched release asset {name}")
    asset_id = assets[filename]["id"]
    if type(asset_id) is not int or asset_id <= 0:
        raise ValueError(f"{release['tag_name']}: invalid release asset ID for {filename}")
    return asset_id


def write_descriptor(package, asset_id):
    package.descriptor["releaseAssetId"] = asset_id
    package.path.write_text(json.dumps(package.descriptor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def publish(repo, artifacts, branch):
    source = git_text("rev-parse", "HEAD")
    main_ref = f"refs/heads/{branch}"
    remote = git_text("ls-remote", "--exit-code", "origin", main_ref).split()[0]
    if remote != source:
        print(f"{branch} has advanced. The next push run will publish from the new head.")
        return

    rows, packages = catalog()
    existing = releases(repo)
    prepared = []
    new_packages = []
    updated = []
    for package in packages:
        importing = uses_upstream_release(package, repo)
        unpublished = package.pending or importing
        archives = list(artifacts.rglob(package.filename))
        if not archives:
            release = existing.get(package.tag)
            if package.pending and package.id in SELF_HOSTED_PLUGINS:
                continue
            if unpublished or not release or release["draft"]:
                raise ValueError(f"{package.filename}: missing build artifact")
            asset_id = verify_release_assets(release, package.filename, package.descriptor["sha256"])
            if package.descriptor.get("releaseAssetId") != asset_id:
                write_descriptor(package, asset_id)
                updated.append(package.path)
            continue
        if len(archives) != 1:
            raise ValueError(f"{package.filename}: duplicate build artifacts")
        archive = archives[0]
        data = archive.read_bytes()
        digest = package.validate_archive(data, allow_rebuild=importing)
        if archive.with_name(archive.name + ".sha256").read_bytes() != checksum(digest, archive.name):
            raise ValueError(f"{package.filename}: artifact checksum mismatch")
        if unpublished and not git_has(package.stored_object):
            new_packages.append((package, data))
        prepared.append((package, archive, digest))

    store_revision = store_packages(new_packages, source) if new_packages else ASSETS_REF
    for package, archive, digest in prepared:
        unpublished = package.pending or uses_upstream_release(package, repo)
        if unpublished:
            target = git_text("show", f"{store_revision}:{package.source_path}")
            if not COMMIT.fullmatch(target) or git("show", f"{store_revision}:{package.store_path}") != archive.read_bytes():
                raise ValueError(f"{package.tag}: stored package or build provenance differs")
        else:
            target = pinned_commit(package, repo)
        asset_id = publish_release(repo, package, existing.get(package.tag), archive, digest, target)
        if unpublished:
            revision = git_text("rev-parse", store_revision)
            package.descriptor.update(
                version=package.version,
                supportedSystemVersions=package.manifest["supported_system_versions"],
                downloadUrl=f"https://api.github.com/repos/{repo}/contents/{package.store_path}?ref={revision}",
                sha256=digest,
            )
            for key in ("min_bettermeb_version", "update_activation", "update_restart_reason"):
                if key in package.manifest:
                    package.descriptor[key] = package.manifest[key]
                else:
                    package.descriptor.pop(key, None)
            if "sizeBytes" in package.descriptor:
                package.descriptor["sizeBytes"] = archive.stat().st_size
            package.row[3] = package.version
        write_descriptor(package, asset_id)
        updated.append(package.path)

    if updated:
        catalog_path = ROOT / "catalog.tsv"
        catalog_path.write_text(
            "hmi-plugin-catalog-v1\n" + "".join("\t".join(row) + "\n" for row in rows),
            encoding="utf-8",
        )
        run("git", "add", catalog_path, *updated)
        run("git", "commit", "-m", "chore(release): update BetterMEB catalog")
        run("git", "push", "origin", f"HEAD:{main_ref}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.getenv("GITHUB_REPOSITORY", "vw-id-headunit-lab/AGL-Apps-Public"))
    subparsers = parser.add_subparsers(dest="command", required=True)
    prepare_parser = subparsers.add_parser("prepare")
    prepare_parser.add_argument("output", type=Path)
    prepare_parser.add_argument("--runner", choices=["hosted", "firmware"], required=True)
    subparsers.add_parser("needs-hosted-firmware", help="report whether hosted CI needs Java for a firmware build")
    subparsers.add_parser("check-catalog", help="check catalog identities and reject unlisted plugin manifests")
    publish_parser = subparsers.add_parser("publish")
    publish_parser.add_argument("artifacts", type=Path)
    publish_parser.add_argument("--branch", default="main")
    args = parser.parse_args()
    os.chdir(ROOT)
    try:
        if args.command == "prepare":
            prepare(args.repo, args.output.resolve(), args.runner)
        elif args.command == "needs-hosted-firmware":
            print("required=true" if needs_hosted_firmware() else "required=false")
        elif args.command == "check-catalog":
            rows, packages = catalog()
            print(f"Catalog OK: {len(rows)} entries, {len(packages)} BetterMEB packages")
        else:
            publish(args.repo, args.artifacts.resolve(), args.branch)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError, tarfile.TarError) as error:
        parser.exit(1, f"Plugin release failed: {error}\n")
