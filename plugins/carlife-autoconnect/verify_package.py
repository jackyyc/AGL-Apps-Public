"""Check the CarLife package against its source files and checksum."""

import argparse
import hashlib
from pathlib import Path
import tarfile

from build import FILES, PLUGIN


def verify(path):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    checksum = path.with_suffix(".gz.sha256").read_text(encoding="ascii")
    if checksum != f"{digest}  {path.name}\n":
        raise ValueError("Package checksum mismatch")
    with tarfile.open(path, mode="r:gz") as archive:
        members = archive.getmembers()
        if len(members) != len(FILES) or {item.name for item in members} != FILES.keys():
            raise ValueError("Unexpected package files")
        for item in members:
            if not item.isfile() or item.mode != FILES[item.name]:
                raise ValueError(f"Unexpected file type or mode: {item.name}")
            source = (PLUGIN / item.name).read_bytes()
            if b"\r" in source or archive.extractfile(item).read() != source:
                raise ValueError(f"Package file or LF line endings differ: {item.name}")
    print(f"Package OK: {path.name} ({digest})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    try:
        verify(args.package)
    except (OSError, ValueError, tarfile.TarError) as error:
        parser.exit(1, f"CarLife package verification failed: {error}\n")
