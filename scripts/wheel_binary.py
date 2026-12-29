"""Takes the extension out of a wheel, and puts it back when it is signed.

python scripts/wheel_binary.py extract WHEEL DIRECTORY   writes DIRECTORY/_native.abi3.so or _native.pyd
python scripts/wheel_binary.py insert WHEEL BINARY       replaces it, and its line in RECORD
python scripts/wheel_binary.py signed WHEEL...           fails unless each binary carries a signature

Everything else in the wheel stays as it is.
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
import sys
import zipfile
from pathlib import Path

NAMES = ("fourd/_native.abi3.so", "fourd/_native.pyd")


def binary_name(archive: zipfile.ZipFile) -> str:
    names = [name for name in archive.namelist() if name.endswith((".so", ".pyd", ".dll", ".dylib"))]
    if len(names) != 1 or names[0] not in NAMES:
        sys.exit(f"{archive.filename}: expected exactly one of {NAMES}, found {names}")
    return names[0]


def extract(wheel: Path, directory: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        name = binary_name(archive)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / Path(name).name).write_bytes(archive.read(name))


def insert(wheel: Path, binary: Path) -> None:
    data = binary.read_bytes()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    copy = wheel.with_name(wheel.name + ".new")
    with zipfile.ZipFile(wheel) as old, zipfile.ZipFile(copy, "w", zipfile.ZIP_DEFLATED) as new:
        name = binary_name(old)
        if binary.name != Path(name).name:
            sys.exit(f"{binary} is not {name}")
        for item in old.infolist():
            content = old.read(item)
            if item.filename == name:
                content = data
            elif item.filename.endswith(".dist-info/RECORD"):
                lines = content.decode().splitlines()
                places = [i for i, line in enumerate(lines) if line.startswith(name + ",")]
                if len(places) != 1:
                    sys.exit(f"{wheel}: {name} is not in RECORD")
                lines[places[0]] = f"{name},sha256={digest},{len(data)}"
                content = ("\n".join(lines) + "\n").encode()
            new.writestr(item, content)
    os.replace(copy, wheel)


def is_signed(data: bytes) -> bool:
    """Whether there is a signature by somebody; whose it is, codesign and the signing service check."""
    if data[:2] == b"MZ":
        header = struct.unpack_from("<I", data, 0x3C)[0]
        optional = header + 24
        directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
        offset, size = struct.unpack_from("<II", data, directories + 4 * 8)
        return size > 0 and offset + size <= len(data)
    if data[:4] == b"\xcf\xfa\xed\xfe":
        count, position = struct.unpack_from("<I", data, 16)[0], 32
        for _ in range(count):
            command, size = struct.unpack_from("<II", data, position)
            if command == 0x1D:  # LC_CODE_SIGNATURE; the linker's own ad-hoc one has no certificates
                offset, length = struct.unpack_from("<II", data, position + 8)
                return b"Developer ID Application" in data[offset : offset + length]
            position += size
    return False


def main(arguments: list[str]) -> None:
    match arguments:
        case ["extract", wheel, directory]:
            extract(Path(wheel), Path(directory))
        case ["insert", wheel, binary]:
            insert(Path(wheel), Path(binary))
        case ["signed", _, *_]:
            for wheel in arguments[1:]:
                with zipfile.ZipFile(wheel) as archive:
                    if not is_signed(archive.read(binary_name(archive))):
                        sys.exit(f"{wheel}: the binary is not signed")
                print(f"{wheel}: signed")
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
