#!/bin/bash
# Package the signed local OpenSpeaker components. Building this does not
# open an input, start Codex, or request an actual subscription session.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
root="$PWD"
testdir="$root/Tests/LiveCheck"
build="${OPEN_SPEAKER_BUILD:-$root/build}"
out="${OPEN_SPEAKER_DIST:-$root/dist}"
source_app="$out/OpenSpeaker.app"
res="$source_app/Contents/Resources"
export MACOSX_DEPLOYMENT_TARGET=14.0
test -d "$res"
codesign --verify --strict "$source_app"
mkdir -p "$build/tmp"
work="$(mktemp -d "$build/tmp/livecheck.XXXXXX")"
app="$work/OpenSpeaker Live Check.app"
d="$app/Contents/Resources"
mkdir -p "$d/assets" "$app/Contents/MacOS"
for item in Sources packages runtime OpenSpeaker.icns assets/kws assets/asr assets/lib; do
  cp -R "$res/$item" "$d/$item"
done
for item in Sources assets/lib; do diff -qr "$d/$item" "$res/$item"; done
p="$app/Contents/Info.plist"
cp "$source_app/Contents/Info.plist" "$p"
plutil -replace CFBundleName -string 'OpenSpeaker Live Check' "$p"
plutil -replace CFBundleDisplayName -string 'OpenSpeaker 实时语音检测' "$p"
plutil -replace CFBundleExecutable -string LiveCheck "$p"
plutil -replace CFBundleIdentifier -string dev.openspeaker.livecheck "$p"
plutil -replace NSMicrophoneUsageDescription -string '仅收取小米 USB 音箱的音频。唤醒后通过当前 ChatGPT 订阅和 GPT-Live 对话，单次最多两分钟。工具不保存录音或转写。' "$p"
cp "$testdir/trial.py" "$d/"
py="$d/runtime/bin/python3.13"
"$py" -I -B "$d/trial.py" --self-test >"$work/filtered"
if grep -q PRIVATE "$work/filtered"; then exit 2; fi
"$py" -I -B "$testdir/check_runner.py" "$d"
clang -Wall -Werror -O2 -fobjc-arc -I"$root/Sources" -c "$testdir/probe.m" -o "$work/probe.o"
swiftc -O -parse-as-library -swift-version 5 -import-objc-header "$testdir/probe.h" "$testdir/Trial.swift" "$work/probe.o" -framework SwiftUI -framework AppKit -framework AVFoundation -framework CoreAudio -o "$app/Contents/MacOS/LiveCheck"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
"$app/Contents/MacOS/LiveCheck" --self-test
if [[ -e "$out/OpenSpeaker Live Check.app" ]]; then
   echo "Kept existing app. New test build at $app"
else
   mv "$app" "$out/"
   echo "Created $out/OpenSpeaker Live Check.app"
fi
