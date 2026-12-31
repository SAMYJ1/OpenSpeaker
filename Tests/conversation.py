"""Opt-in subscription test. Synthetic input and fictional tasks. USB output is separately opt-in and silent."""

import argparse
import asyncio
import ctypes as C
import re
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock

from bridge import Engine
from echo import Duplex
from live_tasks import NativeVoice
from local_voice import Melo
from router import Recognizer, RoutedVoice
from semantic import TurnModel
from session import Codex
from tasks import Task, Tasks
from text_chat import TextClient
from voice_check import Probe, sample, transcribe
from wakeword import DEFAULT_NAME, Detector


class OutputOnly(Probe):
    """Pass model samples to the hardware output clock, forcing all DAC samples to zero."""

    def __init__(self, path):
        super().__init__()
        self.lib = C.CDLL(str(path.resolve()))
        for n in ("frames", "callbacks", "drained", "queued", "violations"):
            getattr(self.lib, "silent_" + n).restype = C.c_uint64
        self.lib.silent_write.argtypes = [C.c_char_p, C.c_int]
        self.started = False

    def start(self):
        if self.lib.silent_start() != 0:
            raise RuntimeError("A single idle Xiaomi USB device is required.")
        self.started = True

    def write(self, b):
        if self.lib.silent_write(b, len(b) // 2) != len(b) // 2:
            raise RuntimeError("USB output failed")
        super().write(b)

    def pending(self):
        return self.lib.mb_pending() / 48000

    def flush(self):
        if self.started:
            self.lib.silent_clear()

    def stop(self):
        if not self.started:
            return
        status = self.lib.silent_status()
        self.lib.silent_stop()
        self.started = False
        queued = self.lib.silent_queued()
        drained = self.lib.silent_drained()
        print(
            "USB output samples queued, consumed, nonzero:",
            queued,
            drained,
            self.lib.silent_violations(),
        )
        if status or self.lib.silent_violations() or not (queued >= drained > 0):
            raise RuntimeError("USB output verification failed")


async def check(assets, local, stop_first=False, usb=None):
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    turns = TurnModel(lib, assets / "intent") if local else None
    rec = Recognizer(lib, assets / "asr") if local else None
    det = Detector(lib, assets / "kws", DEFAULT_NAME)
    speaker = Melo(lib, assets / "tts") if local else None
    if speaker:
        speaker.open()
    questions = [
        "小白小白",
        "请记住数字是二十七，只回答好的。",
        "现在有哪些任务在跑？",
        "停一下，帮我看第一个任务进度怎么样了？" if stop_first else "第一个进展怎么样？",
        "刚才我说的数字是多少？请只说数字。",
        "结束对话",
    ]
    audio = [sample(q) for q in questions]
    with tempfile.TemporaryDirectory() as work:
        client = (TextClient if local else Codex)(work)
        tasks = Tasks(work, lambda *_: None)
        tasks.ready = True
        tasks.details = True
        rows = [
            Task("sample1", "天文笔记", "active", "sample", "正在检查三组数据。"),
            Task("sample2", "旅行清单", "active", "sample"),
        ]
        tasks.refresh = AsyncMock(return_value=rows)
        tasks.fetch = AsyncMock(return_value=rows[0])

        def create(c, s, a):
            return (
                RoutedVoice(c, s, a, tasks, rec, speaker) if local else NativeVoice(c, s, a, tasks)
            )

        io = OutputOnly(usb) if usb else Probe()
        start = time.monotonic()
        log = []
        cut = []

        def observe(k, v):
            if k == "barge":
                cut.append(len(io.reply))
            if k in ("user", "assistant", "barge", "speaker", "state", "overlap", "taskInfo"):
                print(round(time.monotonic() - start, 2), k, v, flush=True)
                log.append((k, v))

        engine = Engine(
            io,
            det,
            client,
            observe,
            cue=False,
            live_class=create,
            duplex=Duplex(),
            turn_model=turns,
        )

        async def frames(data):
            t = time.monotonic()
            for j in range(0, len(data), 640):
                engine.frame(data[j : j + 640])
                await engine.tick()
                await asyncio.sleep(max(0, t + (j + 640) / 32000 - time.monotonic()))

        async def wait(condition, timeout=35):
            end = time.monotonic() + timeout
            while not condition():
                if time.monotonic() > end:
                    raise RuntimeError(f"timeout {engine.state}")
                await frames(bytes(3200))

        ids, replies = [], []
        try:
            await client.open()
            if usb:
                io.start()
            engine.start()
            await frames(audio[0])
            await wait(lambda: engine.live and engine.live.active)
            for i in range(1, 5):
                offset = len(io.reply)
                if not local:
                    before = len(log)
                    if i == 3:
                        assert engine.out_speech
                        before_packets = engine.live.mic.frames_sent
                    await frames(audio[i])
                    if i == 3:
                        assert engine.live.mic.frames_sent - before_packets > 40
                    await wait(lambda before=before: any(k == "user" for k, _ in log[before:]))
                    if i == 2:
                        await wait(lambda: tasks.ordered and engine.out_speech)
                        await frames(bytes(33280))
                    else:
                        current = next(j for j in range(before, len(log)) if log[j][0] == "user")
                        await wait(
                            lambda current=current: (
                                any(k == "assistant" for k, _ in log[current:])
                                and not engine.out_speech
                                and not engine.live.channel_tasks.busy
                                and time.monotonic() - engine.recent_audio > 1.6
                            )
                        )
                    ids.append(engine.live.tid)
                    replies.append(bytes(io.reply[offset:]))
                    continue
                if i == 3:
                    if stop_first:
                        await frames(audio[i][:44800])
                        assert cut and not engine.out_speech, (
                            "pause directive waited for the sentence"
                        )
                        assert engine.overlap and not tasks.fetch.await_count
                        await frames(audio[i][44800:])
                    else:
                        await frames(audio[i][:32000])
                        assert not cut and len(io.reply) > offset + 9600 and engine.out_speech
                        await frames(audio[i][32000:])
                    await wait(lambda: bool(cut))
                    offset = cut[0]
                else:
                    await frames(audio[i])
                await wait(lambda offset=offset: len(io.reply) - offset > 21000)
                if i == 2:
                    await frames(bytes(25600))  # Start talking over the spoken list.
                    assert engine.out_speech
                else:
                    await wait(
                        lambda: (
                            not engine.out_speech
                            and engine.state == "listening"
                            and not engine.live.busy
                        )
                    )
                    await frames(bytes(25600))
                source = engine.live.chat
                ids.append(source.tid)
                replies.append(bytes(io.reply[offset:]))
            await frames(audio[5])
            assert engine.live is None and engine.state == "standby"
            assert len(set(ids)) == 1 and ids[0], "a task query reset the conversation"
            assert engine.barge_count >= 1
            tasks.fetch.assert_awaited_once_with("sample1")
            labels = [v for k, v in log if k == "speaker"]
            assert labels and all(
                label.endswith("MeloTTS" if local else "GPT-Live") for label in labels
            )
            words = [transcribe(lib, assets, pcm) for pcm in replies]
            print("Independent speech recognition", words)
            assert "数据" in words[2] and "旅行清单" not in words[2]
            assert re.search("二十七|27", words[3])
        finally:
            if usb:
                io.stop()
            await engine.reset()
            await client.close()
            if speaker:
                speaker.close()
            if rec:
                rec.close()
            if turns:
                turns.close()
            det.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--assets", required=True, type=Path)
    p.add_argument("--local", action="store_true")
    p.add_argument("--subscription", required=True, action="store_true")
    p.add_argument("--stop-first", action="store_true")
    p.add_argument("--silent-usb", type=Path)
    args = p.parse_args()
    asyncio.run(check(args.assets.resolve(), args.local, args.stop_first, args.silent_usb))
