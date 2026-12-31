"""Offline acoustic replay. All input and playback is synthetic. No microphone or Codex."""

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from bridge import Engine
from echo import Duplex
from local_voice import Melo
from router import Recognizer
from semantic import TurnModel
from task_intent import intent
from voice_check import sample
from wakeword import DEFAULT_NAME, C, Detector


class Io:
    def __init__(self):
        self.frames = 0

    def write(self, data):
        self.frames += 1

    def pending(self):
        return 0.0

    def flush(self):
        self.frames = 0


async def replay(models, far, user, delay, mix, kind, task=0):
    det, rec, turns = models
    det.reset()
    io = Io()
    sent = []
    engine = Engine(
        io, det, None, lambda *_: None, duplex=Duplex(), overlap_recognizer=rec, turn_model=turns
    )
    engine.live = SimpleNamespace(
        active=True,
        interrupt=lambda: None,
        submit_overlap=sent.append,
        mic=SimpleNamespace(queue=asyncio.Queue()),
    )
    engine.window.reset(0)
    engine.now = lambda: now
    x = far[: far.size // 3 * 3].reshape(-1, 3).astype("float32").mean(axis=1)
    room = np.zeros(len(x) + 64000, np.float32)
    signal = np.random.default_rng(7).normal(0, 42, len(room))
    signal[32000 : 32000 + len(user)] += mix * user
    end = 2 + np.flatnonzero(np.abs(user) > 200)[-1] / 16000
    cut = None
    for i in range(0, len(room) - 16000, 320):
        now = i / 16000
        if cut is None and i + 320 < len(x):
            engine.remote(far[i * 3 : i * 3 + 960].tobytes())
            if delay:
                for lag, gain in ((0, 0.52), (226, 0.15), (403, 0.06)):
                    j = i + 16 * delay + lag
                    room[j : j + 320] += gain * x[i : i + 320]
        data = np.clip(room[i : i + 320] + signal[i : i + 320], -32767, 32767).astype(np.int16)
        engine.frame(data.tobytes())
        await engine.tick()
        if engine.overlap and engine.overlap.worker:
            # The acoustic clock is simulated, so let the real ASR catch up.
            await engine.overlap.worker
        if engine.barge_count and cut is None:
            cut = now
        if kind == "question" and 2.1 < now < end:
            assert not cut and io.frames, "cut off before the input ended"
        if sent or (mix and now > end + 1.6 and not engine.after_reply):
            break
    info = (kind, delay, mix, cut, [x.text for x in sent])
    if not mix or kind == "keep":
        assert not cut and not sent, info
    elif kind == "later":
        assert (
            cut is None
            and len(sent) == 1
            and sent[0].kind == "later"
            and now >= len(x) / 16000 - 0.45
        ), info
    elif kind == "question":
        assert cut and end <= cut < end + 1.25 and len(sent) == 1, info
    else:
        assert cut and 2.13 <= cut <= 3.3 and engine.barge_count == 1, info
        assert len(sent) == (0 if kind == "stop" else 1), info
        if sent:
            assert cut < end - 0.5 and now >= end, info
    if task and mix:
        query = intent(sent[0].text)
        assert query and (query.op, query.number) == ("status", task), info
    print(
        "echo",
        delay,
        "mix",
        mix,
        kind,
        "cut from onset",
        round(cut - 2, 2) if cut else None,
        flush=True,
    )


async def main(base):
    lib = C.CDLL(str(base / "lib/libSpeakerHub.dylib"))
    rec = Recognizer(lib, base / "asr")
    det = Detector(lib, base / "kws", DEFAULT_NAME)
    turns = TurnModel(lib, base / "intent")
    speech = Melo(lib, base / "tts")
    speech.open()
    try:
        far = np.frombuffer(
            await speech(
                "本机有四个任务在运行。第一个是天文笔记，正在检查上一次的结果。第二个是旅行清单，正在核对资料。第三个是读书计划，正在分配时间。"
            ),
            np.int16,
        )
        models = (det, rec, turns)

        def microphone(text):
            return np.frombuffer(sample(text)[5760:], np.int16).astype(np.float32)

        user = microphone("第二个任务进度怎么样了")
        for delay in [0, 30, 70, 95, 150, 225, 300]:
            for mix in [0, 0.5, 1.0]:
                await replay(models, far, user, delay, mix, "question", 2)
        cases = [
            ("停一下，帮我看第二个任务的进度怎么样了", "pause-and-ask", 2),
            ("嗯，你继续说", "keep", 0),
            ("等你说完再告诉我第二个任务进度怎么样", "later", 2),
            ("不要停，你继续讲", "keep", 0),
            ("第一个进展怎么样了", "question", 1),
            ("打住，告诉我第一个任务的进度怎么样", "pause-and-ask", 1),
            ("停一下", "stop", 0),
            ("先别说了，我想问一下，五加六等于几", "pause-and-ask", 0),
        ]
        for q, kind, n in cases:
            user = microphone(q)
            for delay in [0, 90, 250]:
                await replay(models, far, user, delay, 0.75, kind, n)
    finally:
        speech.close()
        det.close()
        rec.close()
        turns.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", required=True, type=Path)
    asyncio.run(main(parser.parse_args().assets.resolve()))
