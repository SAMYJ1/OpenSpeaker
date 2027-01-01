#!/bin/bash
# Package the Home client separately from the existing USB client.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
base="${1:-$PWD/dist/OpenSpeaker.app}"
out="${2:-$PWD/dist/OpenSpeaker Home.app}"
[[ "$base" == *.app && "$out" == *.app && ! -e "$out" && ! -L "$out" ]]
[[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$base/Contents/Info.plist")" == dev.openspeaker.mac ]]
codesign --verify --strict "$base"
tmp=$(mktemp -d)
trap 'rm -r "$tmp"' EXIT
export MACOSX_DEPLOYMENT_TARGET=14.0
app="$tmp/OpenSpeaker Home.app"
res="$app/Contents/Resources"
bin="$app/Contents/MacOS"
mkdir -p "$res/Sources/Edge/OH2P" "$bin"
for folder in assets runtime packages;do
  cp -cR "$base/Contents/Resources/$folder" "$res/" || ditto "$base/Contents/Resources/$folder" "$res/$folder"
done
cp "$base/Contents/Resources/OpenSpeaker.icns" "$res/"
cp Resources/boot.py "$res/"
cp Sources/*.py "$res/Sources/"
cp Edge/OH2P/voice_alias.py "$res/Sources/Edge/OH2P/"
info="$app/Contents/Info.plist"
cp Resources/Info.plist "$info"
plutil -replace CFBundleName -string 'OpenSpeaker Home' "$info"
plutil -replace CFBundleDisplayName -string 'OpenSpeaker 家庭版' "$info"
plutil -replace CFBundleIdentifier -string 'dev.openspeaker.mac.home' "$info"
plutil -replace CFBundleShortVersionString -string '0.5.0' "$info"
plutil -replace CFBundleVersion -string '18' "$info"
plutil -remove NSMicrophoneUsageDescription "$info"
plutil -insert NSLocalNetworkUsageDescription -string '自动连接家庭网络中的音箱。唤醒词在音箱本地识别，唤醒后通过家庭网络对话。' "$info"
plutil -lint "$info"
clang -O2 -Wall -Werror -fobjc-arc -dynamiclib -Wl,-install_name,@rpath/libHomeIdentity.dylib \
  Sources/HomeIdentity.m -framework Foundation -framework Security -o "$res/assets/lib/libHomeIdentity.dylib"
codesign --force --sign - "$res/assets/lib/libHomeIdentity.dylib"
clang -O2 -Wall -Werror -fobjc-arc -c Sources/XiaoAIUSB.m -o "$tmp/usb.o"
swiftc -O -D HOME -swift-version 5 -parse-as-library -import-objc-header Sources/USB.h \
  Sources/Studio.swift Sources/TaskPanel.swift Sources/Connections.swift Sources/VoiceProfile.swift Sources/HomePanel.swift \
  "$tmp/usb.o" -framework SwiftUI -framework AVFoundation -framework CoreAudio -framework ServiceManagement -o "$bin/OpenSpeaker"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
"$res/runtime/bin/python3.13" -I -B -S - "$res" <<'PY'
from pathlib import Path
import sys
root=Path(sys.argv[1])
sys.path[:0]=[str(root/"Sources"),str(root/"packages")]
from home_storage import Keychain
from home_voice import Household,cue_pcm
from Edge.OH2P.voice_alias import token_list
Keychain(root/"assets")
assert len(cue_pcm())==11520
assert token_list(root/"assets/kws","小白小白、你好小白")==b""
assert len(token_list(root/"assets/kws","星河星河"))==261
print("Home runtime and wake profiles verified")
PY
mkdir -p "$(dirname "$out")"
[[ ! -e "$out" && ! -L "$out" ]]
mv "$app" "$out"
codesign --verify --strict "$out"
printf '%s\n' "$out"
