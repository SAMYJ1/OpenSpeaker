"""One wake and two local phrases, no actual microphone."""

import asyncio
import unittest

from Edge.OH2P.voice_reply import TrialReply


class OnBench:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.count = 0

    async def read(self):
        await asyncio.sleep(0)
        return next(self.frames)

    def write(self, data):
        if len(data) != 1920:
            raise ValueError
        self.count += 1

    def pending(self):
        return 0


class SimDetector:
    def reset(self):
        pass

    def in_call(self, data):
        return data[0]


class TrialTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_preempts_current_playback(self):
        # An explicit local keyword flag can only end a session.
        io = OnBench([b"\x01" * 640] * 12 + [bytes(640)] * 29 + [b"\x08" * 640])
        signals = []
        x = TrialReply(SimDetector(), [bytes(96000)], lambda event: signals.append(event))
        await x(io)
        self.assertEqual(signals, ["reply", "native"])
        self.assertTrue(0 < io.count < 50)

    async def test_never_reply_to_silence(self):
        io = OnBench([bytes(640)] * 160 + [b"\x04" * 640])
        signals = []
        x = TrialReply(SimDetector(), [bytes(96000)], lambda event: signals.append(event))
        await x(io)
        self.assertEqual(signals, ["end"])
        self.assertEqual(io.count, 0)
