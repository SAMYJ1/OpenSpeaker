"""Offline double-talk simulation. No audio hardware or Codex session is used."""

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from bridge import Engine
from echo import Duplex
from local_voice import Melo
from router import Recognizer
from task_intent import intent
from voice_check import sample
from wakeword import DEFAULT_NAME, C, Detector


class Pipe:
    def __init__(self):
        self.items = []
        self.queue = self

    def empty(self):
        return not self.items

    def push(self, x):
        self.items.append(x)


class Io:
    def __init__(self):
        self.written = []

    def write(self, b):
        self.written.append(b)

    def pending(self):
        return 0.0

    def flush(self):
        self.written.clear()


async def main(base):
    base = base.resolve()
    l = C.CDLL(str(base / "lib/libSpeakerHub.dylib"))
    rec = Recognizer(l, base / "asr")
    det = Detector(l, base / "kws", DEFAULT_NAME)
    speech = Melo(l, base / "tts")
    speech.open()
    f = np.frombuffer(
        await speech(
            "现在有两个任务正在执行，第一个任务已经完成第一轮检查，正在整理所有的实验结果，并准备核对系统的运行状态。"
        ),
        dtype=np.int16,
    )
    query = "第二个任务进度怎么样了"
    # Independent, repeatable test input, distinct from the application voice.
    u = np.frombuffer(sample(query)[5760:], dtype=np.int16).astype(np.float32)
    speech.close()

    def dec(x):
        return x[: x.size // 3 * 3].reshape(-1, 3).astype("float32").mean(axis=1)

    x = dec(f)
    assert intent(rec.decode(u.astype(np.int16).tobytes())).number == 2
    for delay_ms in [None, 30, 70, 95, 150, 225, 300]:
        for mix in [0, 0.5, 1.0]:
            det.reset()
            a = Duplex()
            io = Io()
            e = Engine(io, det, None, lambda *_: None, duplex=a)
            pipe = Pipe()
            live = SimpleNamespace(mic=pipe, active=True, interrupt=lambda: None)
            e.live = live
            e.window.reset(0)
            lag = int(16000 * (delay_ms or 0) / 1000)
            rv = np.zeros(len(x) + 16000, np.float32)
            n = np.random.default_rng(7).normal(0, 42, len(rv))
            nearStart = 32000
            n[nearStart : nearStart + len(u)] += mix * u
            first = None
            now = [0.0]
            e.now = lambda now=now: now[0]
            for i in range(0, len(x) - 320, 320):
                timeval = i / 16000
                if first is None:
                    e.remote(f[i * 3 : i * 3 + 960].tobytes())
                    for delay, coef in (
                        [] if delay_ms is None else [(0, 0.52), (226, 0.15), (403, 0.06)]
                    ):
                        j = i + lag + delay
                        rv[j : j + 320] += coef * x[i : i + 320]
                signal = np.clip(rv[i : i + 320] + n[i : i + 320], -32766, 32766).astype(np.int16)
                e.frame(signal.tobytes())
                await e.tick()
                if e.barge_count > 0 and first is None:
                    first = timeval
            text = rec.decode(b"".join(pipe.items)) if pipe.items else ""
            if not mix:
                assert first is None and not text, (
                    delay_ms,
                    "speaker interrupted itself",
                )
            else:
                assert first is not None and 2 <= first < 2.9, (delay_ms, first)
                action = intent(text)
                assert action and (action.op, action.number) == ("status", 2), (
                    delay_ms,
                    text,
                )
            print("echo delay", delay_ms, "mix", mix, "interruption at", first)
    det.close()
    rec.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--assets", required=True, type=Path)
    asyncio.run(main(p.parse_args().assets))
