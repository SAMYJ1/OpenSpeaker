#!/bin/bash
# Native viewer only. Does not select a boot slot or configure a USB function.
set -euo pipefail
umask 077
here="$(cd "$(dirname "$0")" && pwd)"
app="${1:?Provide a new local .app path}"
usb="${LIBUSB_PREFIX:-/opt/homebrew/opt/libusb}"
[[ ! -e "$app" && "$app" = *.app && -f "$usb/include/libusb-1.0/libusb.h" ]] || exit 2
d="$app/Contents"
work="$(mktemp -d)"
trap 'rm -r "$work"' EXIT
mkdir -p "$d"/{MacOS,Frameworks,Resources}
lib="$usb/lib/libusb-1.0.0.dylib"
bin="$d/MacOS/OpenSpeakerUSB"
cp "$lib" "$d/Frameworks/"
cp "$usb/COPYING" "$d/Resources/libusb-COPYING.txt"
cp "$here/DiagnosticsDemo.json" "$d/Resources/"
if [[ -n "${OPEN_SPEAKER_ICON:-}" ]];then cp "$OPEN_SPEAKER_ICON" "$d/Resources/OpenSpeaker.icns";fi
cp "$here/Info.plist" "$d/Info.plist"
clang -O2 -I"$usb/include/libusb-1.0" -Wall -Wextra -Werror -mmacosx-version-min=26.0 -c "$here/read_usb.c" -o "$work/host.o"
swiftc -O -parse-as-library -target arm64-apple-macosx26.0 -import-objc-header "$here/read_usb.h" "$here"/{Report,Monitor,Viewer}.swift "$work/host.o" -L"$usb/lib" -lusb-1.0 -framework IOKit -framework CoreFoundation -o "$bin"
dependency="$(otool -L "$bin" | awk '/libusb-1.0.0.dylib/{print $1}')"
test -n "$dependency"
install_name_tool -change "$dependency" @executable_path/../Frameworks/libusb-1.0.0.dylib "$bin"
codesign --force --sign - "$d/Frameworks/libusb-1.0.0.dylib"
codesign --force --sign - "$app"
codesign --verify --strict --deep "$app"
"$bin" --check-demo
