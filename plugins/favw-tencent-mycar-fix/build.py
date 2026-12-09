#!/usr/bin/env python3
"""Build the favw-tencent-mycar-fix runtime package (deterministic tar.gz)."""

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parent
FILES = {
    "manifest.json": 0o644,
    "run.sh": 0o755,
    "cleanup.sh": 0o755,
    "manager/common.sh": 0o755,
    "manager/install.sh": 0o755,
    "manager/restore.sh": 0o755,
    "manager/manager.sh": 0o755,
    "bin/upx": 0o755,
    "bin/UPX-LICENSE": 0o644,
    "bin/UPX-COPYING": 0o644,
    "README.md": 0o644,
    "LICENSE": 0o644,
}
UPX_SHA256 = "d07ae3136e54eb25c5681e78a3bc206d7858570338dec8e741149f983663b7de"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(output):
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    upx = (ROOT / "bin/upx").read_bytes()
    if digest(upx) != UPX_SHA256:
        raise ValueError("bin/upx: unexpected UPX binary digest")
    output.mkdir(parents=True, exist_ok=True)
    runtime = output / "runtime"
    if runtime.exists():
        shutil.rmtree(runtime)
    for name, mode in FILES.items():
        data = (ROOT / name).read_bytes()
        if name != "bin/upx" and b"\r" in data:
            raise ValueError(f"{name}: carriage returns are not allowed")
        if name.endswith(".sh") and not data.startswith(b"#!/bin/sh\n"):
            raise ValueError(f"{name}: shell entrypoints must use #!/bin/sh")
        target = runtime / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(mode)
    archive = output / f"{manifest['id']}-{manifest['version']}.tar.gz"
    with archive.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for path in sorted(runtime.rglob("*")):
                if path.is_file():
                    data = path.read_bytes()
                    info = tarfile.TarInfo(path.relative_to(runtime).as_posix())
                    info.size = len(data)
                    info.mode = FILES[path.relative_to(runtime).as_posix()]
                    tar.addfile(info, io.BytesIO(data))
    archive.with_name(archive.name + ".sha256").write_text(f"{digest(archive.read_bytes())}  {archive.name}\n", encoding="ascii")
    print(f"Built {archive}")
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        build(args.output.resolve())
    except (ValueError, OSError) as error:
        parser.exit(1, f"favw-tencent-mycar-fix build failed: {error}\n")


if __name__ == "__main__":
    main()
