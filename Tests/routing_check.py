"""End-to-end, offline, synthetic post-wake tests. No Codex account access or microphone."""

import argparse
import asyncio
import ctypes as C
import time
from pathlib import Path

from bridge import Engine
from router import Recognizer
from task_intent import intent
from voice_check import Probe, sample
from wakeword import DEFAULT_NAME, Detector


class Segments:
    """Stand-in for the routing boundary. Keep the actual locally gated PCM."""

    def __init__(self, _, signal, audio):
        self.active = False
        self.signal = signal
        self.chunks = []
        self.mic = self
        self.queue = self
        self.defer_cue = True

    def push(self, pcm):
        self.chunks.append(pcm)

    def empty(self):
        return not self.chunks

    def clear(self):
        self.chunks.clear()

    async def connect(self):
        self.active = True
        self.signal("ready", "")

    async def close(self):
        self.active = False


async def main(assets):
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    detector = Detector(lib, assets / "kws", DEFAULT_NAME)
    rec = Recognizer(lib, assets / "asr")
    e = Engine(Probe(), detector, None, lambda *_: None, live_class=Segments)
    cases = [
        ("小白小白，现在有哪些任务在跑", "list", 0),
        ("你好小白，帮我看看有什么任务在执行", "list", 0),
        ("小白小白，第一个任务进度怎么样了", "status", 1),
        ("小白小白，给第一个任务追加要求，列个表格", "append", 1),
        ("小白小白，新建一个任务，请写一篇旅行计划", "new", 0),
        ("小白小白，哪些任务在跑，进度怎么样了", "summary", 0),
        ("小白小白，帮我查询当前任务", "list", 0),
        ("小白小白，请问目前正在做的任务有什么", "list", 0),
    ]
    try:
        e.start()
        for sentence, op, index in cases:
            wave = sample(sentence)
            base = time.monotonic() + 2
            for offset in range(0, len(wave), 640):
                stamp = base + offset / 32000
                e.now = lambda stamp=stamp: stamp
                e.frame(wave[offset : offset + 640])
                await asyncio.sleep(0)
                await e.tick()
            assert e.live and e.live.chunks, sentence
            text = rec.decode(b"".join(e.live.chunks))
            a = intent(text)
            assert a and (a.op, a.number) == (op, index), (sentence, text, a)
            print(op, index, text)
            e.now = time.monotonic
            await e.reset()
    finally:
        await e.reset()
        detector.close()
        rec.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    asyncio.run(main(parser.parse_args().assets.resolve()))
