"""Checks that the extension in each wheel needs nothing but the system's libraries.

python scripts/check_wheels.py DIRECTORY
"""

import platform
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ALLOWED = {
    "Darwin": r"/usr/lib/|/System/Library/",
    "Linux": r"lib(c|m|dl|pthread|rt)\.so|ld-linux|libc\.musl|ld-musl",
}

wheels = sorted(Path(sys.argv[1]).glob("*.whl"))
if not wheels:
    sys.exit("no wheels")
for wheel in wheels:
    with tempfile.TemporaryDirectory() as directory, zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if re.search(r"\.(so|pyd|dll|dylib)$", name)]
        print(wheel.name, names)
        if len(names) != 1 or not names[0].startswith("fourd/_native."):
            sys.exit("expected exactly one binary")
        if not any(name.endswith("licenses/THIRD_PARTY_NOTICES.md") for name in archive.namelist()):
            sys.exit("the notices are missing")
        module = archive.extract(names[0], directory)
        system = platform.system()
        if system == "Darwin":
            output = subprocess.run(
                ["otool", "-L", module], check=True, capture_output=True, text=True
            ).stdout
            needed = [line.split()[0] for line in output.splitlines()[1:]]
        elif system == "Linux":
            output = subprocess.run(
                ["readelf", "-d", module], check=True, capture_output=True, text=True
            ).stdout
            needed = re.findall(r"NEEDED.*\[(.*)\]", output)
        else:
            data = Path(module).read_bytes()
            if re.search(rb"lib(ssl|crypto)-\d", data):
                sys.exit("needs an OpenSSL DLL")
            continue
        print("  needs", ", ".join(needed) or "nothing")
        if wrong := [name for name in needed if not re.match(ALLOWED[system], name)]:
            sys.exit(f"needs more than the system: {wrong}")
