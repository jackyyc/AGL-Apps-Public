"""构建 BetterMEB 进程插件包（可复现：固定 mtime、显式权限、LF）。

用法：
    python3 plugins/carlife-autoconnect/build.py --output build/carlife-autoconnect

产物：
    carlife-autoconnect-<version>.tar.gz
    carlife-autoconnect-<version>.tar.gz.sha256

本地安装包的运行清单位于归档根目录。只打包运行所需文件及说明。
"""
import argparse
import gzip
import hashlib
import io
import json
import pathlib
import tarfile
import tempfile

PLUGIN = pathlib.Path(__file__).resolve().parent

FILES = {
    "manifest.json": 0o644,
    "config.json": 0o644,
    "README.md": 0o644,
    "LICENSE": 0o644,
    "run.sh": 0o755,
    "cleanup.sh": 0o755,
    "bin/manager": 0o755,
    "bin/watcher": 0o755,
    "bin/process": 0o644,
}

# 固定时间戳，保证同一份源码产出同样的字节
FIXED_MTIME = 1764892800


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True, type=pathlib.Path)
    args = ap.parse_args()

    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    name = manifest["id"]
    version = manifest["version"]
    outdir = args.output.resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    archive = outdir / f"{name}-{version}.tar.gz"

    for key in ("entrypoint", "cleanup_entrypoint"):
        if not FILES.get(manifest[key], 0) & 0o100:
            ap.error(f"{key} 指向未打包或不可执行的文件")

    with tempfile.TemporaryDirectory(dir=outdir) as scratch:
        staged = pathlib.Path(scratch, archive.name)
        with staged.open("wb") as fh:
            with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=FIXED_MTIME) as gz:
                with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                    for arcname, mode in FILES.items():
                        data = (PLUGIN / arcname).read_bytes().replace(b"\r\n", b"\n")
                        info = tarfile.TarInfo(arcname)
                        info.size = len(data)
                        info.mode = mode
                        info.mtime = FIXED_MTIME
                        info.uname = "root"
                        info.gname = "root"
                        tar.addfile(info, io.BytesIO(data))

        digest = hashlib.sha256(staged.read_bytes()).hexdigest()
        checksum = staged.with_suffix(".gz.sha256")
        checksum.write_bytes(f"{digest}  {archive.name}\n".encode("ascii"))
        staged.replace(archive)
        checksum.replace(outdir / checksum.name)


    print(f"包: {archive}")
    print(f"大小: {archive.stat().st_size} 字节")
    print(f"sha256: {digest}")
    print("内容:")
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            print(f"  {m.mode:04o}  {m.size:6d}  {m.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
