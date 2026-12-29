#!/bin/bash
# Builds static OpenSSL libraries for this machine, on macOS or Linux.
#   scripts/build-openssl.sh PREFIX
set -euo pipefail
version=3.5.10
sha256=809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03
prefix=$1
if [ -f "$prefix/lib/libssl.a" ]; then
	exit 0
fi
if command -v dnf >/dev/null; then
	dnf -q -y install perl-IPC-Cmd perl-Time-Piece perl-FindBin perl-File-Compare perl-File-Copy 2>/dev/null ||
		dnf -q -y install perl-IPC-Cmd perl-Time-Piece
elif command -v apk >/dev/null; then
	apk add --quiet perl linux-headers
fi
target=
jobs=4
if [ "$(uname)" = Darwin ]; then
	export MACOSX_DEPLOYMENT_TARGET=${MACOSX_DEPLOYMENT_TARGET:-13.0}
	target=darwin64-$(uname -m)-cc
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL --retry 3 "https://github.com/openssl/openssl/releases/download/openssl-$version/openssl-$version.tar.gz" -o openssl.tar.gz
if command -v sha256sum >/dev/null; then
	echo "$sha256  openssl.tar.gz" | sha256sum -c -
else
	echo "$sha256  openssl.tar.gz" | shasum -a 256 -c -
fi
tar xzf openssl.tar.gz
cd "openssl-$version"
# shellcheck disable=SC2086 # no target means: find out
./Configure $target -fPIC no-shared no-tests no-apps no-docs no-module no-legacy \
	--prefix="$prefix" --libdir=lib --openssldir=/etc/ssl
make -j"$jobs" >/dev/null
make install_sw >/dev/null
ls -l "$prefix/lib"
