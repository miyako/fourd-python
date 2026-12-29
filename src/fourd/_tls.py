"""Finds the certificates that the system trusts.

The OpenSSL inside the wheel does not know where this system keeps them.
Python does, in most cases.
"""

from __future__ import annotations

import contextlib
import os
import ssl
import tempfile
from collections.abc import Iterator

_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch, Alpine
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",  # openSUSE
    "/etc/ssl/cert.pem",  # macOS, Alpine
)


@contextlib.contextmanager
def default_ca_file() -> Iterator[str | None]:
    """Yield a PEM file, or None to leave it to OpenSSL. It may be temporary."""
    candidates = (ssl.get_default_verify_paths().cafile, *_BUNDLES)
    found = next((path for path in candidates if path and os.path.isfile(path)), None)
    if found is not None:
        yield found
        return
    # Windows keeps them in a store of its own, which Python can read.
    certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
    if not certificates:
        yield None
        return
    handle, name = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(handle, "w", encoding="ascii") as file:
            file.writelines(map(ssl.DER_cert_to_PEM_cert, certificates))
        yield name
    finally:
        os.unlink(name)
