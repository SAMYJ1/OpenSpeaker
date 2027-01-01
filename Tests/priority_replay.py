"""Offline stock-priority measurements. The two runs share the same generated samples."""

import argparse
import asyncio
import ctypes as C
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
from bridge import Engine
from echo import Duplex
from local_voice import Melo
from router import Recognizer
from session import VoiceTrack
from voice_check import sample
from wakeword import DEFAULT_NAME, Detector

STOCK = (
    "小爱同学，现在几点了？",
    "小爱同学，八点叫我起床。",
    "小爱同学，把门口的灯关掉。",
    "小爱同学，今天冷不冷。",
    "小爱同学",
    "小爱同学，请播一条新闻",
    "小爱同学，今天天气怎么样",
    "小爱同学下周几号",
    "小爱同学，停止播放",
    "小爱同学，帮我看下日程",
)
OTHER = (
    "小白同学，什么时候开会？",
    "小爱音箱",
    "小白小白，现在几点了？",
    "小艾同事，你知道吗",
    "小白同学",
    "小白小白",
    "你好小白",
    "小麦同学",
    "小安同学",
    "小艾同城",
    "小爱同款",
    "小孩同学",
    "同学，来一下",
    "请问一下小爱的功能。",
    "同学现在几点了",
    "小李同学",
    "问问小白同意吗",
    "结束对话",
    "让同学回答吧",
    "今天天气怎么样",
)
# Delay in ms (zero represents an isolated microphone), onset in seconds,
# relative voice gain and the full duplex / local branch under test.
CONDITIONS = ((0, 1.58, 0.75, False), (95, 0.94, 1.0, True), (225, 2.48, 0.65, True))


class Sink:
    playing = False
    played = 0

    def pending(self):
        return 0

    def write(self, data):
        self.playing = True
        self.played += len(data)

    def flush(self):
        self.playing = False


def mono(samples):
    x = np.frombuffer(samples, dtype="<i2")
    return x[: len(x) // 3 * 3].reshape(-1, 3).astype("float32").mean(1)


async def check(detector, recognizer, far, near, delay, onset, gain, native):
    detector.reset()
    io = Sink()
    client = SimpleNamespace(
        active=True,
        mic=VoiceTrack(),
        native=native,
        channel_tasks=Mock(),
        close=AsyncMock(),
        voice_confirmation=False,
    )
    events = []
    engine = Engine(
        io,
        detector,
        None,
        lambda *a: events.append(a),
        duplex=Duplex(),
        stock_recognizer=recognizer,
    )
    engine.now = lambda: now
    engine.live = client
    engine.window.reset(0)
    played = mono(far)
    room = np.random.default_rng(123).normal(0, 25, len(played) + 16000)
    if delay:
        for extra, level in ((0, 0.47), (185, 0.12), (479, 0.065)):
            lag = delay * 16 + extra
            room[lag : lag + len(played)] += level * played
    pos = int(onset * 16000)
    n = min(len(room) - pos, len(near))
    room[pos : pos + n] += gain * near[:n]
    now = 0.0
    try:
        for i in range(0, min(len(played) - 320, pos + n + 9600), 320):
            now = i / 16000
            engine.remote(far[i * 6 : (i + 320) * 6])
            engine.frame(room[i : i + 320].clip(-32768, 32767).astype("<i2").tobytes())
            # Freeze the simulated acoustic clock while the real worker runs.
            # This measures detection only, not wall-clock latency.
            if engine.stock_guard and engine.stock_guard.worker:
                await engine.stock_guard.worker
            await engine.tick()
            if engine.stock_busy:
                assert engine.live is None and io.played > 0 and not io.playing
                assert client.mic.queue.empty() and not engine.buffer
                engine.remote(b"\x22\x66" * 960)
                assert not io.playing and ("stock", True) in events
                return True
            if not engine.live:
                break
        return False
    finally:
        await engine.reset()


async def measure(assets):
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    detector = Detector(lib, assets / "kws", DEFAULT_NAME)
    recognizer = Recognizer(lib, assets / "asr")
    speech = Melo(lib, assets / "tts")
    speech.open()
    try:
        far = speech.generate(
            "这是小白的本地播放测试。请现在叫原来的助手，问它现在几点了。听到唤醒后，我会停止播报，把声音交给它。"
        )
        positive = [mono(speech.generate(word)).astype("<i2") for word in STOCK * 2]
        positive.append(np.frombuffer(sample(STOCK[0])[5760:], "<i2"))
        negative = [mono(speech.generate(word)).astype("<i2") for word in OTHER]
        negative.append(np.zeros(32000, np.float32))
        baseline = None
        for rec in (None, recognizer):
            hits = [await check(detector, rec, far, x, *c) for x in positive for c in CONDITIONS]
            false = [await check(detector, rec, far, x, *c) for x in negative for c in CONDITIONS]
            print(
                "Local second check",
                bool(rec),
                "detected",
                sum(hits),
                "/",
                len(hits),
                "false yields",
                sum(false),
                "/",
                len(false),
                flush=True,
            )
            if baseline is None:
                baseline = hits
            else:
                assert all(not old or new for old, new in zip(baseline, hits, strict=True))
                assert sum(hits) > 0 and not any(false)
    finally:
        detector.close()
        recognizer.close()
        speech.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assets", type=Path, required=True)
    asyncio.run(measure(p.parse_args().assets))
