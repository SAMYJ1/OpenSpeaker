#!/bin/bash
set -euo pipefail
umask 077
here="$(cd "$(dirname "$0")" && pwd)"
usb="${LIBUSB_PREFIX:-/opt/homebrew/opt/libusb}"
work="$(mktemp -d)"
trap 'rm -r "$work"' EXIT
flags=(-I"$usb/include/libusb-1.0" -Wall -Wextra -Werror -O2 -mmacosx-version-min=26.0)
libs=(-L"$usb/lib" -lusb-1.0 -framework IOKit -framework CoreFoundation)
clang "${flags[@]}" "$here/tests/HostLayout.c" "${libs[@]}" -o "$work/host"
"$work/host"
clang "${flags[@]}" -c "$here/read_usb.c" -o "$work/reader.o"
swiftc -parse-as-library -target arm64-apple-macosx26.0 -import-objc-header "$here/read_usb.h" "$here"/{Report,Monitor}.swift "$here/tests/ReaderTests.swift" "$work/reader.o" "${libs[@]}" -o "$work/tests"
"$work/tests" "$here/DiagnosticsDemo.json"
