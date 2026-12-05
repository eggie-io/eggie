#!/bin/bash
# Installs the Eggie desktop app on macOS without a browser download.
# Served as https://eggie.io/install.sh and written to be run by a coding
# agent for its user (see agent-ready.md):
#
#   curl -fsSL https://eggie.io/install.sh | bash
#
# It downloads the newest released package from GitHub, checks it against the
# release's SHA256SUMS and opens the macOS installer. The person clicks through
# it and types their Mac password there (never in a terminal); this script
# waits until the app is in place. Everything after that (sign-in, the VM) is
# the app's job.
set -euo pipefail

repo="${EGGIE_REPO:-eggie-io/eggie}"
api="${EGGIE_RELEASES_URL:-https://api.github.com/repos/$repo/releases?per_page=100}"
wait_seconds="${EGGIE_INSTALL_WAIT:-900}"
cli="/Applications/Eggie.app/Contents/MacOS/eggie"

fail() {
    echo "EGGIE_INSTALL_FAILED: $*"
    exit 1
}

[ "$(uname -s)" = "Darwin" ] || fail "This installer is for macOS. On Windows use install.ps1."
case "$(uname -m)" in
    arm64) arch="arm64" ;;
    x86_64) arch="x86_64" ;;
    *) fail "Eggie does not support this Mac's processor ($(uname -m))." ;;
esac

releases=$(curl -fsSL -H "Accept: application/vnd.github+json" "$api") ||
    fail "Could not reach GitHub to find the newest Eggie release."

# Runtime releases (runtime-v*) share the repository, so "latest" is not
# enough. No jq or python on a clean Mac: one field per line, then read
# tag_name, draft and prerelease in the order GitHub sends them.
version=$(printf '%s\n' "$releases" | tr ',' '\n' | awk '
    /"tag_name":/   { tag = $0; sub(/.*"tag_name": *"/, "", tag); sub(/".*/, "", tag); bad = 0 }
    /"draft": *true/ { bad = 1 }
    /"prerelease":/ { if (!bad && $0 ~ /false/ && tag ~ /^app-v[0-9]+\.[0-9]+\.[0-9]+$/) print substr(tag, 6); tag = "" }
' | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
[ -n "$version" ] || fail "No Eggie release was found on GitHub."

name="EggieSetup-$version-$arch.pkg"
base="${EGGIE_DOWNLOAD_URL:-https://github.com/$repo/releases/download/app-v$version}"
folder=$(mktemp -d "${TMPDIR:-/tmp}/eggie-install.XXXXXX")

echo "Downloading Eggie $version..."
curl -fsSL -o "$folder/$name" "$base/$name" || fail "The download did not finish."
curl -fsSL -o "$folder/SHA256SUMS" "$base/SHA256SUMS" || fail "The download did not finish."

# Never open a file the release does not vouch for.
expected=$(awk -v name="$name" '{ file = $2; sub(/^\*/, "", file); if (file == name) { print $1; exit } }' "$folder/SHA256SUMS")
actual=$(shasum -a 256 "$folder/$name" | awk '{ print $1 }')
if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    rm -rf "$folder"
    fail "The downloaded package does not match its published checksum. Nothing was installed."
fi

installed_version() {
    [ -x "$cli" ] && "$cli" version 2>/dev/null | awk '{ print $2 }'
}

if [ "$(installed_version || true)" = "$version" ]; then
    rm -rf "$folder"
    echo "EGGIE_INSTALLED: $version"
    echo "EGGIE_CLI: $cli"
    echo "Eggie $version was already installed."
    exit 0
fi

# The package installs into /Applications, which needs the Mac password. The
# macOS installer window asks for it; a terminal here could not.
open "$folder/$name" || fail "Could not open the macOS installer."
echo "EGGIE_WAITING: the macOS installer is open. Ask the person to click Continue, Install, and enter their Mac password."

waited=0
while [ "$(installed_version || true)" != "$version" ]; do
    [ "$waited" -lt "$wait_seconds" ] ||
        fail "The macOS installer was not finished within $((wait_seconds / 60)) minutes. Run this again once the person is ready."
    sleep 5
    waited=$((waited + 5))
done

# Left in place on a timeout: the installer window still reads it.
rm -rf "$folder"
echo "EGGIE_INSTALLED: $version"
echo "EGGIE_CLI: $cli"
echo "The Eggie window is open. Next: the person signs in there and Eggie sets itself up."
