#!/usr/bin/env python3
"""Cross-build the BetterMEB package from the in-tree vehicle tools."""

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile


PLUGIN = Path(__file__).resolve().parent
SOURCE = PLUGIN / "source"


def build(go, output):
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    name = f"{manifest['id']}-{manifest['version']}.tar.gz"
    env = dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64", GOARM64="v8.0")
    sources = {
        "ok-trip-reset": [f"mfl/{part}.go" for part in ("main", "daemon", "daemon_linux")],
        "reset-since-start-agl": ["reset/reset-since-start.go"],
    }
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        files = {}
        for binary, inputs in sources.items():
            executable = Path(tmp) / binary
            subprocess.run(
                [go, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w", "-o", executable,
                 *(SOURCE / source for source in inputs)],
                env=env, check=True,
            )
            files[f"bin/{binary}"] = (executable.read_bytes(), 0o755)
        for name_in_package in ("manifest.json", "run.sh", "cleanup.sh", "README.md", "LICENSE"):
            data = (PLUGIN / name_in_package).read_bytes().replace(b"\r\n", b"\n")
            files[name_in_package] = (data, 0o755 if name_in_package.endswith(".sh") else 0o644)
        staged = Path(tmp) / name
        with staged.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                for path, (data, mode) in sorted(files.items()):
                    info = tarfile.TarInfo(path)
                    info.mode = mode
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
        destination = output / name
        staged.replace(destination)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    destination.with_name(name + ".sha256").write_bytes(f"{digest}  {name}\n".encode("ascii"))
    print(f"{digest}  {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default="go", help="Go 1.23 executable")
    parser.add_argument("--output", required=True, type=Path, help="package output directory")
    args = parser.parse_args()
    build(args.go, args.output)
