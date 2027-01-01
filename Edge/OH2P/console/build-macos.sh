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
extra=()
exe=RC6Panel
if [[ "${OPEN_SPEAKER_PILOT:-6}" = 7 ]];then
  exe=RC7Panel
  extra=(-DRENEWABLE)
  plutil -replace CFBundleExecutable -string "$exe" "$d/Info.plist"
  plutil -replace CFBundleIdentifier -string local.openspeaker.voicepilot.rc7.mac "$d/Info.plist"
  plutil -replace CFBundleName -string "OpenSpeaker RC7" "$d/Info.plist"
  plutil -replace CFBundleDisplayName -string "OpenSpeaker RC7 配对与语音" "$d/Info.plist"
  plutil -replace CFBundleShortVersionString -string 0.5.0 "$d/Info.plist"
fi
swiftc ${extra[@]+"${extra[@]}"} -O -target arm64-apple-macosx26.0 -parse-as-library "$here/Panel.swift" "$here/Renewal.swift" -o "$d/MacOS/$exe"
plutil -lint "$d/Info.plist"
codesign --force --sign - "$dest"
codesign --verify --deep --strict "$dest"
"$d/MacOS/$exe" --self-test
