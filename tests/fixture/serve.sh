#!/bin/sh
# Start the test database in headless 4D (tool4d has no SQL server).
#
#   tests/fixture/serve.sh [/path/to/4D.app/Contents/MacOS/4D]
#
# Runs in the foreground on port 19832 with a throw-away data file; stop it
# with Ctrl-C. FIXTURE_TLS=1 serves TLS instead of plain TCP.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
app=${1:-/Applications/4D 21.2/4D.app/Contents/MacOS/4D}
work=$(mktemp -d "${TMPDIR:-/tmp}/fourd-python-fixture.XXXXXX")
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -rf "$work"' EXIT
trap 'exit 0' INT TERM
cp -R "$here/Project" "$work/Project"
if [ "${FIXTURE_TLS:-0}" = 1 ]; then
	sed -i.bak 's/enable_ssl="false"/enable_ssl="true"/' "$work/Project/Sources/settings.4DSettings"
fi
if [ -n "${FIXTURE_CERT_DIR:-}" ]; then
	mkdir -p "$work/Preferences/SQL"
	cp "$FIXTURE_CERT_DIR/cert.pem" "$FIXTURE_CERT_DIR/key.pem" "$work/Preferences/SQL/"
fi
"$app" --headless --project="$work/Project/Fixture.4DProject" \
	--data="$work/data.4DD" --create-data --skip-onstartup \
	--startup-method=Fixture_serve &
pid=$!
wait "$pid"
