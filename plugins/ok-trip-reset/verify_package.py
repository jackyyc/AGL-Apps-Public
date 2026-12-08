#!/usr/bin/env python3
"""Verify the OK Trip Reset BetterMEB package and checksum."""

import hashlib
import json
from pathlib import Path
import struct
import sys
import tarfile


ROOT = Path(__file__).resolve().parent
SCRIPTS = {"run.sh", "cleanup.sh"}
BINARIES = {"bin/ok-trip-reset", "bin/reset-since-start-agl"}
DOCS = {"manifest.json", "README.md", "LICENSE"}


def verify(archive):
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    expected_checksum = f"{digest}  {archive.name}\n".encode("ascii")
    if archive.with_name(archive.name + ".sha256").read_bytes() != expected_checksum:
        raise ValueError("package checksum differs from sidecar")
    with tarfile.open(archive, "r:gz") as tar:
        files = tar.getmembers()
        expected_names = BINARIES | SCRIPTS | DOCS
        if len(files) != len(expected_names) or {item.name for item in files} != expected_names:
            raise ValueError("unexpected package contents")
        for item in files:
            expected_mode = 0o755 if item.name in BINARIES | SCRIPTS else 0o644
            if not item.isfile() or item.mode != expected_mode:
                raise ValueError(f"invalid package member: {item.name}")
            data = tar.extractfile(item).read()
            if item.name in SCRIPTS and (not data.startswith(b"#!/bin/sh\n") or b"\r" in data):
                raise ValueError(f"invalid shell entrypoint: {item.name}")
            if item.name in BINARIES:
                elf = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
                magic, kind, machine, _, _, phoff, _, _, _, phsize, phcount, *_ = elf
                if not magic.startswith(b"\x7fELF\x02\x01") or kind != 2 or machine != 183:
                    raise ValueError(f"not an ELF64 AArch64 executable: {item.name}")
                for idx in range(phcount):
                    (segment_type,) = struct.unpack_from("<I", data, phoff + idx * phsize)
                    if segment_type in (2, 3):  # PT_DYNAMIC or PT_INTERP
                        raise ValueError(f"binary must be static: {item.name}")
        manifest = json.load(tar.extractfile("manifest.json"))
        source = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        if manifest != source or manifest.get("autostart") is not False:
            raise ValueError("package manifest must match source and default to manual startup")
    print(f"Verified {archive.name}: {digest}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
