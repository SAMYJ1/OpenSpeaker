#!/bin/bash
# Build the offline preview and the subprocess used by the private Mac pilot.
set -euo pipefail
umask 077
here="$(cd "$(dirname "$0")" && pwd)"
dest="${1:?New local application path required}"
[[ "$dest" == *.app && ! -e "$dest" && ! -L "$dest" ]]
d="$dest/Contents"
mkdir -p "$d"/{MacOS,Resources}
cp "$here/Info.plist" "$d/"
if [[ -n "${OPEN_SPEAKER_ICON:-}" ]]; then cp "$OPEN_SPEAKER_ICON" "$d/Resources/OpenSpeaker.icns"; fi
swiftc -O -target arm64-apple-macosx26.0 -parse-as-library "$here/Panel.swift" -o "$d/MacOS/RC6Panel"
plutil -lint "$d/Info.plist"
codesign --force --sign - "$dest"
codesign --verify --deep --strict "$dest"
"$d/MacOS/RC6Panel" --self-test
