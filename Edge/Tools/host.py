"""Opt-in experimental host. Uses the Mac's existing ChatGPT sign-in and paired audio."""

import argparse
import asyncio
import ctypes as C
import os
import tempfile
from pathlib import Path

from bridge import Engine
from echo import Duplex
from live_tasks import NativeVoice
from paired import Receiver
from router import Recognizer
from session import Codex
from tasks import Tasks
from wakeword import DEFAULT_NAME, Detector


async def converse(io, client, service, detector, controls, emit, stock_recognizer=None):
    def make(c, s, a):
        return NativeVoice(c, s, a, service, controls=controls)

    e = Engine(
        io,
        detector,
        client,
        emit,
        cue=False,
        live_class=make,
        duplex=Duplex(),
        stock_recognizer=stock_recognizer,
    )
    try:
        e.start()
        e.wake(e.now())  # the paired terminal has already detected its local wake word
        while e.live and not e.ended:
            frame = await io.read()
            e.frame(frame)
            await e.tick()
    finally:
        await e.reset()


async def run(args):
    with tempfile.TemporaryDirectory() as d:
        client = Codex(d)

        # This development host does not log household speech or progress to a terminal.
        def emit(k, v):
            if k == "state":
                print("voice", v, flush=True)

        svc = Tasks(Path.home() / "Library/Application Support/OpenSpeaker/Tasks", emit)
        lib = C.CDLL(str(args.assets / "lib/libSpeakerHub.dylib"))
        det = Detector(lib, args.assets / "kws", DEFAULT_NAME)
        rec = Recognizer(lib, args.assets / "asr")

        async def use(io):
            await converse(io, client, svc, det, args.tasks, emit, rec)

        receiver = Receiver(args.keys, use, lambda s: print("link", s, flush=True))
        try:
            await client.open()
            if args.tasks:
                await svc.ensure()
                if client.account_scope != svc.client.account_scope:
                    raise RuntimeError("任务账号与语音账号不匹配。")
            print("listening", await receiver.listen(args.bind, args.port), flush=True)
            await asyncio.Event().wait()
        finally:
            await receiver.close()
            await svc.close()
            await client.close()
            det.close()
            rec.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--assets", type=Path, required=True)
    p.add_argument("--keys", type=Path, required=True)
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=48526)
    p.add_argument(
        "--tasks", action="store_true", help="Enable the signed-in account's local task controls."
    )
    os.umask(0o077)
    try:
        asyncio.run(run(p.parse_args()))
    except KeyboardInterrupt:
        pass
