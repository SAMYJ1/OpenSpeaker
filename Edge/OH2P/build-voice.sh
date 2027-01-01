#!/bin/bash
# Cross-compile the supervised userspace components only. No device access.
set -euo pipefail
umask 077
src="$(cd "$(dirname "$0")" && pwd)"
shared="$(cd "$src/../Shared" && pwd)"
out="${1:?New output directory required}"
compact="${2:?Path to a compact --voice-aliases ARMv7 build}"
headers="${3:?Path containing alsa/asoundlib.h}"
alsa="${4:?Trusted local OH2P 1.62.2 libasound.so.2.0.0}"
digest() { shasum -a 256 "$1" | cut -d' ' -f1; }
[[ ! -e "$out" && ! -L "$out" && -f "$headers/alsa/asoundlib.h" ]]
[[ "$(digest "$alsa")" == 0bc77f3b9378163cd2dde3de110471db93130e7b4dea62da9e73bcd04a23e556 ]]
[[ "$(digest "$shared/worker/route.conf")" == b24e2dd1a402b49c6b285b23b983b56a48fac3d16b11078e7126b6a7e4b1d743 ]]
[[ -f "$compact/bin/spot-lite" && -f "$compact/kws/profile.bin" ]]
[[ "$(digest "$compact/kws/profile.bin")" == 60bf76edd570cf4ec9557f8b5c92405279eb835373b116495d925e76ccebc8ad ]]
LC_ALL=C grep -aq -- '--aliases' "$compact/bin/spot-lite"
mkdir "$out"
target="$(cd "$out" && pwd)"
mkdir "$target/bin" "$target/kws"
cp "$compact/bin/spot-lite" "$target/bin/"
cp "$compact/kws/profile.bin" "$target/kws/"
cp "$shared/worker/route.conf" "$target/"
zig cc -target arm-linux-gnueabihf.2.25 -mcpu=cortex_a9 -std=c11 \
  -O2 -s -Wall -Werror -fno-strict-aliasing -D_GNU_SOURCE \
  -I"$headers" -I"$shared" -Wl,--allow-shlib-undefined \
  "$shared/shared_audio.c" "$shared/worker/pcm.c" -o "$target/bin/pcm" "$alsa" -lm
zig cc -target arm-linux-musleabihf -mcpu=cortex_a9 -std=c11 -Wall -Wextra \
  -Werror -Os -s -static -o "$target/bin/usb-boot" "$src/usb/bootlog.c"
pkg=github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/audio
flags=("-s -w -buildid=" "-X $pkg.pcmSHA=$(digest "$target/bin/pcm")"
       "-X $pkg.spotSHA=$(digest "$target/bin/spot-lite")"
       "-X $pkg.wordsSHA=$(digest "$target/kws/profile.bin")")
tags='oh2p_trial oh2p_voice'
target_cmd=./cmd/rc6
case "${OPEN_SPEAKER_PILOT:-6}" in
  6) ;;
  7) tags="$tags oh2p_renew"; target_cmd=./cmd/rc7 ;;
  8) tags="$tags oh2p_home"; target_cmd=./cmd/home ;;
  *) exit 2 ;;
esac
cd "$src"
GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 GOWORK=off GOPROXY=off \
  go build -trimpath -buildvcs=false -ldflags="${flags[*]}" -tags "$tags" \
  -o "$target/bin/audio-trial" "$target_cmd"
cd "$target"
file bin/*
shasum -a 256 bin/* kws/profile.bin route.conf
