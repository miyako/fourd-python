"""The tool that puts signed binaries back into wheels."""

import base64
import hashlib
import runpy
import zipfile
from pathlib import Path

import pytest

TOOL = runpy.run_path(str(Path(__file__).parent.parent / "scripts" / "wheel_binary.py"))
RECORD = "fourd-1.dist-info/RECORD"


def make_wheel(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fourd/__init__.py", "x = 1\n")
        archive.writestr("fourd/_native.pyd", b"MZ old")
        archive.writestr(
            RECORD, "fourd/__init__.py,sha256=a,6\nfourd/_native.pyd,sha256=b,6\n" + RECORD + ",,\n"
        )
    return path


def test_replace_the_binary(tmp_path):
    wheel = make_wheel(tmp_path / "a.whl")
    TOOL["extract"](wheel, tmp_path / "out")
    binary = tmp_path / "out" / "_native.pyd"
    assert binary.read_bytes() == b"MZ old"
    binary.write_bytes(b"MZ signed")
    TOOL["insert"](wheel, binary)
    digest = base64.urlsafe_b64encode(hashlib.sha256(b"MZ signed").digest()).rstrip(b"=").decode()
    with zipfile.ZipFile(wheel) as archive:
        assert archive.read("fourd/_native.pyd") == b"MZ signed"
        assert archive.read("fourd/__init__.py") == b"x = 1\n"
        assert archive.read(RECORD).decode().splitlines() == [
            "fourd/__init__.py,sha256=a,6",
            f"fourd/_native.pyd,sha256={digest},9",
            f"{RECORD},,",
        ]


def test_unsigned_wheels_are_refused(tmp_path):
    header = bytearray(1024)
    header[:2], header[0x3C] = b"MZ", 0x80
    header[0x98:0x9A] = b"\x0b\x02"
    with zipfile.ZipFile(tmp_path / "b.whl", "w") as archive:
        archive.writestr("fourd/_native.pyd", bytes(header))
    with pytest.raises(SystemExit, match="not signed"):
        TOOL["main"](["signed", str(tmp_path / "b.whl")])
