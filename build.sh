#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
root="$PWD"
build="${OPEN_SPEAKER_BUILD:-$root/build}"
out="${OPEN_SPEAKER_DIST:-$root/dist}"
mkdir -p "$build" "$out"
build="$(cd "$build" && pwd)"
out="$(cd "$out" && pwd)"
[ "$(uname -m)" = arm64 ] && [ "$(uname -s)" = Darwin ] || { echo "Apple Silicon Mac required";exit 1; }
command -v uv >/dev/null || { echo 'Install uv to prepare the bundled Python runtime.';exit 1; }
export UV_CACHE_DIR="$build/cache/uv" UV_NO_CONFIG=1 UV_NO_PROGRESS=1
assets="$build/assets"
export MACOSX_DEPLOYMENT_TARGET=14.0
/usr/bin/python3 -B Resources/prepare.py "$assets" "$build/cache" "${1:-}"
if [[ ! -x "$build/portable/cpython-3.13.14-macos-aarch64-none/bin/python3.13" ]]; then
  uv python install 3.13.14 --no-bin --no-registry --install-dir "$build/portable"
fi
rt="$build/portable/cpython-3.13.14-macos-aarch64-none"
pkg="$build/offlinePackages"
if [[ ! -f "$build/requirements.checked" ]] || ! cmp -s "$build/requirements.checked" Resources/requirements.txt || [[ ! -d "$pkg/aiortc" ]]; then
  uv pip install --python "$rt/bin/python3.13" --only-binary :all: --target "$pkg" -r Resources/requirements.txt
  cp Resources/requirements.txt "$build/requirements.checked"
fi
mkdir -p "$build/tmp"
d="$(mktemp -d "$build/tmp/package.XXXXXXXX")"
app="$d/OpenSpeaker.app"
bin="$app/Contents/MacOS"
res="$app/Contents/Resources"
mkdir -p "$bin" "$res/Sources" "$res/assets/lib" "$d/OpenSpeaker.iconset"
cp Resources/Info.plist "$app/Contents/Info.plist"
cp Resources/boot.py "$res/"
cp Sources/*.py "$res/Sources/"
cp -R "$assets/kws" "$res/assets/"
cp -R "$assets/asr" "$res/assets/"
cp -R "$assets/tts" "$res/assets/"
cp -R "$rt" "$res/runtime"
cp -R "$pkg" "$res/packages"
cp "$assets/lib/"{libonnxruntime,libsherpa-onnx-c-api}.dylib "$res/assets/lib/"
clang -O2 -Wall -Werror -fobjc-arc -c Sources/XiaoAIUSB.m -o "$d/usb.o"
clang -dynamiclib -Wl,-install_name,@rpath/libaudio.dylib -framework Foundation -framework CoreAudio "$d/usb.o" -o "$res/assets/lib/libaudio.dylib"
clang -std=c11 -O2 -Wall -Werror -dynamiclib -I"$assets/lib" -L"$assets/lib" -lsherpa-onnx-c-api -lonnxruntime -Wl,-rpath,@loader_path -Wl,-install_name,@rpath/libSpeakerHub.dylib Sources/Voice.c Sources/Semantic.c -o "$res/assets/lib/libSpeakerHub.dylib"
cp "$res/assets/lib/libSpeakerHub.dylib" "$assets/lib/libSpeakerHub.dylib"
PYTHONPATH="$root/Sources:$pkg" PYTHONNOUSERSITE=1 "$rt/bin/python3.13" -B Training/fit.py "$assets"
cp -R "$assets/intent" "$res/assets/"
swift Resources/Icon.swift "$d/OpenSpeaker.iconset"
iconutil -c icns "$d/OpenSpeaker.iconset" -o "$res/OpenSpeaker.icns"
swiftc -O -swift-version 5 -parse-as-library -import-objc-header Sources/USB.h Sources/Studio.swift Sources/TaskPanel.swift Sources/Connections.swift Sources/VoiceProfile.swift "$d/usb.o" -framework SwiftUI -framework AVFoundation -framework CoreAudio -o "$bin/OpenSpeaker"
plutil -lint "$app/Contents/Info.plist"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
if [[ -e "$out/OpenSpeaker.app" ]];then
 if [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$out/OpenSpeaker.app/Contents/Info.plist")" != dev.openspeaker.mac ]];then echo "Destination contains another app. Stopping."; exit 1;fi
 mv "$out/OpenSpeaker.app" "$d/previous.app"
fi
mv "$app" "$out/"
printf 'Built %s/OpenSpeaker.app\n' "$out"
