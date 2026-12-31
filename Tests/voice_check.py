"""Explicit synthetic voice test. No microphone. --subscription uses ChatGPT usage."""

import argparse
import asyncio
import ctypes as C
import subprocess
import tempfile
import time
from pathlib import Path

from bridge import Engine
from session import Codex
from wakeword import DEFAULT_NAME, END, NATIVE, WAKE, Detector, aliases


def sample(words):
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "voice.aiff"
        subprocess.run(
            ["/usr/bin/say", "-v", "Tingting", "-r", "183", "-o", str(f), words], check=True
        )
        data = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-i", str(f), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
        )
        return bytes(5760) + data + bytes(-len(data) % 640) + bytes(32000)


class Probe:
    def __init__(self):
        self.reply = bytearray()

    def pending(self):
        return 0

    def flush(self):
        pass

    def write(self, b):
        self.reply.extend(b)


def transcribe(lib, assets, pcm):
    dest = C.create_string_buffer(4096)
    if not pcm:
        return ""
    p = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-i",
            "-",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ],
        input=pcm,
    )
    assert lib.mb_decode(str(assets / "asr").encode(), p, len(p) // 2, dest, len(dest))
    return dest.value.decode()


async def check(args):
    assets = args.assets.resolve()
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    det = Detector(lib, assets / "kws", args.name)
    words = aliases(args.name)
    cases = [(s, WAKE) for w in words for s in (w, w + "，你能听见吗？")]
    for phrase, event in cases + [("今天天气很好。", 0), ("小爱同学", NATIVE), ("结束对话", END)]:
        x = sample(phrase)
        hits = [det.push(x[i : i + 640]) & 14 for i in range(0, len(x), 640)]
        det.reset()
        print("wake test", phrase, sorted(set(hits)))
        assert [z for z in hits if z] == ([event] if event else [])
    if not args.subscription:
        # Reproduce phase-sensitive misses of the exit phrase during calls.
        for phrase, expected in (
            ("结束对话", END),
            ("小爱同学", NATIVE),
            ("介绍对话", 0),
            ("今天天气很好", 0),
        ):
            audio = sample(phrase)
            for shift in range(32):
                det.reset()
                x = bytes(640 * (50 + shift)) + audio
                matches = 0
                for i in range(0, len(x), 640):
                    matches |= det.in_call(x[i : i + 640]) & (END | NATIVE)
                    if matches:
                        break
                assert matches == expected, (phrase, shift, matches)
            print("in-call exit detection", phrase, "32/32")
        det.close()
        return
    wave = [
        sample(phrase)
        for phrase in (
            words[0],
            "请记住暗号是蓝色橘子。请只回答已经记住。",
            "刚才的暗号是什么？只回答暗号。",
            "结束对话",
        )
    ]

    async def frames(engine, x):
        t = time.monotonic()
        for i in range(0, len(x), 640):
            engine.frame(x[i : i + 640])
            await engine.tick()
            await asyncio.sleep(max(0, t + (i + 640) / 32000 - time.monotonic()))

    io = Probe()
    t = time.monotonic()
    events = []

    def event(k, v):
        if k not in ("remaining", "level"):
            print(round(time.monotonic() - t, 2), k, str(v)[:100], flush=True)
        events.append((k, v))

    async def until(engine, pred, sec):
        limit = time.monotonic() + sec
        while not pred():
            if time.monotonic() > limit:
                raise RuntimeError("time out waiting for " + str(engine.state))
            await frames(engine, bytes(3200))

    with tempfile.TemporaryDirectory() as temp:
        c = Codex(temp)
        e = Engine(io, det, c, event, cue=False)
        try:
            await c.open()
            e.start()
            await frames(e, wave[0])
            await until(e, lambda: e.live and e.live.active, 35)
            assert e.live.active and e.num_wakes == 1
            decoded = []
            for n in (1, 2):
                start = len(io.reply)
                await frames(e, wave[n])
                await until(
                    e,
                    lambda offset=start: (
                        len(io.reply) > offset + 16000
                        and not e.out_speech
                        and e.state == "listening"
                    ),
                    26,
                )
                await frames(e, bytes(48000))
                decoded.append(bytes(io.reply[start:]))
            await frames(e, wave[3])
            assert e.state == "standby" and not e.live
            assert len(decoded) == 2
            responses = [transcribe(lib, assets, audio) for audio in decoded]
            print("Synthetic speech readback:", responses)
            assert responses[0] and ("蓝色橘子" in responses[1] or "蓝色桔子" in responses[1])
        finally:
            await e.reset()
            await c.close()
            det.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--assets", required=True, type=Path)
    p.add_argument("--name", default=DEFAULT_NAME)
    p.add_argument("--subscription", action="store_true")
    asyncio.run(check(p.parse_args()))
