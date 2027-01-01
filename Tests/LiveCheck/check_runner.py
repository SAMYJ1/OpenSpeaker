"""Check observer isolation without starting audio, a peer or a subscription."""

import asyncio
import contextlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

r = Path(sys.argv[1])
sys.path[:0] = [str(r), str(r / "Sources"), str(r / "packages")]
import trial as x
from live_tasks import TaskChannel
from session import VoiceTrack
from wakeword import NATIVE


class FakeSound:
    def __init__(self):
        self.reason = 0
        self.io = SimpleNamespace(mb_block_reason=lambda: self.reason)
        self.queued = []

    def write(self, pcm):
        self.queued.append(pcm)

    def pending(self):
        return sum(len(v) for v in self.queued) / 96000

    def can_send(self):
        return not self.reason

    def flush(self):
        self.queued.clear()


class Detection:
    def __init__(self):
        self.flags = 0

    def push(self, data):
        return self.flags

    def reset(self):
        self.flags = 0


async def inspect(step):
    x.init(step)
    svc = x.hub.Hub("/unused", emit=x.emit)
    x.server = svc
    sound = FakeSound()
    det = Detection()
    e = x.Observe(sound, det, None, x.emit, cue=False)
    svc.engine = e
    ch = TaskChannel(None, e.signal, AsyncMock(), enabled=False)
    mic = VoiceTrack()
    mic.paused = False
    live = SimpleNamespace(
        native=True,
        active=True,
        peer=SimpleNamespace(connectionState="connected"),
        mic=mic,
        channel_tasks=ch,
        close=AsyncMock(),
        voice_confirmation=False,
    )
    e.live = x.trial.peer = live
    e.now = lambda: 100.0
    e.window.reset(100.0)
    e.signal("ready", "")
    e.signal("user", "do-not-store")
    e.signal("assistant", "also-not-stored")
    e.signal("user", "TEST-MARKER")
    e.frame(bytes(640))
    await mic.recv()
    e.remote(b"\x55\x66" * 960)
    assert sound.queued
    if step == 1:
        det.flags = NATIVE
        e.frame(bytes(640))
        assert e.stock_busy
    else:
        sound.reason = 2
        e.frame(bytes(640))
    e.remote(b"\x55\x66" * 960)
    assert not sound.queued
    assert mic.queue.empty() and mic.paused and ch.closed
    await e.tick()
    x.finish()
    assert x.trial.tx_at_release == mic.frames_sent == 1 and not x.trial.post_write
    assert x.trial.reason == ("stock" if step == 1 else "zero")
    assert x.trial.users == 2
    assert x.trial.speech_runs == 1
    await svc.tasks.close()


for i in [1, 2]:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        asyncio.run(inspect(i))
    txt = output.getvalue()
    assert all(s not in txt for s in ["TEST-MARKER", "do-not-store", "also-not-stored"])
    rows = list(map(json.loads, txt.splitlines()))
    assert rows[-1]["event"] == "finish" and rows[-1]["after_tx"] == 0
    print("offline observer check", i, rows[-1]["release"], "passed")
