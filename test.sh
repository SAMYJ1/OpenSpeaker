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
case "${1:-}" in
    "") exit 0 ;;
    --speech|--subscription)
        command -v ffmpeg >/dev/null || { echo 'ffmpeg is required for generated speech.'; exit 1; }
        if [[ ! -f "$build/assets/lib/libSpeakerHub.dylib" ]]; then echo 'Build first with ./build.sh'; exit 1; fi
        if [[ "$1" == --subscription ]]; then
           "$py" -B -u Tests/voice_check.py --assets "$build/assets" --subscription
        else
           "$py" -B -u Tests/voice_check.py --assets "$build/assets"
           "$py" -B -u Tests/routing_check.py --assets "$build/assets"
        fi ;;
    *) echo 'Unknown argument. Try ./test.sh, ./test.sh --speech or ./test.sh --subscription.'; exit 1 ;;
esac
