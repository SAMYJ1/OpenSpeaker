#!/bin/bash
# Default is local only. A real subscription call requires the explicit flag below.
set -euo pipefail
cd "$(dirname "$0")"
root="$PWD"
build="${OPEN_SPEAKER_BUILD:-$root/build}"
py="$build/portable/cpython-3.13.14-macos-aarch64-none/bin/python3.13"
if [[ ! -x "$py" ]]; then echo 'Build first with ./build.sh'; exit 1; fi
export PYTHONPATH="$root/Sources:$build/offlinePackages"
export PYTHONNOUSERSITE=1
"$py" -B -m unittest discover -s Tests -v
swiftc -parse-as-library Sources/VoiceProfile.swift Tests/VoiceProfileCheck.swift -o "$build/check-voice-profile"
"$build/check-voice-profile"
clang -Wall -Werror -O2 -fobjc-arc Tests/USBPrivacy.m -framework Foundation -framework CoreAudio -o "$build/check-usb-privacy"
"$build/check-usb-privacy"
case "${1:-}" in
    "") exit 0 ;;
    --speech|--coexist|--subscription|--conversation|--local-conversation|--early-stop|--usb-silent|--lan)
        command -v ffmpeg >/dev/null || { echo 'ffmpeg is required for generated speech.'; exit 1; }
        if [[ ! -f "$build/assets/lib/libSpeakerHub.dylib" ]]; then echo 'Build first with ./build.sh'; exit 1; fi
        if [[ "$1" == --subscription ]]; then
           "$py" -B -u Tests/voice_check.py --assets "$build/assets" --subscription
        elif [[ "$1" == --coexist ]]; then
           "$py" -B -u Tests/priority_replay.py --assets "$build/assets"
        elif [[ "$1" == --lan ]]; then
           export PYTHONPATH="$PYTHONPATH:$root/Tests"
           "$py" -B -u Edge/Tools/replay.py
        elif [[ "$1" == --usb-silent ]]; then
           clang -O2 -Wall -Werror -fobjc-arc -dynamiclib -framework Foundation -framework CoreAudio Tests/USBMuted.m -o "$build/silent.dylib"
           "$py" -B -u Tests/conversation.py --assets "$build/assets" --subscription --silent-usb "$build/silent.dylib"
        elif [[ "$1" == --conversation ]]; then
           "$py" -B -u Tests/conversation.py --assets "$build/assets" --subscription
        elif [[ "$1" == --early-stop ]]; then
           "$py" -B -u Tests/conversation.py --assets "$build/assets" --subscription --stop-first
        elif [[ "$1" == --local-conversation ]]; then
           "$py" -B -u Tests/conversation.py --assets "$build/assets" --subscription --local
        else
           "$py" -B -u Tests/voice_check.py --assets "$build/assets"
           "$py" -B -u Tests/routing_check.py --assets "$build/assets"
           "$py" -B -u Tests/doubletalk.py --assets "$build/assets"
        fi ;;
    *) echo 'Unknown argument. Try ./test.sh, ./test.sh --speech, --coexist, --subscription, --conversation, --lan, --usb-silent, --early-stop or --local-conversation.'; exit 1 ;;
esac
