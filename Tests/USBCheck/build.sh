#!/bin/bash
# Run after building OpenSpeaker. No device access, no network.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
root="$PWD"
d="$root/Tests/USBCheck"
build="${OPEN_SPEAKER_BUILD:-$root/build}"
out="${OPEN_SPEAKER_DIST:-$root/dist}"
py="$build/portable/cpython-3.13.14-macos-aarch64-none/bin/python3.13"
assets="$build/assets"
export PYTHONPATH="$root/Sources:$build/offlinePackages" PYTHONNOUSERSITE=1
export MACOSX_DEPLOYMENT_TARGET=14.0
mkdir -p "$out" "$build/tmp"
work="$(mktemp -d "$build/tmp/usb.XXXXXX")"
app="$work/OpenSpeaker USB Check.app"
bin="$app/Contents/MacOS";r="$app/Contents/Resources"
mkdir -p "$r/lib" "$r/kws" "$bin"
cp "$assets/kws/"{encoder.onnx,joiner.onnx,decoder.onnx,silero.onnx,tokens.txt} "$r/kws/"
cp "$assets/lib/"{libsherpa-onnx-c-api,libonnxruntime}.dylib "$r/lib/"
# Always link the current wake detector, even when a previous app was cached.
clang -std=c11 -O2 -Wall -Werror -dynamiclib -I"$assets/lib" -L"$assets/lib" -lsherpa-onnx-c-api -lonnxruntime -Wl,-rpath,@loader_path -Wl,-install_name,@rpath/libSpeakerHub.dylib Sources/Voice.c Sources/Semantic.c -o "$r/lib/libSpeakerHub.dylib"
"$py" -B "$d/prepare.py" "$assets" "$r"
mkdir "$work/OpenSpeaker.iconset"
swift Resources/Icon.swift "$work/OpenSpeaker.iconset"
iconutil -c icns "$work/OpenSpeaker.iconset" -o "$r/OpenSpeaker.icns"
cp "$root/Resources/Info.plist" "$app/Contents/"
p="$app/Contents/Info.plist"
plutil -replace CFBundleName -string 'OpenSpeaker USB Check' "$p"
plutil -replace CFBundleIdentifier -string dev.openspeaker.usbcheck "$p"
plutil -replace CFBundleDisplayName -string 'OpenSpeaker USB 检测' "$p"
plutil -replace CFBundleExecutable -string SpeakerCheck "$p"
plutil -replace NSMicrophoneUsageDescription -string '点击开始后，在本机检查小米音箱的 USB 电平和唤醒词。每步自动关麦，不联网、不保存房间声音。' "$p"
clang -O2 -Wall -Werror -fobjc-arc -c "$d/Probe.m" -o "$work/probe.o"
swiftc -O -parse-as-library -swift-version 5 -import-objc-header "$d/Probe.h" "$d/Check.swift" "$work/probe.o" -L"$r/lib" -lSpeakerHub -Xlinker -rpath -Xlinker @executable_path/../Resources/lib -framework CoreAudio -framework SwiftUI -framework AVFoundation -o "$bin/SpeakerCheck"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
"$bin/SpeakerCheck" --self-test
echo "USB Check offline self-test passed"
if [[ -e "$out/OpenSpeaker USB Check.app" ]]; then
    echo "Existing app left alone. New build at $app"
else
    mv "$app" "$out/"
    echo "Created $out/OpenSpeaker USB Check.app"
fi
