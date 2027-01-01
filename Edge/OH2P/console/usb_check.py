"""Standalone USB acoustic comparison. No networking or audio recording."""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def main():
    os.umask(0o077)
    resources = Path(__file__).resolve().parent
    base = resources.parents[2] / "OpenSpeaker.app/Contents/Resources"
    sys.path[:0] = [str(resources), str(base / "Sources"), str(base / "packages")]
    from Edge.OH2P.usb_compare import Stop, compare
    from Edge.OH2P.voice_session import local_response

    assets = base / "assets"
    if sys.argv[1:] == ["--offline"]:
        with local_response(assets) as (reply, _):
            assert len(reply.phrases) == 2
        print("PASS: bundled USB comparison loads, no audio I/O")
        return
    if sys.argv[1:] not in (["echo"], ["mute"]) or sys.stdin.buffer.readline(32) != b"start-once\n":
        raise SystemExit(2)
    mode = sys.argv[1]
    owner = os.getppid()
    start = time.monotonic()

    def notice(event, n):
        if event in ("answer", "follow", "listen"):
            print(event + (str(n) if event == "answer" else ""), flush=True)

    def consent():
        return owner == os.getppid() and owner > 1 and time.monotonic() - start < 35

    try:
        result = asyncio.run(compare(assets, mode, notice, consent))
    except Stop as ex:
        result = {"reason": ex.reason, "mode": mode, "closed": True}
    with tempfile.NamedTemporaryFile(
        "w", prefix="OpenSpeaker-Acoustic-", suffix=".json", delete=False
    ) as f:
        json.dump(result, f)
    print("done " + result["reason"], flush=True)


if __name__ == "__main__":
    main()
