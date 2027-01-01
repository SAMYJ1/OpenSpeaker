#!/bin/bash
# Local application next to OpenSpeaker.app. Click required for each round.
set -euo pipefail
umask 077
here="$(cd "$(dirname "$0")" && pwd)"
d="$(cd "$here/.." && pwd)"
app="${1:?Specify a new application next to OpenSpeaker.app}"
[[ ! -e "$app" && ! -L "$app" && "$app" == *.app ]]
folder="$(cd "$(dirname "$app")" && pwd)"
base="$folder/OpenSpeaker.app/Contents/Resources"
[[ -x "$base/runtime/bin/python3.13" && -f "$base/assets/lib/libaudio.dylib" ]]
r="$app/Contents/Resources"
bin="$app/Contents/MacOS"
mkdir -p "$r/Edge/"{OH2P,Tools,Compact} "$bin"
cp "$here/usb_check.py" "$r/check.py"
cp "$d"/{usb_compare,voice_*,pair_trial,receive_trial,session_volume,usb_layer}.py "$r/Edge/OH2P/"
cp "$d/../Tools/pair.py" "$r/Edge/Tools/"
cp "$d/../Compact"/{measure,check_lab,plain_xz}.py "$r/Edge/Compact/"
cp "$base/OpenSpeaker.icns" "$r/"
p="$app/Contents/Info.plist"
cp "$here/Info.plist" "$p"
plutil -replace CFBundleName -string "OpenSpeaker USB 对照" "$p"
plutil -replace CFBundleIdentifier -string local.openspeaker.usbcompare "$p"
plutil -replace CFBundleDisplayName -string "OpenSpeaker USB 对照" "$p"
plutil -replace CFBundleExecutable -string USBCompare "$p"
plutil -insert NSMicrophoneUsageDescription -string "仅在点击开始后检查小爱音箱的 USB 回声和禁麦，最长 60 秒。不保存或上传语音。" "$p"
swiftc -parse-as-library -O -target arm64-apple-macosx26.0 "$here/USBCompare.swift" -o "$bin/USBCompare"
codesign --force --sign - "$app"
codesign --verify --strict --deep "$app"
"$bin/USBCompare" --self-test
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' "$base/runtime/bin/python3.13" -I -B -S "$r/check.py" --offline
